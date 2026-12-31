"""Recover closed interiors from observed boundaries in the native image."""

from collections import defaultdict
from math import pi, sqrt

import cv2
import numpy as np

from guvstudio.segmentation.outline_profile import (
    WIDE_AREA,
    _broad_trace,
    _edge_support,
    _verify_boundary,
    normalize_contrast,
)
from guvstudio.segmentation.outline_profile import outer_measurement as outer_measurement

# Native-scale decisions for the three GUI policies. Higher required support
# means more of each boundary must be directly visible around the object.
_POLICY = {
    "quantity": dict(threshold=0.77, votes=2, edge=0.72, faint=0.69, wide=0.83),
    "balanced": dict(threshold=1.0, votes=2, edge=0.78, faint=0.79, wide=0.90),
    "quality": dict(threshold=1.22, votes=3, edge=0.86, faint=None, wide=None),
}


def gap_outline(obj):
    return (obj.get("recovery_evidence") or {}).get("method") == "outline_gap"


def needs_alignment(observations):
    """A track can change membrane flanks even within one detection pass."""
    kinds = set()
    for obj in observations:
        # An optional gap check must not move a previously uniform track
        # onto a different membrane landmark.
        if gap_outline(obj):
            continue
        kind = obj.get("outlineKind") or (obj.get("freeOutline") or "").partition(" · ")[0]
        kinds.add((bool(obj.get("weakBoundary")), kind))
        if len(kinds) > 1:
            return True
    return False


def aligned_outlines(observations):
    """Use the original measurements to choose a landmark for the whole ID."""
    pairs = [(obj, obj.pop("_outer", None)) for obj in observations]
    if any(not outer and not gap_outline(obj) for obj, outer in pairs):
        return
    for obj, outer in pairs:
        if outer:
            obj.update(outer)
        else:
            # The ID is supported, but the supplementary image cannot support
            # a comparable size. Do not report the inner diameter as outer.
            obj.update(edge_valid=False, edge_status="补检帧外侧梯度证据不足", edge_support=0.0)
        yield obj


