"""Additional planar geometry from an observed, calibrated closed polygon."""

import math

import cv2
import numpy as np

NAMES = (
    "最大Feret径",
    "最小Feret径",
    "Feret径比",
    "矩等效长轴",
    "矩等效短轴",
    "偏心率",
    "伸长度",
    "长轴方向",
    "凸包面积",
    "外接矩形填充度",
    "凸包周长",
    "凸度",
)
UNITS = (
    "length",
    "length",
    "ratio",
    "length",
    "length",
    "ratio",
    "ratio",
    "degree",
    "area",
    "ratio",
    "length",
    "ratio",
)
NOTES = (
    "轮廓上最远两点的直线距离。弯曲杆的中心线可能更长。",
    "能夹住整个轮廓的两条平行线之间的最小距离。局部腰宽可能更小。",
    "最大 Feret 径除以最小 Feret 径。两种距离可以取自不同方向。",
    "与轮廓内部均匀填充区域具有相同二阶中心矩的椭圆的长轴全长。",
    "同一个矩等效椭圆的短轴全长。矩等效轴允许超出轮廓。",
    "矩等效椭圆的偏心率，等于 √[1 − (短轴 / 长轴)²]。越接近 1 越细长。",
    "1 − 矩等效短轴 / 长轴。等轴为 0，越大越细长。",
    "矩等效长轴相对图像向右的顺时针角度，范围 [0°, 180°)。短长轴比 ≥ 0.95 时方向不稳定，留空。",
    "包围整个轮廓的最小凸多边形面积。轮廓有凹陷时会大于实测面积。",
    "实测面积除以最小面积旋转外接矩形的面积。越接近 1，轮廓越填满矩形。",
    "连接轮廓最外侧顶点形成的凸包的周长，跳过向内凹陷。",
    "凸包周长除以实测轮廓周长。边缘凹陷或锯齿都会使该比值降低。",
)


def _feret(hull, lines=None):
    """Opposite support points on a counterclockwise hull, O(h log h) time and O(h) space."""
    p = hull.reshape(-1, 2).astype(np.float64)
    edges = np.empty_like(p)
    edges[:-1] = p[1:] - p[:-1]
    edges[-1] = p[0] - p[-1]
    dx, dy = edges.T
    # Convex hull edges turn monotonically. The first edge past the opposite
    # direction starts at a farthest support point for the current edge.
    angle = np.arctan2(dy, dx)
    angle = (angle - angle[0]) % math.tau
    opposite = np.searchsorted(angle, (angle + math.pi) % math.tau) % len(p)
    x, y = (p[opposite] - p).T
    cross = x * dy - y * dx
    widths_sq = cross * cross / (dx * dx + dy * dy)
    # Parallel edges can tie at either endpoint after angle rounding. Test adjacent
    # vertices too, without allocating a dense all-pairs distance matrix.
    diameter_sq = 0.0
    for offset in (0, -1, 1):
        if offset:
            x, y = (p[(opposite + offset) % len(p)] - p).T
        for endpoint, distances in enumerate((x * x + y * y, (x - dx) ** 2 + (y - dy) ** 2)):
            best = distances.max()
            if best > diameter_sq:
                diameter_sq = best
                if lines is not None:
                    i = distances.argmax()
                    pair = [(i + endpoint) % len(p), (opposite[i] + offset) % len(p)]
    if lines is not None:
        # Place the width guide centrally between the tangential extents. Its
        # endpoints lie on the two supporting lines, not necessarily on the contour.
        edge = edges[widths_sq.argmin()]
        tangent = edge / math.hypot(*edge)
        normal = np.array([-tangent[1], tangent[0]])
        along = p @ tangent
        across = p @ normal
        middle = tangent * ((along.min() + along.max()) / 2)
        lines.extend([p[pair], np.array([middle + normal * across.min(), middle + normal * across.max()])])
    return math.sqrt(diameter_sq), math.sqrt(widths_sq.min())


def measure(outline, area, *, guides=None):
    """Return the extended columns in NAMES order. Missing geometry never implies a circle.

    As in morphology.measure(), area calibrates the polygon with one isotropic scale.
    For a uniformly filled ellipse the principal variances are the squared full axes / 16.
    On success, the optional guides list receives the preview polygon and the two
    Feret lines in original outline coordinates, without the measurement scale.
    """
    missing = [None] * len(NAMES)
    if outline is None or area is None:
        return missing
    try:
        area = float(area)
        p = np.asarray(outline, dtype=np.float64).reshape(-1, 2)
    except (TypeError, ValueError, OverflowError):
        return missing
    if area <= 0 or not math.isfinite(area) or len(p) < 3 or not np.isfinite(p).all():
        return missing
    # Recenter before the OpenCV float32 conversion to preserve small distant contours
    # and limit cancellation in second moments of nearly circular objects.
    with np.errstate(over="ignore"):
        origin = (p.min(axis=0) + p.max(axis=0)) * 0.5
        p = (p - origin).astype(np.float32)
    if not np.isfinite(p).all():
        return missing
    m = cv2.moments(p)
    a = m["m00"]
    if a <= 0 or not math.isfinite(a):
        return missing
    hull = cv2.convexHull(p, clockwise=False)
    hull_area = cv2.contourArea(hull)
    perimeter = cv2.arcLength(p, True)
    w, h = cv2.minAreaRect(p)[1]
    if a > hull_area * 1.00001 or perimeter <= 0 or w <= 0 or h <= 0:
        return missing
    lines = [] if guides is not None else None
    longest, shortest = _feret(hull, lines)
    if shortest <= 0:
        return missing
    xx, yy, xy = m["mu20"] / a, m["mu02"] / a, m["mu11"] / a
    diff = math.hypot(xx - yy, 2 * xy)
    major, minor = (xx + yy + diff) / 2, (xx + yy - diff) / 2
    if minor <= 0 or not math.isfinite(major):
        return missing
    scale = math.sqrt(area / a)
    axis_ratio = math.sqrt(minor / major)
    hull_length = cv2.arcLength(hull, True)
    result = (
        longest * scale,
        shortest * scale,
        longest / shortest,
        4 * math.sqrt(major) * scale,
        4 * math.sqrt(minor) * scale,
        math.sqrt(1 - minor / major),
        1 - axis_ratio,
        math.degrees(math.atan2(2 * xy, xx - yy)) / 2,
        hull_area * scale * scale,
        min(1.0, a / (w * h)),
        hull_length * scale,
        min(1.0, hull_length / perimeter),
    )
    if not all(map(math.isfinite, result)):
        return missing
    values = [round(x, 6) for x in result]
    values[7] = round(values[7] % 180, 6) if axis_ratio < 0.95 else None
    if guides is not None:
        preview = cv2.approxPolyDP(p, 0.22, True).reshape(-1, 2)
        if len(preview) < 3:
            preview = p
        guides.extend(
            [
                (preview + origin).round(3).ravel().tolist(),
                (lines[0] + origin).round(6).ravel().tolist(),
                (lines[1] + origin).round(6).ravel().tolist(),
            ]
        )
    return values
