"""Conservative checks for touching and fragmented dense candidates in native pixels."""

from collections import defaultdict
from math import pi, sqrt

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

from guvstudio.segmentation.outline_profile import _normals, _sample_outline


def _observation(base, poly, support, action):
    moments = cv2.moments(poly)
    area = moments["m00"]
    x, y, width, height = cv2.boundingRect(poly)
    return dict(
        base,
        poly=poly,
        area=area,
        xy=np.array([moments["m10"], moments["m01"]]) / area,
        box=(x, y, x + width, y + height),
        votes=2,
        kind="dense",
        support=support,
        conflictAction=action,
    )


def _sample(raw, grid, noise):
    # Sample only the small region of interest, without normalizing other channels.
    x, y, w, h = cv2.boundingRect(np.float32(grid).reshape(-1, 2))
    left, top = max(0, x - 5), max(0, y - 5)
    patch = raw[top : y + h + 5, left : x + w + 5].astype(np.float32, copy=False)
    smooth = cv2.GaussianBlur(patch, (0, 0), 1.15)
    local = np.float32(grid - (left, top))
    return cv2.remap(smooth, local, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT) / noise


def _seam(raw, start, end, normal, noise):
    """Look for a continuous light or dark ridge between two separate interiors."""
    centers = np.linspace(start, end, max(9, round(np.linalg.norm(end - start))))
    z = _sample(raw, centers[:, None] + normal * np.arange(-8, 9)[None, :, None], noise)
    left, right = z[:, :4].mean(axis=1), z[:, -4:].mean(axis=1)
    middle = z[:, 5:12]
    bright = middle.max(axis=1) - np.maximum(left, right)
    dark = np.minimum(left, right) - middle.min(axis=1)
    polarity = 1 if np.median(bright) > np.median(dark) else -1
    signal = bright if polarity == 1 else dark
    return signal, np.argmax(middle * polarity, axis=1) - 3


def _join(raw, a, b, noise):
    """Replace complementary fragments only on evidence of a single closed rim."""
    if a["area"] > b["area"]:
        a, b = b, a
    if a["area"] < max(100, 0.17 * b["area"]):
        return None
    axis = a["xy"] - b["xy"]
    distance = np.linalg.norm(axis)
    if distance < 4 or distance > 0.91 * (sqrt(a["area"] / pi) + sqrt(b["area"] / pi)):
        return None
    if b["area"] > 0.90 * cv2.contourArea(cv2.convexHull(b["poly"])):
        return None
    hull = cv2.convexHull(np.vstack((a["poly"], b["poly"])), clockwise=True).reshape(-1, 2)
    area = cv2.contourArea(hull)
    short, long = sorted(cv2.minAreaRect(hull)[1])
    _, radius = cv2.minEnclosingCircle(hull)
    if long > 1.19 * short or area < 0.82 * pi * radius**2 or area * 0.68 > a["area"] + b["area"]:
        return None
    # Never join across a supported interface separating two true neighbours.
    center = (a["xy"] + b["xy"]) / 2
    normal = axis / distance
    extent = np.array([-normal[1], normal[0]]) * sqrt(a["area"] / pi)
    signal, _ = _seam(raw, center - extent, center + extent, normal, noise)
    # The hull is only a guide. Trace the actual visible membrane across the gap.
    points = gaussian_filter1d(_sample_outline(hull), 1.4, axis=0, mode="wrap")
    normals = _normals(points)
    grid = points[:, None] + normals[:, None] * np.arange(-9, 9)[None, :, None]
    profile = _sample(raw, grid, noise)
    inside, outside = profile[:, :3].mean(1), profile[:, -3:].mean(1)
    middle = profile[:, 4:14]
    up = middle.max(1) - np.maximum(inside, outside)
    down = np.minimum(inside, outside) - middle.min(1)
    sign = 1 if np.median(up) > np.median(down) else -1
    prominence = up if sign == 1 else down
    valid = np.flatnonzero(prominence > 0.62)
    support = len(valid) / len(points)
    contrast = np.median(prominence)
    if support < 0.83 or contrast < 1.15 or (signal > max(0.55, 0.35 * contrast)).mean() > 0.55:
        return None
    if np.diff(np.r_[valid, valid[0] + len(points)]).max() - 1 > 0.12 * len(points):
        return None
    peaks = np.argmax(middle * sign, axis=1) - 5
    if np.std(peaks[valid]) > 2.3:
        return None
    steps = np.interp(np.arange(len(points)), valid, peaks[valid], period=len(points))
    poly = np.int32(np.rint(points + normals * gaussian_filter1d(steps, 2, mode="wrap")[:, None]))
    measured = cv2.contourArea(poly)
    if measured < max(0.65 * area, b["area"] * 1.08) or measured > 1.25 * area:
        return None
    if measured < 0.91 * cv2.contourArea(cv2.convexHull(poly)):
        return None
    if np.any(poly < 1) or np.any(poly >= (raw.shape[1] - 1, raw.shape[0] - 1)):
        return None
    return _observation(b, poly, support, "joined")


