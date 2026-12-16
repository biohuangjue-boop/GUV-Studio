"""Per-observation evidence for a resolved, nearly round single vesicle."""

import cv2
import numpy as np
from scipy.spatial import cKDTree

REASONS = {
    "missing_image": "没有可用的定位原图",
    "invalid_geometry": "缺少有效中心或半径",
    "low_resolution": "原图像素不足以确认形状",
    "border": "轮廓接近或超出视野边界",
    "weak_edge": "清晰的原图边缘方位不足",
    "open_arc": "原图边缘有较长的连续缺口",
    "nonround": "原图边缘半径变化明显",
    "irregular_outline": "实测轮廓明显拉长或凹陷",
    "contact_split": "黏连处已识别独立轮廓",
    "overlap": "与另一候选的投影实质重叠",
    "internal_edge": "中心区域有连续强边界，单球身份不清",
}
_ANGLE = np.arange(48) * (2 * np.pi / 48)
_DIR = np.column_stack((np.cos(_ANGLE), np.sin(_ANGLE))).astype("float32")
_DIST = np.linspace(0.47, 1.55, 37, dtype="float32")
_DX = _DIR[:, 0, None] * _DIST
_DY = _DIR[:, 1, None] * _DIST
_SEARCH = np.where((_DIST >= 0.62) & (_DIST <= 1.40))[0]
_ROW = np.arange(len(_DIR))
_AXIS = np.arange(-12, 13, dtype="float32") / 13
_IX, _IY = np.meshgrid(_AXIS, _AXIS)
_CORE = _IX * _IX + _IY * _IY < 0.72**2
_INNER = _IX * _IX + _IY * _IY < 0.30**2


def _coordinates(obj, scale, unit):
    if not isinstance(obj, dict):
        return None
    try:
        x, y = (float(obj[k]) for k in ("x", "y"))
        r = float(obj["r"]) * scale if obj.get("r") is not None else float(obj["d"]) / (2 * unit)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    point = np.array([(x + 0.5) * scale - 0.5, (y + 0.5) * scale - 0.5, r])
    return point if np.isfinite(point).all() and r > 0 else None


def _irregular(obj):
    # Native independently measured outlines can veto an elongated/concave
    # object. A smooth or synthesized circle never supplies positive evidence.
    contour = obj.get("measured_outline")
    if contour is None and str(obj.get("edge_status", "")).startswith("原图"):
        contour = obj.get("poly")
    if contour is None:
        return False
    points = np.asarray(contour, dtype="float32")
    if points.size < 10 or points.size % 2 or not np.isfinite(points).all():
        return False
    points = points.reshape(-1, 2)
    hull = cv2.contourArea(cv2.convexHull(points))
    if hull <= 0:
        return True
    axes = cv2.fitEllipse(points)[1]
    return min(axes) < 0.74 * max(axes) or cv2.contourArea(points) < 0.88 * hull


def _overlap_fraction(a, b, distance):
    """Intersection area as fractions of each projected disk."""
    if distance >= a + b:
        return 0.0, 0.0
    if distance <= abs(a - b):
        area = np.pi * min(a, b) ** 2
    else:
        u = np.clip((distance**2 + a * a - b * b) / (2 * distance * a), -1.0, 1.0)
        v = np.clip((distance**2 + b * b - a * a) / (2 * distance * b), -1.0, 1.0)
        area = a * a * np.arccos(u) + b * b * np.arccos(v) - distance * a * np.sqrt(max(0.0, 1.0 - u * u))
    return float(area / (np.pi * a * a)), float(area / (np.pi * b * b))


