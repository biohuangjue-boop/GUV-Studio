"""Find touching outlines without turning an unresolved cluster into counted spheres."""

from collections import defaultdict
from dataclasses import replace
from itertools import chain

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.segmentation.edge_circle import DIRECTIONS, edge_proposals, measure_edge
from guvstudio.segmentation.multiscale import extend_candidates


def _pair_records(points, radii):
    if not len(points):
        return
    tree = cKDTree(points)
    largest = radii.max()
    for i, (x, r) in enumerate(zip(points, radii, strict=True)):
        for j in sorted(tree.query_ball_point(x, 1.05 * (r + largest))):
            if j <= i:
                continue
            s = radii[j]
            distance = float(np.linalg.norm(points[j] - x))
            if min(r, s) / max(r, s) >= 0.42 and 0.65 * (r + s) <= distance <= 1.045 * (r + s):
                yield i, j, distance / (r + s)


def _locate(raw, position, radius, scale, unit, sensitivity):
    edge = measure_edge(raw, *position, radius, sensitivity)
    if edge is None:
        return None
    center, poly, support, _ = edge
    area = float(cv2.contourArea(poly))
    r = float(np.sqrt(area / np.pi))
    if support < 0.77 or not 0.75 <= r / radius <= 1.25:
        return None
    x, y = (center + 0.5) / scale - 0.5
    return dict(
        x=float(x),
        y=float(y),
        r=r / scale,
        d=2 * r * unit,
        area=area * unit**2,
        poly=((poly + 0.5) / scale - 0.5).astype("float32"),
        quality=100 * support,
        edge=False,
    )


