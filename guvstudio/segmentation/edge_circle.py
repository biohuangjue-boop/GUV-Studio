"""Circular proposals and a polarity-independent contour supported by image gradients."""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

ANGLES = np.linspace(0, 2 * np.pi, 96, endpoint=False)
DIRECTIONS = np.column_stack((np.cos(ANGLES), np.sin(ANGLES)))


def edge_proposals(layer, sensitivity):
    h, w = layer.shape
    half = cv2.resize(layer, (max(1, w // 2), max(1, h // 2)), interpolation=cv2.INTER_AREA)
    low, high = np.percentile(half, [1, 99.8])
    if high <= low:
        high = half.max()
    if high <= low or min(half.shape) < 8:
        return []
    im = np.uint8(np.clip((half - low) * (255 / (high - low)), 0, 255))
    im = cv2.GaussianBlur(im, (0, 0), 0.85)
    circles = cv2.HoughCircles(
        im,
        cv2.HOUGH_GRADIENT,
        1,
        6,
        param1=60,
        param2=17 / sensitivity,
        minRadius=3,
        maxRadius=min(44, min(im.shape) // 2),
    )
    if circles is None:
        return []
    sx, sy = w / im.shape[1], h / im.shape[0]
    return [((x + 0.5) * sx - 0.5, (y + 0.5) * sy - 0.5, r * (sx + sy) / 2) for x, y, r in circles[0]]


def measure_edge(raw, x, y, r, sensitivity=1.0, polarity=None):
    # Work in native pixels inside a small patch. Keep the fitted circle as a
    # spatial prior and retain the observed edge shape for area and fit QC.
    if r < 3.5:
        return None
    band = max(2.5, 0.19 * r)
    margin = int(np.ceil(r + band + 4))
    h, w = raw.shape
    if min(x, y, w - 1 - x, h - 1 - y) < 0.85 * r:
        return None
    left, top = max(0, int(x) - margin), max(0, int(y) - margin)
    patch = raw[top : int(y) + margin + 1, left : int(x) + margin + 1].astype("float32")
    smooth = cv2.GaussianBlur(patch, (0, 0), 1.0)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    noise = max(0.3, float(np.median(np.hypot(gx, gy))))
    origin = np.array([x, y], float)
    center = origin.copy()
    radius = r
    for iteration in range(3):
        width = band if iteration == 0 else max(2.0, 0.10 * r)
        offsets = np.arange(-width, width + 0.49, 0.5)
        grid = center - [left, top] + (radius + offsets[:, None, None]) * DIRECTIONS
        maps = grid.astype("float32")
        dx, dy = [cv2.remap(g, maps[:, :, 0], maps[:, :, 1], cv2.INTER_LINEAR) for g in (gx, gy)]
        radial = dx * DIRECTIONS[:, 0] + dy * DIRECTIONS[:, 1]
        if polarity is None:
            scores = [np.median((p * radial).max(axis=0)) for p in (-1, 1)]
            polarity = (-1, 1)[int(np.argmax(scores))]
        response = polarity * radial
        ix = np.argmax(response / (1 + 0.30 * (offsets[:, None] / width) ** 2), axis=0)
        j = np.arange(len(ANGLES))
        peak = response[ix, j]
        good = (ix > 0) & (ix < len(offsets) - 1) & (peak > 2.5 * noise / sensitivity)
        good &= peak > 0.78 * np.hypot(dx[ix, j], dy[ix, j])
        if good.mean() < (0.53 if iteration == 0 else 0.70):
            return None
        a = response[np.maximum(0, ix - 1), j]
        b = response[np.minimum(ix + 1, len(offsets) - 1), j]
        delta = np.clip(0.25 * (b - a) / np.maximum(2 * peak - a - b, 1e-6), -0.25, 0.25)
        dr = offsets[ix] + delta
        if iteration < 2:
            design = np.column_stack((DIRECTIONS[good], np.ones(good.sum())))
            step = np.linalg.lstsq(design, dr[good], rcond=None)[0]
            center += step[:2]
            radius += step[2]
            if np.linalg.norm(center - origin) > 0.25 * r or abs(radius - r) > 0.28 * r:
                return None
    valid = np.flatnonzero(good)
    if np.diff(np.r_[valid, valid[0] + len(ANGLES)]).max() > len(ANGLES) / 6:
        return None
    deviations = np.interp(ANGLES, ANGLES[good], dr[good], period=2 * np.pi)
    poly = (center + (radius + gaussian_filter1d(deviations, 1.0, mode="wrap"))[:, None] * DIRECTIONS).astype(
        "float32"
    )
    if np.any(poly < 1) or np.any(poly >= [w - 1, h - 1]):
        return None
    return center, poly, float(good.mean()), polarity


def edge_candidates(layer, scale, min_diameter, sensitivity):
    for x, y, r in edge_proposals(layer, sensitivity):
        result = measure_edge(layer, x, y, r, sensitivity)
        if result is None:
            continue
        center, poly, support, _ = result
        area = cv2.contourArea(poly)
        radius = np.sqrt(area / np.pi)
        if 2 * radius * scale >= min_diameter:
            yield dict(
                x=float(center[0]),
                y=float(center[1]),
                r=radius,
                area=area * scale**2,
                d=2 * radius * scale,
                poly=poly,
                quality=100 * support,
                edge=False,
            )


def refine_edge(raw, obj, native_scale, unit):
    origin = (np.array([obj["x"], obj["y"]]) + 0.5) * native_scale - 0.5
    result = measure_edge(raw, *origin, obj["r"] * native_scale)
    if result is None:
        return {**obj, "edge_status": "粗轮廓待复核", "edge_support": None}
    _, poly, support, polarity = result
    area = cv2.contourArea(poly)
    radius = np.sqrt(area / np.pi)
    return {
        **obj,
        "poly": ((poly + 0.5) / native_scale - 0.5).astype("float32"),
        "r": radius / native_scale,
        "area": area * unit**2,
        "d": 2 * radius * unit,
        "edge_support": support,
        "edge_status": "原图圆形约束边缘（向外变暗）" if polarity == -1 else "原图圆形约束边缘（向外变亮）",
    }