def _neighbors(points):
    overlap = np.zeros(len(points))
    if len(points) < 2:
        return overlap
    xy, radii = points[:, :2], points[:, 2]
    tree = cKDTree(xy)
    for i, center in enumerate(xy):
        # Query from the larger disk only. This bounds the search for small
        # objects even when the same field contains a few very large vesicles.
        for j in tree.query_ball_point(center, 2 * radii[i]):
            if j == i or radii[j] > radii[i] or (radii[j] == radii[i] and j < i):
                continue
            large, small = _overlap_fraction(radii[i], radii[j], np.linalg.norm(center - xy[j]))
            if small >= 0.14:
                overlap[j] = max(overlap[j], small)
                if large >= 0.065:
                    overlap[i] = max(overlap[i], large)
    return overlap


def _gap(valid):
    good = np.flatnonzero(valid)
    return (np.diff(np.r_[good, good[0] + len(valid)]).max() - 1) / len(valid) if len(good) else 1.0


def _edge_rays(profile, gx, gy, radius, noise):
    # One polarity per object. Luminous and dark disks, as well as either flank
    # of a membrane, can supply evidence. Each ray must locate its own edge.
    radial = gx * _DIR[:, 0, None] + gy * _DIR[:, 1, None]
    magnitude = np.hypot(gx, gy)
    local_range = np.percentile(profile, 95, axis=1) - np.percentile(profile, 5, axis=1)
    offset = int(np.clip(round(max(1.0, 0.065 * radius) / (0.03 * radius)), 2, 6))
    best = None
    for polarity in (1.0, -1.0):
        signed = polarity * radial
        # A light positional preference breaks ties between adjacent edges.
        j = _SEARCH[np.argmax(signed[:, _SEARCH] / (1.0 + 0.8 * abs(_DIST[_SEARCH] - 1.0)), axis=1)]
        strength = signed[_ROW, j]
        contrast = polarity * (
            profile[_ROW, np.minimum(j + offset, len(_DIST) - 1)] - profile[_ROW, np.maximum(j - offset, 0)]
        )
        valid = (
            (strength > 0.95 * noise)
            & (strength >= 0.72 * magnitude[_ROW, j])
            & (contrast > 2.8 * noise)
            & (contrast >= 0.32 * local_range)
            & (j > _SEARCH[0])
            & (j < _SEARCH[-1])
        )
        rank = (int(valid.sum()), float(np.median(strength[valid])) if valid.any() else 0.0)
        if best is None or rank > best[0]:
            best = rank, valid, _DIST[j], strength
    _, valid, distances, strength = best
    return valid, distances, strength


def _divided(core_gradient, nominal_gradient, noise):
    strong = _CORE & (core_gradient >= max(0.72 * nominal_gradient, 2.6 * noise))
    if not np.any(strong & _INNER):
        return False
    _, labels, stats, _ = cv2.connectedComponentsWithStats(strong.astype("uint8"), connectivity=8)
    for label in np.unique(labels[strong & _INNER]):
        _, _, width, height, pixels = stats[label]
        if pixels >= 14 and max(width, height) >= 14:
            return True
    return False