def _edge_votes(raw, center, radius):
    """Count gradients consistent with a circular arc in the current frame."""
    if radius < 4:
        return np.zeros(len(DIRECTIONS), dtype=bool)
    margin = int(np.ceil(1.28 * radius)) + 4
    x, y = np.maximum(0, np.floor(center).astype(int) - margin)
    x2, y2 = np.minimum(raw.shape[::-1], np.ceil(center + margin + 1).astype(int))
    if min(x2 - x, y2 - y) < 7:
        return np.zeros(len(DIRECTIONS), dtype=bool)
    tile = cv2.GaussianBlur(raw[y:y2, x:x2].astype("float32"), (0, 0), 0.9)
    gx = cv2.Sobel(tile, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(tile, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    noise = max(0.3, float(np.median(np.hypot(gx, gy))))
    coords = (center - [x, y] + radius * np.linspace(0.86, 1.14, 9)[:, None, None] * DIRECTIONS).astype(
        "float32"
    )
    dx, dy = [cv2.remap(g, coords[:, :, 0], coords[:, :, 1], cv2.INTER_LINEAR) for g in (gx, gy)]
    radial = abs(dx * DIRECTIONS[:, 0] + dy * DIRECTIONS[:, 1])
    return ((radial > 2.8 * noise) & (radial > 0.80 * np.hypot(dx, dy))).any(axis=0)


def inspect(raw, objects, side, unit, options, cancel, *, include_regions=True):
    """Reject unsupported lobes. Keep optional region coordinates for legacy callers."""
    scale = max(raw.shape) / side
    if options.detection_policy == "quantity":
        # Broaden independent proposals before tracking. Keep the chosen
        # baseline detector, then verify candidates at additional scales.
        if options.candidate_mode != "multiscale":
            extras = replace(options, sensitivity=max(1.18, options.sensitivity), diameter=0.1)
            objects, _ = extend_candidates(raw, objects, side, unit, extras, cancel)
        objects, regions = _inspect_extended(raw, objects, scale, unit, options, cancel)
        if include_regions:
            return objects, [[float(z) for z in (*low, *high)] for low, high in regions]
        return objects, []
    points, radii = _geometry(objects, scale)
    for i, j, ratio in _pair_records(points, radii):
        if ratio < 0.98:
            objects[i]["nearContact"] = objects[j]["nearContact"] = True
    return objects, []


def _geometry(objects, scale):
    centers = (np.array([(o["x"], o["y"]) for o in objects], dtype=float).reshape(-1, 2) + 0.5) * scale - 0.5
    return centers, np.array([o["r"] for o in objects], dtype=float) * scale


def _lobe_proposals(image):
    """Use the interior distance peaks of a connected bright outline as lobe guesses."""
    work = cv2.GaussianBlur(image.astype("float32"), (0, 0), 0.8)
    low, high = np.percentile(work[::3, ::3], [25, 99.7])
    if high <= low:
        return
    contours, _ = cv2.findContours(
        np.uint8(work > low + 0.34 * (high - low)), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    for outline in contours:
        x, y, w, h = cv2.boundingRect(outline)
        if min(w, h) < 10 or max(w, h) > 0.32 * max(image.shape) or len(outline) < 12:
            continue
        area = cv2.contourArea(outline)
        perimeter = cv2.arcLength(outline, True)
        if perimeter <= 0 or not 0.32 <= 4 * np.pi * area / perimeter**2 < 0.86:
            continue
        mask = np.zeros((h + 2, w + 2), dtype="uint8")
        cv2.drawContours(mask, [outline - np.array([x - 1, y - 1], dtype="int32")], 0, 1, cv2.FILLED)
        distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
        radius = float(distance.max())
        if radius < 5:
            continue
        width = 2 * max(2, int(round(0.28 * radius))) + 1
        peaks = np.uint8(
            (distance == cv2.dilate(distance, np.ones((width, width), "uint8"))) & (distance >= 0.47 * radius)
        )
        n, _, _, centers = cv2.connectedComponentsWithStats(peaks)
        if n < 3 or n > 8:
            continue
        for cx, cy in centers[1:]:
            r = float(distance[round(cy), round(cx)])
            yield float(cx + x - 1), float(cy + y - 1), r


def _inspect_extended(raw, objects, scale, unit, options, cancel):
    objects = list(objects)
    p, r = _geometry(objects, scale)
    points = list(p)
    radii = list(r)
    owners = list(range(len(objects)))
    # The lower Hough threshold proposes lobes in dense fields. Each accepted
    # vesicle still needs independent raw edge evidence.
    factor = min(1.0, 1000 / max(raw.shape))
    small = cv2.resize(raw, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    proposal_bins = defaultdict(list)
    grid = 16
    proposals = chain(_lobe_proposals(small), edge_proposals(small, max(1.28, options.sensitivity)))
    for i, (x, y, radius) in enumerate(proposals):
        if i % 64 == 0:
            cancel()
        xy = (np.array([x, y]) + 0.5) / factor - 0.5
        radius /= factor
        if not 4.5 <= radius <= 0.13 * max(raw.shape):
            continue
        if len(p):
            d = np.linalg.norm(p - xy, axis=1)
            if np.any((d < 0.36 * np.minimum(r, radius)) & (r / radius > 0.57) & (r / radius < 1.75)):
                continue
        reach = 0.30 * radius
        low = np.floor((xy - reach) / grid).astype(int)
        high = np.floor((xy + reach) / grid).astype(int)
        nearby = (
            row
            for i in range(low[0], high[0] + 1)
            for j in range(low[1], high[1] + 1)
            for row in proposal_bins.get((i, j), ())
        )
        if any(
            np.linalg.norm(q - xy) < 0.30 * min(s, radius) and 0.64 < s / radius < 1.56 for q, s in nearby
        ):
            continue
        proposal_bins[tuple(np.floor(xy / grid).astype(int))].append((xy, radius))
        points.append(xy)
        radii.append(radius)
        owners.append(None)
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    radii = np.asarray(radii)
    if not len(points):
        return objects, []
    votes = {}
    fitted = {}
    accepted = []
    unresolved = []
    # Strong, nearly touching fits are preferred over oblique competing lobes.
    pairs = sorted(_pair_records(points, radii), key=lambda row: (abs(row[2] - 0.98), row[0], row[1]))
    for pair, (i, j, ratio) in enumerate(pairs):
        if pair % 64 == 0:
            cancel()
        if owners[i] is not None and owners[j] is not None:
            if ratio < 0.98:
                objects[owners[i]]["nearContact"] = objects[owners[j]]["nearContact"] = True
            continue
        vector = points[j] - points[i]
        vector /= np.linalg.norm(vector)
        a, b = [], []
        for k, direction in ((i, vector), (j, -vector)):
            if k not in votes:
                votes[k] = _edge_votes(raw, points[k], radii[k])
            dot = DIRECTIONS @ direction
            a.append(float(votes[k][dot < 0.12].mean()))
            b.append(float(votes[k][dot > 0.55].mean()))
        if min(a) < 0.74:
            continue
        if min(b) >= 0.56:
            for k in (i, j):
                if owners[k] is None and k not in fitted:
                    fitted[k] = _locate(raw, points[k], radii[k], scale, unit, max(1.12, options.sensitivity))
            if all(owners[k] is not None or fitted[k] is not None for k in (i, j)):
                accepted.append((i, j))
                continue
        if ratio < 0.97 and min(b) < 0.72:
            unresolved.append((i, j))
    for i, j in accepted:
        cancel()
        if all(owners[k] is not None for k in (i, j)):
            continue
        pending = []
        for k in (i, j):
            if owners[k] is not None:
                continue
            obj = fitted[k]
            xy = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
            existing = [*objects, *pending]
            if existing:
                centers, sizes = _geometry(existing, scale)
                d = np.linalg.norm(centers - xy, axis=1)
                curr = obj["r"] * scale
                if np.any(d < 0.49 * np.minimum(sizes, curr)):
                    break
            pending.append(obj)
        else:
            for k, obj in zip([k for k in (i, j) if owners[k] is None], pending, strict=True):
                owners[k] = len(objects)
                objects.append(obj)
            for k in (i, j):
                objects[owners[k]]["contactSplit"] = True
    # Suppress extra detections inside a cluster without individually supported edges.
    regions = []
    pending_lobes = set()
    merged_detections = set()
    for i, j in unresolved:
        if owners[i] is not None and owners[j] is not None:
            continue
        pending_lobes.update((i, j))
        midpoint = (points[i] + points[j]) * 0.5
        separation = float(np.linalg.norm(points[i] - points[j]))
        centers, base_radii = _geometry(objects, scale)
        for k in np.flatnonzero(
            (np.linalg.norm(centers - midpoint, axis=1) < 0.22 * separation)
            & (base_radii >= 0.94 * max(radii[i], radii[j]))
        ):
            if k in (owners[i], owners[j]) or objects[k].get("contactSplit"):
                continue
            if np.max(np.linalg.norm(points[[i, j]] - centers[k], axis=1)) < 0.88 * base_radii[k]:
                merged_detections.add(k)
        rr = radii[[i, j], None]
        xy = points[[i, j]]
        low = (xy - rr).min(axis=0)
        high = (xy + rr).max(axis=0)
        for region in regions:
            a, b = region
            overlap = np.maximum(0, np.minimum(high, b) - np.maximum(low, a))
            if overlap.prod() >= 0.42 * min((b - a).prod(), (high - low).prod()):
                region[0] = np.minimum(low, a)
                region[1] = np.maximum(high, b)
                break
        else:
            regions.append([low, high])
    objects = [o for k, o in enumerate(objects) if k not in merged_detections]
    for k, owner in enumerate(owners):
        if k % 64 == 0:
            cancel()
        if owner is not None or k in pending_lobes:
            continue
        if k not in votes:
            votes[k] = _edge_votes(raw, points[k], radii[k])
        if votes[k].mean() < 0.88:
            continue
        obj = _locate(raw, points[k], radii[k], scale, unit, max(1.12, options.sensitivity))
        if obj is None:
            continue
        center, sizes = _geometry(objects, scale)
        xy = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
        radius = obj["r"] * scale
        if any(np.all(xy >= low) and np.all(xy <= high) for low, high in regions):
            continue
        if np.any(np.linalg.norm(center - xy, axis=1) < 0.56 * (sizes + radius)):
            continue
        objects.append(obj)
    return objects, regions