def _divide(row, a, b, normal, offsets, support, minimum):
    """Separate on an observed ridge. Exclude its shared pixels from both interiors."""
    x, y, right, bottom = row["box"]
    origin = np.int32([x - 1, y - 1])
    mask = cv2.fillPoly(np.zeros((bottom - y + 2, right - x + 2), np.uint8), [row["poly"] - origin], 1)
    curve = np.linspace(a, b, len(offsets))
    shift = gaussian_filter1d(offsets.astype(float), 1.2)
    shift[[0, -1]] = 0
    seam = np.int32(np.rint(curve + normal * shift[:, None])) - origin
    cv2.polylines(mask, [seam], False, 0, 2)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) != 2 or any(cv2.contourArea(q) < max(100, minimum) for q in contours):
        return []
    if sum(cv2.contourArea(q) for q in contours) < 0.88 * row["area"]:
        return []
    return [
        _observation(row, q.reshape(-1, 2) + origin, min(float(row["support"]), support), "split")
        for q in contours
    ]


def _lobes(raw, row, minimum, noise):
    """Return None for intact objects, [] for unresolved contacts, or two measured lobes."""
    p = row["poly"]
    area = row["area"]
    if area < max(420, minimum * 2) or area > 0.965 * cv2.contourArea(cv2.convexHull(p)):
        return None
    hull = cv2.convexHull(p, returnPoints=False)
    order = np.diff(hull.ravel())
    if np.any(order > 0) and np.any(order < 0):
        return None
    defects = cv2.convexityDefects(p, hull)
    if defects is None:
        return None
    corners = sorted(((d / 256, j) for _, _, j, d in defects[:, 0] if d >= 2.4 * 256), reverse=True)
    for i, (d1, j1) in enumerate(corners[:4]):
        for d2, j2 in corners[i + 1 : 5]:
            a, b = p[j1], p[j2]
            width = np.linalg.norm(b - a)
            if width < 2 or d1 + d2 < 0.31 * width or d2 < 0.10 * width:
                continue
            direction = (b - a) / width
            normal = np.array([-direction[1], direction[0]])
            # Cut only if the contour arcs form two independently compact lobes.
            lo, hi = sorted((j1, j2))
            parts = [p[lo : hi + 1], np.concatenate([p[hi:], p[: lo + 1]])]
            if any(len(q) < 5 for q in parts):
                continue
            sizes = [cv2.contourArea(q) for q in parts]
            if min(sizes) < max(100, minimum, 0.055 * area) or abs(sum(sizes) - area) > 1:
                continue
            if any(s < 0.87 * cv2.contourArea(cv2.convexHull(q)) for s, q in zip(sizes, parts)):
                continue
            dims = [sorted(cv2.minAreaRect(q)[1]) for q in parts]
            if any(long > 1.49 * short or width > 0.90 * short for short, long in dims):
                continue
            signal, offsets = _seam(raw, a, b, normal, noise)
            support = float((signal > 0.45).mean())
            # A shallow indentation is also common in real rods. Only cut if
            # a strong separator runs all the way across it.
            shallow = d1 + d2 < 0.80 * width or d2 < 0.21 * width or width > 0.76 * min(s for s, _ in dims)
            if shallow and (support < 0.86 or np.median(signal) < 1.50 or np.std(offsets) > 1.4):
                continue
            # Two round cores with a severe constriction must not be reported as one rod.
            if support < 0.78 or np.median(signal) < 0.85 or np.std(offsets) > 1.6:
                if width < 0.50 * min(s for s, l in dims) or support > 0.55:
                    return []
                continue
            if shallow and np.max(np.abs(offsets)) > 2:
                continue
            if np.max(np.abs(offsets)) > 2:
                return []
            return _divide(row, a, b, normal, offsets, support, minimum)
    return None


def resolve_conflicts(raw, objects, minimum, noise, cancel):
    """Resolve only conflicts involving a high-count supplement, keeping order otherwise."""
    from guvstudio.segmentation.free_outline import _cells

    if not noise > 0 or not any(row["kind"] == "dense" for row in objects):
        return []
    grid = defaultdict(list)
    changed = {}
    unresolved = []
    for i, row in enumerate(objects):
        if i % 64 == 0:
            cancel()
        if row["kind"] == "dense":
            parts = _lobes(raw, row, minimum, noise)
            if parts is not None:
                changed[i] = parts
                if not parts:
                    unresolved.append(row)
        for key in _cells(row["box"], 32):
            grid[key].append(i)
    for i, row in enumerate(objects):
        if i % 64 == 0:
            cancel()
        if i in changed or row["kind"] != "dense":
            continue
        x, y, r, b = row["box"]
        nearby = {j for key in _cells((x - 6, y - 6, r + 6, b + 6), 32) for j in grid.get(key, ())}
        for j in sorted(nearby):
            if i == j or j in changed or (j > i and objects[j]["kind"] == "dense"):
                continue
            merged = _join(raw, row, objects[j], noise)
            if merged is None:
                continue
            if any(
                cv2.pointPolygonTest(merged["poly"], tuple(objects[k]["xy"]), False) >= 0
                for k in nearby
                if k not in (i, j)
            ):
                continue
            changed[min(i, j)] = [merged]
            changed[max(i, j)] = []
            break
    if changed:
        objects[:] = [o for i, old in enumerate(objects) for o in changed.get(i, (old,))]
    return unresolved