def _maps(raw):
    plane = np.asarray(raw, dtype="float32")
    clean = cv2.GaussianBlur(plane, (5, 5), 0.9)
    gx = cv2.Sobel(clean, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(clean, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    return clean, gx, gy, plane - clean, cv2.magnitude(gx, gy)


def _local_maps(raw, x, y, radius):
    # Avoid allocating several full-resolution float copies of a large mosaic.
    # The halo also covers the Gaussian and Sobel kernels at the outermost ray.
    h, w = raw.shape
    extent = int(np.ceil(1.55 * radius)) + 5
    left, top = max(0, int(x) - extent), max(0, int(y) - extent)
    patch = raw[top : min(h, int(y) + extent + 2), left : min(w, int(x) + extent + 2)]
    px, py = x - left, y - top
    if max(patch.shape) > 1536:
        factor = 1536 / max(patch.shape)
        patch = cv2.resize(patch, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
        px, py, radius = (px + 0.5) * factor - 0.5, (py + 0.5) * factor - 0.5, radius * factor
    return _maps(patch), px, py, radius


def assess_frame(raw, objects, native_size, unit_scale, *, neighbours=()):
    """Return one JSON-safe decision per input object, preserving its order."""
    if not len(objects):
        return []
    rows = [dict(keep=False, reasons=[]) for _ in objects]
    if raw is None or np.ndim(raw) != 2 or not np.size(raw):
        return [dict(keep=False, reasons=["missing_image"]) for _ in objects]
    from guvstudio.core.geometry import SIDE

    scale = float(native_size) / SIDE
    indexed = []
    for i, obj in enumerate(objects):
        point = _coordinates(obj, scale, unit_scale)
        if point is None:
            rows[i]["reasons"].append("invalid_geometry")
        else:
            indexed.append((i, point))
    if not indexed:
        return rows
    points = np.array([p for _, p in indexed])
    other = [p for o in neighbours if (p := _coordinates(o, scale, unit_scale)) is not None]
    overlaps = _neighbors(np.vstack([points, other]) if other else points)
    raw = np.asarray(raw)
    h, w = raw.shape
    shared = _maps(raw) if raw.size <= 5_000_000 else None

    def sample(image, xx, yy):
        return cv2.remap(image, xx, yy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    for local, (idx, point) in enumerate(indexed):
        row = rows[idx]
        reasons = row["reasons"]
        x, y, radius = point
        if objects[idx].get("contactSplit"):
            reasons.append("contact_split")
        if objects[idx].get("nearContact") or objects[idx].get("contactSplit"):
            row["contact"] = "已识别独立轮廓" if objects[idx].get("contactSplit") else "与邻球接触"
        if overlaps[local]:
            reasons.append("overlap")
            row["overlapFraction"] = round(float(overlaps[local]), 3)
        if min(x, y, w - 1 - x, h - 1 - y) < radius + 1.0:
            reasons.append("border")
        if radius < 4.5:
            reasons.append("low_resolution")
        if "border" in reasons or "low_resolution" in reasons:
            continue
        if shared is None:
            (clean, gx, gy, residual, grad), x, y, radius = _local_maps(raw, x, y, radius)
        else:
            clean, gx, gy, residual, grad = shared
        xx, yy = np.float32(x + radius * _DX), np.float32(y + radius * _DY)
        profile = sample(clean, xx, yy)
        hf = sample(residual, xx[::3, ::3], yy[::3, ::3])
        if not np.isfinite(profile).all() or not np.isfinite(hf).all():
            reasons.append("weak_edge")
            continue
        # Local native-pixel noise, not the fluorescence mean or absolute brightness.
        noise = max(1e-12, 1.48 * float(np.median(abs(hf - np.median(hf)))))
        valid, distances, strength = _edge_rays(
            profile, sample(gx, xx, yy), sample(gy, xx, yy), radius, noise
        )
        support, gap = float(valid.mean()), float(_gap(valid))
        row.update(edgeCoverage=round(support, 3), gapFraction=round(gap, 3))
        if support < 0.77:
            reasons.append("weak_edge")
        if gap > 0.17:
            reasons.append("open_arc")
        if support >= 0.55:
            # The first harmonic describes an off-center seed. Remove its shift
            # before testing the independently observed spread of edge radii.
            fitted = np.linalg.lstsq(
                np.column_stack((np.ones(valid.sum()), _DIR[valid])), distances[valid], rcond=None
            )[0]
            centered = distances[valid] - _DIR[valid] @ fitted[1:]
            q10, q90 = np.percentile(centered, [10, 90])
            spread = float((q90 - q10) / max(0.1, fitted[0]))
            row["radialSpread"] = round(spread, 3)
            if spread > 0.24 or np.linalg.norm(fitted[1:]) > 0.31:
                reasons.append("nonround")
            core_gradient = sample(grad, np.float32(x + radius * _IX), np.float32(y + radius * _IY))
            if _divided(core_gradient, np.median(strength[valid]), noise):
                reasons.append("internal_edge")
        if _irregular(objects[idx]):
            reasons.append("irregular_outline")
        row["keep"] = not reasons
    return rows
