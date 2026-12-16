"""Measure native-image contour evidence along local normals without a circle prior."""

from math import pi, sqrt

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

# The wider search is only appropriate for well resolved interiors. Pixel counts
# refer to native data, never to the downsampled review image.
WIDE_AREA = 2000.0


def normalize_contrast(raw, stride=4):
    """Contrast transform for boundary tests only. Measured intensities stay raw."""
    low, high = np.percentile(raw[::stride, ::stride], [3, 99.7])
    if not high > low:
        return None
    return cv2.sqrt(np.maximum(raw.astype(np.float32, copy=False) - float(low), 0) / float(high - low)) * 100


def _sample_outline(poly):
    closed = np.empty((len(poly) + 1, 2), dtype=np.float64)
    closed[:-1], closed[-1] = poly, poly[0]
    delta = closed[1:] - closed[:-1]
    arc = np.empty(len(closed))
    arc[0] = 0.0
    np.cumsum(np.hypot(delta[:, 0], delta[:, 1]), out=arc[1:])
    n = min(320, max(24, int(arc[-1] / 1.4)))
    samples = np.arange(n) * (arc[-1] / n)
    points = np.empty((n, 2))
    for axis in (0, 1):
        points[:, axis] = np.interp(samples, arc, closed[:, axis])
    return points


def _normals(points):
    tangent = np.empty_like(points)
    tangent[2:-2] = points[4:] - points[:-4]
    tangent[:2] = points[2:4] - points[-2:]
    tangent[-2:] = points[:2] - points[-4:-2]
    tangent[:, 1] *= -1
    tangent /= np.maximum(1e-6, np.hypot(tangent[:, 0], tangent[:, 1]))[:, None]
    return tangent[:, ::-1]


def _edge_support(poly, gx, gy, noise):
    """Check original-image gradients along local polygon normals."""
    points = _sample_outline(poly)
    normals = _normals(points)
    grid = np.float32(points[:, None] + normals[:, None] * np.arange(-3.0, 3.1, 0.75)[None, :, None])
    dx, dy = (cv2.remap(layer, grid, None, cv2.INTER_LINEAR) for layer in (gx, gy))
    projected = abs(dx * normals[:, 0, None] + dy * normals[:, 1, None])
    supported = ((projected >= 1.1 * noise) & (projected >= 0.67 * np.hypot(dx, dy))).any(axis=1)
    return float(supported.mean())


