"""Native local-contrast proposals for dense phase/brightfield images.

Both signs of the rim are tested; no learned masks, circular prior, channel
names or fluorescent intensities enter the acceptance rule. Only used by the
high-count free-outline strategy, after primary detection.
"""

from collections import defaultdict

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

from guvstudio.segmentation.outline_profile import _normals, _sample_outline


def _support(poly, smooth, noise):
    # CHAIN_APPROX_NONE walks the exterior with nearly uniform 1-pixel steps.
    p = poly.reshape(-1, 2).astype(np.float32)
    shift = max(2, min(5, len(p) // 22))
    tangent = np.roll(p, -shift, axis=0) - np.roll(p, shift, axis=0)
    normal = np.stack((-tangent[:, 1], tangent[:, 0]), axis=1)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-6)
    ids = np.arange(0, len(p), max(1, len(p) // 128))
    offsets = np.array([-4, -2, 1, 3, 5, 8], np.float32)
    samples = p[ids, None, :] + offsets[None, :, None] * normal[ids, None, :]
    a = cv2.remap(smooth, samples, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    # A threshold crossing by itself also follows dark debris or a shadow.
    # Require a halo peak, then a decline toward the exterior. Test local
    # sectors as well as total support so one bright flank cannot win alone.
    inside = (a[:, 0] + a[:, 1]) / 2
    peak = a[:, 2:5].max(axis=1)
    contrast = (peak - inside) / noise
    good = contrast > 0.44
    fraction = float(good.mean())
    if fraction < 0.80:
        return 0.0
    strength = float(np.median(contrast))
    if strength < 0.93 or strength > 14 or np.median(peak - a[:, -1]) < 0.22 * noise:
        return 0.0
    if min(np.mean(sec) for sec in np.array_split(good, 6)) < 0.32:
        return 0.0
    return fraction


def _candidates(mask, sharp, minimum, noise, cancel):
    h, w = mask.shape
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    for idx, p in enumerate(contours):
        if idx % 256 == 0:
            cancel()
        if len(p) < 34:
            continue
        area = cv2.contourArea(p)
        if area < max(minimum, 120):
            continue
        x, y, bx, by = cv2.boundingRect(p)
        if x < 5 or y < 5 or x + bx > w - 5 or y + by > h - 5:
            continue
        hull = cv2.convexHull(p)
        if area < 0.72 * cv2.contourArea(hull):
            continue
        short, long = sorted(cv2.minAreaRect(hull)[1])
        if short < 8 or long < 17 or long > short * 8 or area < 0.45 * long * short:
            continue
        support = _support(p, sharp, noise)
        if not support:
            continue
        m = cv2.moments(p)
        yield dict(
            poly=p.reshape(-1, 2),
            xy=np.array([m["m10"], m["m01"]]) / area,
            box=(x, y, x + bx, y + by),
            area=area,
            support=support,
            kind="dense",
            votes=2,
        )


def _local_boundary(row, sharp, noise, minimum):
    """Refine the threshold contour to the strongest nearby rise towards the halo."""
    from guvstudio.segmentation.free_outline import _has_narrow_neck

    points = gaussian_filter1d(_sample_outline(row["poly"]), 1.5, axis=0, mode="wrap")
    normal = _normals(points)
    offsets = np.arange(-4.0, 10.0)
    sample = np.float32(points[:, None, :] + offsets[None, :, None] * normal[:, None, :])
    z = cv2.remap(sharp, sample, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT) / noise
    gradient = gaussian_filter1d(z[:, 5:10] - z[:, 3:8], 1.2, axis=0, mode="wrap")
    peaks = np.argmax(gradient - 0.013 * offsets[4:9] ** 2, axis=1)
    support = gradient[np.arange(len(gradient)), peaks] > 0.39
    bright = z[:, 5:11].max(axis=1)
    # Local puncta and the triangular holes between a few neighbours
    # produce sharp isolated transitions and a very uneven halo.
    intensity = bright - z[:, :3].mean(axis=1)
    if (
        support.mean() < 0.88
        or (bright - z[:, -1] > 0.15).mean() < 0.62
        or np.std(intensity) > 0.62 * np.median(intensity)
    ):
        return False
    valid = np.flatnonzero(support)
    if np.diff(np.r_[valid, valid[0] + len(points)]).max() - 1 > 0.15 * len(points):
        return False
    step = np.interp(np.arange(len(points)), valid, peaks[valid], period=len(points))
    measured = np.int32(np.rint(points + normal * gaussian_filter1d(step, 1.7, mode="wrap")[:, None]))
    # Restore a simple, closed contour after moving the probes.
    x, y, w, h = cv2.boundingRect(measured)
    if min(x, y) < 1 or x + w >= sharp.shape[1] or y + h >= sharp.shape[0]:
        return False
    origin = np.array([x - 1, y - 1], np.int32)
    mask = cv2.fillPoly(np.zeros((h + 2, w + 2), np.uint8), [measured - origin], 1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    poly = max(contours, key=cv2.contourArea).reshape(-1, 2) + origin
    area = cv2.contourArea(poly)
    box = (x, y, x + w, y + h)
    hull = cv2.convexHull(poly)
    if (
        area < max(minimum, 0.96 * row["area"])
        or area > 1.66 * row["area"]
        or area < 0.73 * cv2.contourArea(hull)
    ):
        return False
    # A bent rod can have low solidity. Require a smooth elongated outline
    # before allowing the indentation in the inside of its bend.
    if area < 0.87 * cv2.contourArea(hull):
        short, long = sorted(cv2.minAreaRect(poly)[1])
        if long < 2.0 * short or cv2.arcLength(poly, True) > 1.12 * cv2.arcLength(hull, True):
            return False
    if _has_narrow_neck(poly, box, area):
        # A long rod may split when eroded down to its last few pixels.
        # Check whether its *middle* still connects well at 67% depth.
        short, long = sorted(cv2.minAreaRect(poly)[1])
        if long < 2.4 * short:
            return False
        distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
        if cv2.connectedComponents(np.uint8(distance >= 0.67 * distance.max()))[0] != 2:
            return False
    m = cv2.moments(poly)
    row.update(
        poly=poly,
        xy=np.array([m["m10"], m["m01"]]) / area,
        box=box,
        area=area,
        support=min(row["support"], float(support.mean())),
    )
    return True


def _matches(raw, minimum, noise, sensitivity, cancel):
    from guvstudio.segmentation.free_outline import _cells, _polygon_overlap

    f = raw.astype(np.float32, copy=False)
    sharp = cv2.GaussianBlur(f, (0, 0), 1.15)
    threshold = 0.26 * noise * 0.8 / sensitivity
    bins = [defaultdict(list), defaultdict(list)]
    confirmed = [[], []]
    for scale, (sigma, window) in enumerate(((1.5, 41), (2.2, 65))):
        cancel()
        sm = cv2.GaussianBlur(f, (0, 0), sigma)
        difference = cv2.blur(sm, (window, window)) - sm
        for sign in (0, 1):
            mask = difference < -threshold if sign else difference > threshold
            marked = bins[sign]
            channel = -sharp if sign else sharp
            for row in _candidates(mask.view(np.uint8), channel, minimum, noise, cancel):
                cells = _cells(row["box"], 32)
                if scale == 0:
                    for cell in cells:
                        marked[cell].append(row)
                    continue
                near = {id(ref): ref for cell in cells for ref in marked.get(cell, ())}
                if not any(
                    0.71 <= ref["area"] / row["area"] <= 1.32 and _polygon_overlap(row, ref) > 0.88
                    for ref in near.values()
                ):
                    continue
                if not _local_boundary(row, channel, noise, minimum):
                    continue
                confirmed[sign].append(row)
    # An opposite polarity often describes the gaps between adjacent objects.
    # Do not guess polarity in sparse or ambiguous scenes.
    best, other = sorted(confirmed, key=len, reverse=True)
    return best if len(best) >= max(5, 2 * len(other)) else []


def append_dense(raw, objects, minimum, noise, sensitivity, cancel):
    """Older observations have absolute priority, even over larger additions."""
    candidates = _matches(raw, minimum, noise, sensitivity, cancel)
    if not candidates:
        return
    blocked = np.zeros(raw.shape, np.uint8)
    centers = np.zeros_like(blocked)
    for row in objects:
        centers[tuple(np.rint(row["xy"][::-1]).astype(int))] = 1
        cv2.fillPoly(blocked, [row["poly"]], 1)
    for row in sorted(candidates, key=lambda r: (-r["support"], r["area"])):
        cancel()
        x, y, right, bottom = row["box"]
        region = blocked[y:bottom, x:right]
        poly = row["poly"] - np.array([x, y], np.int32)
        mask = cv2.fillPoly(np.zeros_like(region), [poly], 1)
        if np.any(centers[y:bottom, x:right] & mask):
            continue
        if cv2.countNonZero(region & mask) > 0.08 * row["area"]:
            continue
        cv2.fillPoly(blocked, [row["poly"]], 1)
        centers[tuple(np.rint(row["xy"][::-1]).astype(int))] = 1
        objects.append(row)
