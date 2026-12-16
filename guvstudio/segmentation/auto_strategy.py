"""Compare enrollment detectors using only the selected frame and locating channel."""

from dataclasses import replace
from time import perf_counter

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.segmentation.boundary import _refine
from guvstudio.segmentation.edge_circle import measure_edge

# Stable order is the tie breaker. Hybrid and Hough share a proposal generator.
MODES = ("hybrid", "edge_circle", "hough", "contour")
FAMILY = {"hybrid": "hough", "hough": "hough", "edge_circle": "edge", "contour": "threshold"}
theta = np.linspace(0.0, 2 * np.pi, 48, endpoint=False)
DIRECTIONS = np.column_stack((np.cos(theta), np.sin(theta))).astype("float32")


def _native_evidence(raw, obj, scale, unit, membrane):
    center = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
    radius = obj["r"] * scale
    # Apply the same two raw-image checks to every detector. A bright-rim or
    # bright-disk outline is tested first; a signed radial gradient also allows
    # native dark boundaries and faint rings without a membrane assignment.
    native = _refine(raw, obj, scale, unit, membrane, "auto")
    ring = native["edge_status"] == "原图膜峰"
    if native["edge_status"].startswith("原图"):
        poly = (native["poly"] + 0.5) * scale - 0.5
        support = native["edge_support"]
    else:
        edge = measure_edge(raw, *center, radius)
        if edge is None:
            return None
        center, poly, support, _ = edge
    radius = np.sqrt(cv2.contourArea(poly) / np.pi)
    return (center, radius, float(support), ring)