def _closed_regions(wall, minimum, cancel):
    _, labels, stats, _ = cv2.connectedComponentsWithStats(1 - wall, connectivity=4)
    height, width = wall.shape
    interior_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    possible = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] >= minimum) + 1
    for i, k in enumerate(possible):
        if i % 128 == 0:
            cancel()
        x, y, w, h, pixels = stats[k].tolist()
        if (
            w < 7
            or h < 7
            or pixels < 0.22 * w * h
            or x < 2
            or y < 2
            or x + w > width - 2
            or y + h > height - 2
        ):
            continue
        patch = (labels[y : y + h, x : x + w] == k).view(np.uint8)
        # Thin spaces between membranes are closed too. Require a genuine interior.
        if not cv2.countNonZero(
            cv2.erode(patch, interior_kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
        ):
            continue
        contours, _ = cv2.findContours(patch, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        poly = max(contours, key=cv2.contourArea)
        area = cv2.contourArea(poly)
        if area < minimum or pixels < 0.73 * area:
            continue
        poly[:, 0, 0] += x
        poly[:, 0, 1] += y
        yield poly, (x, y, x + w, y + h), area


def _polygon_overlap(a, b):
    ax, ay, ar, ab = a["box"]
    bx, by, br, bb = b["box"]
    left, top = max(ax, bx), max(ay, by)
    width, height = min(ar, br) - left, min(ab, bb) - top
    if min(width, height) <= 0:
        return 0.0
    if width * height < 0.48 * min(a["area"], b["area"]):
        return 0.0
    origin = np.array([left, top], dtype=np.int32)
    masks = [cv2.fillPoly(np.zeros((height, width), np.uint8), [r["poly"] - origin], 1) for r in (a, b)]
    return min(1.0, cv2.countNonZero(masks[0] & masks[1]) / min(a["area"], b["area"]))


def _has_narrow_neck(poly, box, area):
    """Report connected lobes separated by a deep constriction, without inventing a cut."""
    x, y, right, bottom = box
    origin = np.array([x - 1, y - 1], dtype=np.int32)
    mask = np.zeros((bottom - y + 2, right - x + 2), np.uint8)
    cv2.fillPoly(mask, [poly - origin], 1)
    distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    depth = float(distance.max())
    if depth < 6:
        return False
    # Two unequal lobes can disappear at different erosion depths. Only probe
    # extra depths for smooth contours, where texture is unlikely to split a core.
    smooth = area >= 400 and cv2.arcLength(poly, True) < 1.18 * cv2.arcLength(cv2.convexHull(poly), True)
    for level in (0.79, 0.72, 0.60, 0.5, 0.84) if smooth else (0.79,):
        count, labels, stats, centers = cv2.connectedComponentsWithStats(np.uint8(distance >= level * depth))
        if count < 3:
            continue
        min_area, separation = (0.003, 1.15) if smooth else (0.026, 1.50)
        lobes = [
            k
            for k in range(1, count)
            if stats[k, cv2.CC_STAT_AREA] >= min_area * area
            and float(distance[labels == k].max()) >= (level + 0.05) * depth
        ]
        if any(
            np.linalg.norm(centers[i] - centers[j]) > separation * depth
            for pos, i in enumerate(lobes)
            for j in lobes[pos + 1 :]
        ):
            return True
    return False


def _edge_maps(smooth, gradient):
    for sigma, levels in ((3.0, (1.15, 1.65)), (7.0, (1.10, 1.65, 2.45)), (12.0, (1.55, 2.3, 3.4))):
        yield "rim", smooth - cv2.GaussianBlur(smooth, (0, 0), sigma), levels
    yield "gradient", gradient, (1.75, 2.55, 3.6)


def _pinched(poly, area):
    """Opposing deep indentations can indicate two different-sized connected lobes."""
    hull = cv2.convexHull(poly, returnPoints=False)
    if len(hull) < 3:
        return False
    # Thin contacts can cause a contour to visit the same vertex twice.
    if np.any(np.diff(hull.ravel()) < 0) and np.any(np.diff(hull.ravel()) > 0):
        return True
    defects = cv2.convexityDefects(poly, hull)
    if defects is None:
        return False
    depths = defects[:, 0, 3] / 256.0
    return np.count_nonzero(depths > 0.105 * sqrt(area)) >= 2


def _cells(box, grid):
    x, y, right, bottom = box
    return [
        (a, b)
        for a in range(x // grid, (right - 1) // grid + 1)
        for b in range(y // grid, (bottom - 1) // grid + 1)
    ]


def _add_supplement(proposals, points, support, kind, minimum, solidity=0.84):
    moments = cv2.moments(points)
    area = moments["m00"]
    if area < minimum or area < solidity * cv2.contourArea(cv2.convexHull(points)) or _pinched(points, area):
        return
    center = np.array([moments["m10"] / area, moments["m01"] / area])
    x, y, w, h = cv2.boundingRect(points)
    proposals.append(
        dict(
            poly=points,
            box=(x, y, x + w, y + h),
            area=area,
            xy=center,
            support=support,
            votes=1,
            kind=kind,
            recovered=True,
        )
    )


def _matched_core(cores, current, grid):
    # Only broaden the normal search when two scales give the same interior.
    seen = set()
    for cell in _cells(current["box"], grid):
        for first in cores.get(cell, ()):
            if id(first) in seen:
                continue
            seen.add(id(first))
            if (
                0.75 * first["area"] < current["area"] < 1.25 * first["area"]
                and _polygon_overlap(first, current) > 0.92
                and not _has_narrow_neck(first["poly"], first["box"], first["area"])
            ):
                return first
    return None


def _accept_supplements(proposals, objects, unresolved, accepted, grid, cancel):
    for row in sorted(proposals, key=lambda candidate: -candidate["support"]):
        cancel()
        cells = _cells(row["box"], grid)
        near = {i for cell in cells for i in accepted[cell]}
        if any(_polygon_overlap(row, other) > 0.45 for other in unresolved):
            continue
        if any(
            _polygon_overlap(row, objects[i]) > 0.45
            for i in near
            if objects[i]["area"] > 0.10 * row["area"] or objects[i].get("recovered")
        ):
            continue
        for cell in cells:
            accepted[cell].append(len(objects))
        objects.append(row)


def _supplement(raw, objects, unresolved, accepted, grid, minimum, sensitivity, policy, cancel):
    """Search for faint boundaries separately so existing measurements retain priority."""
    normalized = normalize_contrast(raw)
    if normalized is None:
        return
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    proposals = []
    cores = defaultdict(list)
    fixed = np.array([o["xy"] for o in objects]).reshape(-1, 2)
    sizes = np.array([o["area"] for o in objects])
    # The first (lowest) threshold on each scale supplies conservative
    # interiors for the optional wide search. Every threshold also runs the
    # ordinary local verification pass independently.
    scales = ((2.0, (1.65, 2.35, 2.65)), (2.8, (1.35, 1.9)))
    for index, (sigma, levels) in enumerate(scales):
        cancel()
        smooth = cv2.GaussianBlur(normalized, (0, 0), sigma)
        gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=0.125)
        gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=0.125)
        magnitude = cv2.magnitude(gx, gy)
        for level in levels:
            wall = cv2.morphologyEx(np.uint8(magnitude > level / sensitivity), cv2.MORPH_CLOSE, kernel)
            for outline, box, area in _closed_regions(wall, max(minimum, 60 * sigma**2), cancel):
                poly = outline.reshape(-1, 2)
                hull_area = cv2.contourArea(cv2.convexHull(poly))
                if area < 0.78 * hull_area:
                    continue
                x, y, right, bottom = box
                if np.any(
                    (sizes > 0.10 * area)
                    & (fixed[:, 0] >= x)
                    & (fixed[:, 0] < right)
                    & (fixed[:, 1] >= y)
                    & (fixed[:, 1] < bottom)
                ):
                    continue
                if level == levels[0] and area >= WIDE_AREA:
                    core = dict(poly=poly, box=box, area=area)
                    if index == 0:
                        for cell in _cells(box, grid):
                            cores[cell].append(core)
                    else:
                        first = _matched_core(cores, core, grid)
                        if first is not None:
                            traced = _broad_trace(normalized, first["poly"], first["area"], policy["wide"])
                            if traced is not None:
                                points, support = traced
                                _add_supplement(
                                    proposals,
                                    np.int32(np.rint(points)),
                                    support,
                                    "gradient",
                                    minimum,
                                    solidity=0.88,
                                )
                if area < 0.82 * hull_area:
                    continue
                measured = _verify_boundary(poly, smooth, gx, gy, sigma, policy["faint"])
                if measured is not None and not _has_narrow_neck(poly, box, area):
                    _add_supplement(proposals, *measured, minimum)
    _accept_supplements(proposals, objects, unresolved, accepted, grid, cancel)


def _clean_alternative(row):
    # Reject a dark interstice with a jagged outline between nearby vesicles.
    hull = cv2.convexHull(row["poly"])
    return row["area"] >= 0.82 * cv2.contourArea(hull) and cv2.arcLength(
        row["poly"], True
    ) <= 1.62 * cv2.arcLength(hull, True)


def _reserve_alternative(row, samples, gx, gy, noise, required):
    # A representative may fail where a smooth membrane touches a local
    # punctum. Check independent candidates for that same type of boundary.
    choices = [r for r in samples if r is not row and r["kind"] == row["kind"]]
    for alt in sorted(choices, key=lambda r: abs(r["area"] - row["area"])):
        support = _edge_support(alt["poly"], gx, gy, noise)
        if (
            support >= required
            and _clean_alternative(alt)
            and not _has_narrow_neck(alt["poly"], alt["box"], alt["area"])
        ):
            return alt | dict(recovered=True, support=support, votes=1)
    return None


def detect(raw, side, unit, sensitivity, policy, cancel, *, minimum_diameter=0.0, include_regions=True):
    """Use persistence across edge thresholds to verify irregular, possibly touching outlines."""
    if min(raw.shape) < 12:
        return [], []
    height, width = raw.shape
    smooth = cv2.GaussianBlur(raw.astype(np.float32, copy=False), (0, 0), 0.85)
    residual = raw[::4, ::4] - smooth[::4, ::4]
    noise = float(1.4826 * np.median(np.abs(residual - np.median(residual))))
    if noise <= 0:
        noise = max(float(np.ptp(smooth)) * 0.006, 1e-6)
    minimum = max(48.0, pi * (minimum_diameter / (2 * unit)) ** 2)
    rules = _POLICY[policy]
    threshold = rules["threshold"] / sensitivity
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=0.125)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=0.125)
    groups, bins = [], defaultdict(list)
    grid = 32
    closure_kernel = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    for kind, evidence, levels in _edge_maps(smooth, cv2.magnitude(gx, gy)):
        for strength in levels:
            cancel()
            wall = np.uint8(evidence > threshold * strength * noise)
            wall = cv2.morphologyEx(wall, cv2.MORPH_CLOSE, closure_kernel)
            touched = set()
            for poly, box, area in _closed_regions(wall, minimum, cancel):
                moments = cv2.moments(poly)
                cx, cy = moments["m10"] / moments["m00"], moments["m01"] / moments["m00"]
                xy = np.array([cx, cy])
                x, y, right, bottom = box
                row = dict(poly=poly.reshape(-1, 2), box=box, area=area, xy=xy, kind=kind)
                span = 0.22 * min(right - x, bottom - y)
                neighbours = (
                    i
                    for u in range(int((cx - span) // grid), int((cx + span) // grid) + 1)
                    for v in range(int((cy - span) // grid), int((cy + span) // grid) + 1)
                    for i in bins.get((u, v), ())
                    if i not in touched
                )
                for i in neighbours:
                    original, matches = groups[i]
                    if 0.69 <= area / original["area"] <= 1.44 and _polygon_overlap(row, original) >= 0.87:
                        matches.append(row)
                        break
                else:
                    i = len(groups)
                    bins[int(cx // grid), int(cy // grid)].append(i)
                    groups.append((row, [row]))
                touched.add(i)

    proposals = []
    for _, rows in groups:
        if len(rows) >= rules["votes"]:
            rim = [r for r in rows if r["kind"] == "rim"]
            geometry = sorted(rim or rows, key=lambda r: r["area"])
            proposals.append((len(rows), geometry[len(geometry) // 2], rows))
    objects, unresolved, accepted = [], [], defaultdict(list)
    scale = max(height, width) / side
    # Resolve smaller compartments before considering enclosing outlines.
    proposals.sort(key=lambda entry: (entry[1]["area"], -entry[0]))
    reserves = []
    for votes, row, samples in proposals:
        cancel()
        cells = _cells(row["box"], grid)
        near = {i for cell in cells for i in accepted[cell]}
        conflicts = [objects[i] for i in near if _polygon_overlap(row, objects[i]) >= 0.55]
        if conflicts:
            # A tiny punctum must not veto a well supported larger interior.
            if (
                rules["faint"] is None
                or any(o["area"] > 0.10 * row["area"] for o in conflicts)
                or not _clean_alternative(row)
            ):
                continue
        support = _edge_support(row["poly"], gx, gy, noise)
        if support < rules["edge"]:
            if rules["faint"] is not None and row["area"] >= 600 and support >= rules["edge"] - 0.25:
                alt = _reserve_alternative(row, samples, gx, gy, noise, rules["edge"])
                if alt is not None:
                    reserves.append(alt)
            continue
        if _has_narrow_neck(row["poly"], row["box"], row["area"]):
            if not any(_polygon_overlap(row, prior) >= 0.55 for prior in unresolved):
                unresolved.append(row)
            continue
        for cell in cells:
            accepted[cell].append(len(objects))
        objects.append(row | {"votes": votes, "support": support})

    if rules["faint"] is not None:
        del smooth, gx, gy, evidence, wall
        _supplement(raw, objects, unresolved, accepted, grid, minimum, sensitivity, rules, cancel)
        # Fallbacks may add missed candidates but must not replace a previously
        # verified boundary or change which flank was measured on other frames.
        _accept_supplements(reserves, objects, unresolved, accepted, grid, cancel)
    if policy == "quantity":
        from guvstudio.segmentation.dense_outlines import append_dense
        from guvstudio.segmentation.outline_conflicts import resolve_conflicts

        append_dense(raw, objects, minimum, noise, sensitivity, cancel)
        unresolved.extend(resolve_conflicts(raw, objects, minimum, noise, cancel))

    # Legacy direct callers can still inspect rejected outlines. The analysis
    # pipeline needs the overlap checks above, not a second pass to draw boxes.
    boxes = []
    if include_regions:
        boxes = [
            [float(v) for v in row["box"]]
            for row in unresolved
            if not any(_polygon_overlap(row, other) >= 0.55 for other in objects)
        ]
    if policy == "quantity":
        from guvstudio.segmentation.outline_landmark import refine_dense

        refine_dense(raw, objects, noise, minimum, cancel)
    result = []
    for row in objects:
        area = row["area"]
        radius = sqrt(area / pi)
        x, y = (row["xy"] + 0.5) / scale - 0.5
        result.append(
            dict(
                x=float(x),
                y=float(y),
                r=radius / scale,
                d=2 * radius * unit,
                area=area * unit**2,
                poly=((row["poly"] + 0.5) / scale - 0.5).astype(np.float32),
                quality=min(100, 60 + 8 * row["votes"]),
                edge=False,
                outlineKind=row["kind"],
                freeOutlineSupport=row["support"],
                weakBoundary=bool(row.get("recovered")),
                **(dict(denseOutline=True) if row["kind"] == "dense" else {}),
                freeOutline=(
                    ("原图明暗过渡边界" if row.get("measuredTransition") else "原图局部明暗轮廓")
                    + " · 密集轮廓补检"
                    + {"joined": " · 碎片合并", "split": " · 相邻分离"}.get(row.get("conflictAction"), "")
                )
                if row["kind"] == "dense"
                else ("原图闭合膜带内侧轮廓" if row["kind"] == "rim" else "原图闭合梯度轮廓")
                + (" · 弱边缘补检" if row.get("recovered") else ""),
            )
        )
    return result, boxes