def _verify_boundary(poly, smooth, gx, gy, sigma, minimum_support):
    """Check both sides of a gap-closed proposal and locate a consistent intensity transition."""
    points = gaussian_filter1d(_sample_outline(poly), 2.0, axis=0, mode="wrap")
    normals = _normals(points)
    if cv2.contourArea(poly, oriented=True) > 0:
        normals *= -1
    offsets = np.arange(-4.0, 6 * sigma + 5)
    grid = np.float32(points[:, None] + normals[:, None] * offsets[None, :, None])
    intensity, dx, dy = (
        cv2.remap(layer, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        for layer in (smooth, gx, gy)
    )
    signed = dx * normals[:, 0, None] + dy * normals[:, 1, None]
    aligned = abs(signed) >= 0.74 * np.hypot(dx, dy)
    nearby = (offsets >= -1) & (offsets <= 3.5 * sigma)
    strong = aligned & nearby & (abs(signed) > 2.25 / sigma)
    inside = intensity[:, :4].mean(axis=1)
    outside = intensity[:, -4:].mean(axis=1)
    crest = intensity[:, nearby].max(axis=1)
    falling = ((signed < 0) & strong).any(axis=1) & (inside - outside > 4)
    rising = ((signed > 0) & strong).any(axis=1) & (np.minimum(crest - inside, crest - outside) > 4)
    visible = falling | rising
    support = float(visible.mean())
    if support < minimum_support:
        return None
    valid = np.flatnonzero(visible)
    if np.diff(np.r_[valid, valid[0] + len(points)]).max() - 1 > 0.20 * len(points):
        return None
    # Prefer the inner flank of a visible membrane, otherwise the falling edge
    # of a bright lumen. Displacements stay local, including across short gaps.
    polarity = 1 if rising.mean() >= 0.55 else -1
    peak = np.argmax(np.where(strong, signed * polarity / (1 + 0.035 * offsets**2), 0.0), axis=1)
    good = rising if polarity == 1 else falling
    if good.mean() < 0.50:
        return None
    step = np.interp(np.arange(len(points)), np.flatnonzero(good), offsets[peak[good]], period=len(points))
    step = gaussian_filter1d(step, 1.5, mode="wrap")
    measured = np.rint(points + normals * step[:, None]).astype(np.int32)
    height, width = smooth.shape
    if np.any(measured < 1) or np.any(measured >= (width - 1, height - 1)):
        return None
    # Resolve folds where adjacent normals meet inside a tight concavity.
    x, y, w, h = cv2.boundingRect(measured)
    origin = np.array([x - 1, y - 1], np.int32)
    patch = cv2.fillPoly(np.zeros((h + 2, w + 2), np.uint8), [measured - origin], 1)
    contours, _ = cv2.findContours(patch, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boundary = max(contours, key=cv2.contourArea).reshape(-1, 2) + origin
    return boundary, support, "rim" if polarity == 1 else "gradient"


def _broad_trace(normalized, poly, area, minimum_support):
    """Find the outer gradient when puncta or adjacent rims interrupt the inner flank.

    The smoothed hull places the probes. Each point is then allowed to move
    inward or outward along its normal. Reject large unsupported arcs, weak
    contrast, or a dark interstice surrounded by bright objects.
    """
    hull = cv2.convexHull(poly).reshape(-1, 2)
    samples = _sample_outline(hull)
    n = len(samples)
    points = gaussian_filter1d(samples, max(2, n * 0.024), axis=0, mode="wrap")
    normals = _normals(points)
    if cv2.contourArea(hull, oriented=True) > 0:
        normals *= -1
    span = float(np.clip(sqrt(area) * 0.23, 11, 26))
    x, y, w, h = cv2.boundingRect(hull)
    pad = int(span + 7)
    left, top = max(0, x - pad), max(0, y - pad)
    patch = normalized[top : y + h + pad, left : x + w + pad]
    smooth = cv2.GaussianBlur(patch, (0, 0), 1.15)
    offsets = np.arange(-0.6 * span - 4, span + 4.01, 0.5)
    grid = np.float32(points[:, None] - (left, top) + normals[:, None] * offsets[None, :, None])
    profiles = cv2.remap(smooth, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    gradient = profiles[:, :-8] - profiles[:, 8:]
    offsets = offsets[4:-4]
    strength = gaussian_filter1d(np.clip(gradient, -1, 18), max(1.0, n / 180.0), axis=0, mode="wrap")
    # A short local search is favored. Isolated bright patches should not
    # displace probes far from the rest of this frame's edge.
    prior = ((offsets - 3.0) / (0.46 * span)) ** 2
    peaks = np.argmax(strength - prior, axis=1)
    guide = gaussian_filter1d(median_filter(offsets[peaks], size=9, mode="wrap"), n * 0.018, mode="wrap")
    central = ((offsets - np.median(guide)) / (0.22 * span)) ** 2
    peaks = np.argmax(
        strength - prior - 0.9 * central - ((offsets[None, :] - guide[:, None]) / (0.28 * span)) ** 2, axis=1
    )
    outside = profiles[:, -5:].mean(axis=1)
    contrast = profiles.max(axis=1) - outside
    interior = profiles[:, :4].mean(axis=1) - outside
    valid = (peaks > 1) & (peaks < len(offsets) - 2) & (strength[np.arange(n), peaks] > 4.5) & (contrast > 6)
    support = float(valid.mean())
    if support < minimum_support or (interior > 4).mean() < 0.38:
        return None
    good = np.flatnonzero(valid)
    if np.diff(np.r_[good, good[0] + n]).max() - 1 > 0.14 * n:
        return None
    step = np.interp(np.arange(n), good, offsets[peaks[good]], period=n)
    measured = np.float32(points + normals * gaussian_filter1d(step, n * 0.009, mode="wrap")[:, None])
    if np.any(measured < 1) or np.any(measured >= (normalized.shape[1] - 1, normalized.shape[0] - 1)):
        return None
    new_area = cv2.contourArea(measured)
    if not 0.85 * area <= new_area <= 2.00 * area:
        return None
    return measured, support


def _outer_candidate(raw, poly, area):
    if area >= WIDE_AREA and area >= 0.82 * cv2.contourArea(cv2.convexHull(poly)):
        x, y, w, h = cv2.boundingRect(poly)
        left, top = max(0, x - 35), max(0, y - 35)
        patch = raw[top : y + h + 35, left : x + w + 35]
        normalized = normalize_contrast(patch, stride=3)
        if normalized is not None:
            trace = _broad_trace(normalized, np.float32(poly - (left, top)), area, 0.83)
            if trace is not None:
                measured, support = trace
                measured = np.float32(measured + (left, top))
                a = cv2.contourArea(measured)
                if 0.88 * cv2.contourArea(cv2.convexHull(measured)) <= a <= 1.65 * area:
                    return measured, support

    # Small or nonconvex targets require a tighter band following the outline.
    width = int(np.clip(round(0.115 * sqrt(area)), 2, 24))
    x, y, w, h = cv2.boundingRect(poly)
    pad = max(16, width + 3)
    left, top = max(0, x - pad), max(0, y - pad)
    patch = raw[top : y + h + pad, left : x + w + pad]
    origin = np.array([left, top], dtype=np.int32)
    # Remove narrow spurs and fill short indentations before computing normals.
    mask = np.zeros(patch.shape, np.uint8)
    cv2.fillPoly(mask, [np.int32(np.rint(poly - origin))], 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * width + 1, 2 * width + 1))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    curve = max(contours, key=cv2.contourArea).reshape(-1, 2)
    if cv2.contourArea(curve) < 0.82 * area:
        return None
    points = gaussian_filter1d(_sample_outline(curve), 1.3, axis=0, mode="wrap")
    normals = _normals(points)
    if cv2.contourArea(curve, oriented=True) > 0:
        normals *= -1
    offsets = np.arange(-np.clip(0.4 * width, 3, 6), np.clip(width + 4, 10, 15) + 0.1, 0.5)
    grid = np.float32(points[:, None] + normals[:, None] * offsets[None, :, None])
    smooth = cv2.GaussianBlur(patch.astype(np.float32), (0, 0), 1.1)
    values = cv2.remap(smooth, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    noise = max(1e-5, 1.48 * float(np.median(abs(patch - smooth))))
    gradient = (values[:, :-4] - values[:, 4:]) / noise
    offsets = offsets[2:-2]
    prior = 0.02 * (offsets - 2) ** 2
    strength = gaussian_filter1d(np.minimum(gradient, 10.0), 1.1, mode="wrap", axis=0)
    peaks = np.argmax(strength - prior, axis=1)
    guide = gaussian_filter1d(median_filter(offsets[peaks], size=7, mode="wrap"), 2, mode="wrap")
    peaks = np.argmax(strength - prior - 0.095 * (offsets[None, :] - guide[:, None]) ** 2, axis=1)
    valid = (peaks > 0) & (peaks < len(offsets) - 1) & (strength[np.arange(len(peaks)), peaks] > 1.1)
    good = np.flatnonzero(valid)
    if valid.mean() < 0.70 or np.diff(np.r_[good, good[0] + len(points)]).max() - 1 > 0.20 * len(points):
        return None
    step = np.interp(np.arange(len(points)), good, offsets[peaks[good]], period=len(points))
    measured = np.float32(points + normals * gaussian_filter1d(step, 1.3, mode="wrap")[:, None] + origin)
    if np.any(measured < 1) or np.any(measured >= (raw.shape[1] - 1, raw.shape[0] - 1)):
        return None
    new_area = cv2.contourArea(measured)
    if not 0.70 * area <= new_area <= 2.25 * area:
        return None
    return measured, float(valid.mean())


def _refine_native_edge(raw, measured):
    """Recheck the exact landmark on linear intensity after contrast-based search."""
    points = gaussian_filter1d(_sample_outline(measured), 1.25, axis=0, mode="wrap")
    normals = _normals(points)
    if cv2.contourArea(measured, oriented=True) > 0:
        normals *= -1
    x, y, w, h = cv2.boundingRect(measured)
    left, top = max(0, x - 10), max(0, y - 10)
    patch = raw[top : y + h + 10, left : x + w + 10].astype(np.float32, copy=False)
    smooth = cv2.GaussianBlur(patch, (0, 0), 1.1)
    noise = max(1e-6, 1.48 * float(np.median(abs(patch - smooth))))
    offsets = np.arange(-6.0, 6.01, 0.5)
    grid = np.float32(points[:, None] - (left, top) + normals[:, None] * offsets[None, :, None])
    values = cv2.remap(smooth, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    gradient = (values[:, :-4] - values[:, 4:]) / noise
    offsets = offsets[2:-2]
    signal = gaussian_filter1d(np.clip(gradient, -1, 16), 1.1, axis=0, mode="wrap")
    peaks = np.argmax(signal - 0.035 * offsets**2, axis=1)
    valid = (peaks > 0) & (peaks < len(offsets) - 1) & (signal[np.arange(len(points)), peaks] > 1.1)
    good = np.flatnonzero(valid)
    if valid.mean() < 0.70 or np.diff(np.r_[good, good[0] + len(points)]).max() - 1 > 0.20 * len(points):
        return measured
    step = np.interp(np.arange(len(points)), good, offsets[peaks[good]], period=len(points))
    refined = np.float32(points + normals * gaussian_filter1d(step, 1.4, mode="wrap")[:, None])
    if np.any(refined < 1) or np.any(refined >= (raw.shape[1] - 1, raw.shape[0] - 1)):
        return measured
    return refined


def outer_measurement(raw, obj, scale, unit):
    """Use only pixels in the current frame to measure a common outer landmark."""
    poly = np.float32((obj["poly"] + 0.5) * scale - 0.5)
    initial_area = cv2.contourArea(poly)
    trace = _outer_candidate(raw, poly, initial_area)
    if trace is None:
        return None
    measured, support = trace
    if initial_area >= WIDE_AREA:
        measured = _refine_native_edge(raw, measured)
    area = cv2.contourArea(measured)
    if not 0.70 * initial_area <= area <= 2.25 * initial_area:
        return None
    radius = sqrt(area / pi)
    label = "原图闭合轮廓 · 统一外侧梯度" + (" · 弱边缘补检" if obj.get("weakBoundary") else "")
    return dict(
        poly=((measured + 0.5) / scale - 0.5).astype(np.float32),
        r=radius / scale,
        area=area * unit**2,
        d=2 * radius * unit,
        edge_status=label,
        freeOutline=label,
        edge_support=support,
        freeOutlineSupport=support,
    )