def _shape_flags(raw, center, radius):
    """Test the outside of a subspot and long edges crossing a putative lumen."""
    x, y = center
    extent = int(np.ceil(3 * radius)) + 2
    x0, y0 = np.maximum(0, np.floor(center).astype(int) - extent)
    patch = raw[y0 : int(y) + extent + 1, x0 : int(x) + extent + 1].astype("float32")
    base, high = np.percentile(patch[::2, ::2], [12, 98])
    radii = np.float32([0.35, 0.65, 0.85, 0.95, 1.0, 1.05, 1.3, 1.5, 1.7]) * radius
    coords = (center - [x0, y0] + radii[:, None, None] * DIRECTIONS).astype("float32")
    profiles = cv2.remap(
        patch, coords[:, :, 0], coords[:, :, 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    inside = float(np.median(profiles[:6].max(axis=0)))
    outside = np.median(profiles[6:], axis=0)
    contrast = inside - base
    low, upper = np.percentile(outside, [20, 80])
    # A dark disk need not have dark exterior pixels.
    uneven = contrast > max(2.0, 0.12 * (high - base)) and (
        low - base > 0.55 * contrast or (upper - base > 0.72 * contrast and upper - low > 0.52 * contrast)
    )

    # Normalize coordinates to a small square, filtering at the local scale.
    # A few internal bright pixels are allowed: only a strong connected ridge
    # extending across the core counts as evidence that several objects touch.
    axis = np.arange(-24, 25, dtype="float32") / 19.0
    dx, dy = np.meshgrid(axis, axis)
    patch = cv2.remap(
        patch,
        (x - x0 + radius * dx).astype("float32"),
        (y - y0 + radius * dy).astype("float32"),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    smooth = cv2.GaussianBlur(patch, (0, 0), 1.0)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    strength = cv2.magnitude(gx, gy)
    distance = np.hypot(dx, dy)
    rim_strength = np.percentile(strength[(distance > 0.84) & (distance < 1.16)], 77)
    inner = (strength > max(0.80 * rim_strength, 2.0)) & (distance < 0.74)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(inner.astype("uint8"), connectivity=8)
    touches_core = set(np.unique(labels[distance < 0.30]))
    divided = any(
        label in touches_core and max(w, h) >= 19 and area >= 20
        for label, (_, _, w, h, area) in enumerate(stats[1:count], 1)
    )
    return bool(uneven), divided


def choose_candidate_mode(raw_locator, source, options, cancel=lambda: None):
    """Return the winning manual key, JSON audit and its original candidates.

    The entire candidate cohort of the winning mode remains available to the
    usual seeded sampler. Quality flags are used for comparing detectors only.
    """
    from guvstudio.core.geometry import SIDE
    from guvstudio.imaging.display import resize_plane
    from guvstudio.imaging.sources import spatial_scale
    from guvstudio.segmentation.detection import objects_for

    start = perf_counter()
    layer, shape, native = resize_plane(raw_locator)
    scale = native / SIDE
    unit = spatial_scale(source)
    membrane = source.membrane is not None
    groups = {}
    evidence = []
    by_geometry = {}
    reports = {}
    for mode in MODES:
        cancel()
        before = perf_counter()
        objs = objects_for(layer, shape, scale * unit, replace(options, candidate_mode=mode), membrane)
        groups[mode] = objs
        measured = 0
        for obj in objs:
            cancel()
            # Identical proposals from hybrid and Hough need only one native check.
            key = (obj["x"], obj["y"], obj["r"], obj["poly"].tobytes())
            if key not in by_geometry:
                edge = _native_evidence(raw_locator, obj, scale, unit, membrane)
                by_geometry[key] = None if edge is None else (*edge, *_shape_flags(raw_locator, *edge[:2]))
            entry = by_geometry[key]
            if entry is not None:
                measured += 1
                evidence.append((mode, *entry))
        reports[mode] = dict(
            candidates=len(objs),
            checked=len(objs),
            supported=measured,
            suspect=0,
            divided_interiors=0,
            agreement=0,
            rim_supported=0,
            mean_support=0.0,
            score=0.0,
            seconds=round(perf_counter() - before, 4),
        )

    credible = {mode: [] for mode in MODES}
    if evidence:
        centers = np.array([item[1] for item in evidence])
        radii = np.array([item[2] for item in evidence])
        families = np.array([FAMILY[item[0]] for item in evidence])
        tree = cKDTree(centers)
        max_radius = float(radii.max())
        for mode, center, radius, support, ring, uneven, divided in evidence:
            cancel()
            neighbors = tree.query_ball_point(center, max_radius)
            adjacent_radii = radii[neighbors]
            dist = np.linalg.norm(centers[neighbors] - center, axis=1)
            corroborated = np.any(
                (families[neighbors] != FAMILY[mode])
                & (dist < 0.33 * radius)
                & (adjacent_radii >= 0.76 * radius)
                & (adjacent_radii <= 1.32 * radius)
            )
            # Smaller detected highlights can lie on a larger vesicle. Restrict
            # this check to actually measured larger outlines, allowing normal
            # contact between neighboring, separately centered vesicles.
            enclosed = np.any((adjacent_radii > 1.65 * radius) & (dist + 0.20 * radius < adjacent_radii))
            if divided:
                reports[mode]["divided_interiors"] += 1
            if enclosed or ((uneven or divided) and not corroborated):
                reports[mode]["suspect"] += 1
            else:
                credible[mode].append((support, bool(corroborated), ring))

    # A membrane label makes a closed ridge (brighter than both shoulders)
    # more informative than a filled spot. Apply this preference only when a
    # detector finds at least three separate, supported rims on the seed image.
    compare_rims = membrane and any(sum(item[2] for item in group) >= 3 for group in credible.values())
    for mode, accepted in credible.items():
        stats = reports[mode]
        if not accepted:
            continue
        supports, agreement, rims = zip(*accepted)
        mean = float(np.mean(supports))
        # The ordinary sampler draws uniformly from all candidates. Estimate
        # the image evidence it would retain at the requested cohort size;
        # unsupported/suspect entries contribute zero to this mean.
        quality = np.array(supports) * (0.75 + 0.25 * np.array(agreement))
        if compare_rims:
            quality *= 0.35 + 0.65 * np.array(rims)
        coverage = min(1.0, stats["checked"] / options.samples)
        stats.update(
            agreement=sum(agreement),
            rim_supported=sum(rims),
            mean_support=round(mean, 4),
            score=round(100 * coverage * float(quality.sum()) / stats["checked"], 3),
        )

    winner = max(MODES, key=lambda mode: reports[mode]["score"])
    if reports[winner]["score"] > 0.0:
        reason = "根据原图闭合边缘、可用候选比例、目标覆盖和跨方法位置一致性选择。"
        if compare_rims:
            reason += "定位膜通道中检出多条亮环，评分优先考虑内外两侧均变暗的完整膜峰。"
        scores = sorted((item["score"] for item in reports.values()), reverse=True)
        if len(credible[winner]) < 5:
            reason += "可核对的对象少于 5 个，建议查看入组帧叠图。"
        elif scores[0] - scores[1] < 3.0:
            reason += "前两种方法得分接近，可对照入组帧叠图。"
    else:
        reason = "入组帧缺少足以区分方法的可靠边缘证据，沿用默认混合检测。"
    report = dict(
        selected=winner,
        modes=reports,
        membrane_rim_weighted=bool(compare_rims),
        total_seconds=round(perf_counter() - start, 4),
        reason=reason,
    )
    return winner, report, groups[winner]
