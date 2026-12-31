"""Find a strong, non-concentric edge crossing the interior of a round target.

This is a local ambiguity screen. It neither splits objects nor defines a
diameter. An internal structure can satisfy this test even without a neighbor.
Store the actual sampled edge points for inspection, not another fitted disk.
"""

import cv2
import numpy as np

_RADIUS = 30
_AXIS = np.arange(-39, 40, dtype="float32") / _RADIUS
_X, _Y = np.meshgrid(_AXIS, _AXIS)
_DIST = np.hypot(_X, _Y)
_INSIDE = _DIST < 0.79
_BACKGROUND = _DIST < 0.53


_RIM = (_DIST > 0.84) & (_DIST < 1.15)
_ANGLES = np.arange(64) * np.pi / 32
_NORMALS = np.float32(np.c_[np.cos(_ANGLES), np.sin(_ANGLES)])
_OFFSETS = np.linspace(-0.20, 0.20, 11, dtype="float32")
_CLOSE = np.ones((5, 5), np.uint8)
_STEPS = ((0, 5), (2, 5), (4, 4), (5, 2), (5, 0), (5, -2), (4, -4), (2, -5))


def _points(point, mask):
    x, y, r = point
    xy = np.c_[x + r * _X[mask], y + r * _Y[mask]]
    if len(xy) > 96:
        xy = xy[np.linspace(0, len(xy) - 1, 96, dtype=int)]
    return np.round(xy.astype(float), 2).ravel().tolist()


def _ridge(point, image, smooth):
    """Look for a thin bright ridge with darker pixels on BOTH flanks.

    A single step or a group of bright flecks is not a reliable chord.
    All spans and widths below are fractions of the target radius.
    """
    detail = smooth - cv2.GaussianBlur(smooth, (0, 0), 5.0)
    rim = float(np.percentile(detail[_RIM], 85))
    if rim < 0.055:
        return None
    bright = _INSIDE & (detail >= max(0.037, 0.32 * rim))
    count = np.count_nonzero(bright)
    if count < 39 or count > 0.22 * np.count_nonzero(_INSIDE):
        return None
    contrast = np.zeros_like(smooth)
    center = smooth[15:64, 15:64]  # the whole inner disk, with room for both flanks
    for dy, dx in _STEPS:
        a = smooth[15 + dy:64 + dy, 15 + dx:64 + dx]
        b = smooth[15 - dy:64 - dy, 15 - dx:64 - dx]
        np.maximum(contrast[15:64, 15:64], center - np.maximum(a, b), out=contrast[15:64, 15:64])
    ridge = bright & (contrast > max(0.047, 0.44 * rim))
    if np.count_nonzero(ridge) < 32:
        return None
    # Closing only tests continuity. Measure contrast on original pixels.
    closed = cv2.morphologyEx(ridge.astype("uint8"), cv2.MORPH_CLOSE, _CLOSE)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(closed)
    noise = max(0.01, float(np.median(np.abs(image - cv2.GaussianBlur(image, (0, 0), 1))[_DIST < 0.74])))
    for i in range(1, n):
        _, _, w, h, area = stats[i]
        if area < 35 or np.hypot(w, h) < _RADIUS:
            continue
        mask = (labels == i) & ridge
        if not (mask & (_DIST < 0.38)).any():
            continue
        xy = np.column_stack((_X[mask], _Y[mask]))
        offset = xy - xy.mean(axis=0)
        _, axes = np.linalg.eigh(offset.T @ offset)
        q = xy @ axes[:, 1]
        span = float(np.ptp(q))
        if span < 0.75:
            continue
        width = float(np.diff(np.percentile(offset @ axes[:, 0], [10, 90]))[0])
        density = len(q) / (_RADIUS ** 2 * span)
        strength = float(np.median(detail[mask]))
        if width > 0.56 or density >= 0.33 or strength < max(0.09, 0.55 * rim):
            continue
        # Either a chord reaching across the center, or a compact junction
        # at the center with stronger contrast and spread in both axes.
        chord = span >= 1.30 and min(-q.min(), q.max()) >= 0.53 and strength >= 1.15 * noise
        junction = (
            _DIST[mask].min() < 0.10 and density >= 0.22 and width >= 0.35
            and strength >= max(0.11, 2 * noise) and _DIST[mask].max() > 0.70
        )
        if not chord and not junction:
            continue
        peaks = np.zeros(12)
        bins = np.minimum(np.int32((q - q.min()) / span * 12), 11)
        np.maximum.at(peaks, bins, contrast[mask])
        sectors = int(np.count_nonzero(peaks > max(0.08, 0.75 * rim)))
        if sectors >= 10:
            return dict(
                evidence="ridge", corroborated=True, spanR=round(span, 3), ridgeBins=sectors,
                strengthRatio=round(strength / noise, 3), rimRatio=round(strength / rim, 3),
                points=_points(point, mask),
            )
    return None


def _arc_support(raw, point, mask):
    """A transverse gradient needs an independent curve, not just a bright spot."""
    x, y, r = point
    xy = np.column_stack((_X[mask], _Y[mask])).astype(float)
    center = np.linalg.lstsq(np.c_[2 * xy, np.ones(len(xy))], (xy * xy).sum(1), rcond=None)[0][:2]
    radius = float(np.median(np.linalg.norm(xy - center, axis=1)))
    for _ in range(3):
        delta = xy - center
        dist = np.linalg.norm(delta, axis=1)
        design = np.c_[delta / np.maximum(dist[:, None], 1e-6), np.ones(len(dist))]
        weight = 1 / (1 + ((dist - radius) / 0.07) ** 2)
        step = np.linalg.lstsq(design * weight[:, None], (dist - radius) * weight, rcond=None)[0]
        center += step[:2]
        radius += step[2]
    d = float(np.linalg.norm(center))
    if not 0.43 <= radius <= 2.25 or d < 0.365 or radius * r < 8 or abs(d - radius) > 0.60:
        return None
    error = np.abs(np.linalg.norm(xy - center, axis=1) - radius)
    if np.percentile(error, 75) > min(0.043, 0.085 * radius):
        return None
    phi = np.sort(np.arctan2(xy[:, 1] - center[1], xy[:, 0] - center[0]))
    arc = 2 * np.pi - np.max(np.diff(np.r_[phi, phi[0] + 2 * np.pi]))
    if arc >= np.radians(145) and d + radius <= 1.55:
        return "innerArc"
    if d + radius < 1.25:
        return None
    # Only rays lying entirely OUTSIDE the target can validate a second arc.
    origin = (x, y) + r * center
    rho = r * radius
    half = max(0.067, 1.25 / rho)
    radii = rho * (1 + np.r_[_OFFSETS - half, _OFFSETS + half])
    coords = origin + _NORMALS[:, None] * radii[None, :, None]
    ok = (
        (np.min(np.linalg.norm(coords - (x, y), axis=2), axis=1) > 1.08 * r)
        & (np.min(coords, axis=(1, 2)) >= 1)
        & np.all(np.max(coords, axis=1) < (np.array(raw.shape[::-1]) - 2), axis=1)
    )
    if ok.sum() < 13:
        return None
    patch = cv2.remap(raw, np.float32(coords), None, cv2.INTER_LINEAR).astype("float32")
    values = np.sqrt(np.maximum(patch, 0))
    values = cv2.GaussianBlur(np.vstack([values[-4:], values, values[:4]]), (1, 5), 1)[4:-4][ok]
    drops = values[:, :11] - values[:, 11:]
    noise = np.median(np.abs(np.diff(values[:, 11:], axis=1)))
    scale = max(np.ptp(np.percentile(values, [2, 98])), 0.5)
    shifts = np.abs(_OFFSETS[np.argmax(drops, axis=1)])
    supported = (drops.max(axis=1) >= max(0.12 * scale, 2.8 * noise)) & (shifts <= 0.13)
    if supported.sum() >= 11 and supported.mean() >= 0.66 and np.median(shifts) <= 0.08:
        return "outerArc"
    return None


def _single(raw, point):
    """Return a spatially extended transverse edge, or None. Units are native pixels."""
    x, y, r = point
    if r < 12:
        return None
    u = cv2.remap(
        raw, np.float32(x + _X * r), np.float32(y + _Y * r),
        cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE,
    ).astype("float32")
    lo, hi = np.percentile(u[::2, ::2], [1, 99])
    if hi - lo < 5 or not np.isfinite(u).all():
        return None
    image = np.sqrt(np.clip(np.float32((u - lo) / (hi - lo)) + 0.025, 0.025, 1.3))
    # Never increase the effective spatial resolution of a small image.
    smooth = cv2.GaussianBlur(image, (0, 0), max(1.40, 31 / r))
    if r >= 18:
        ridge = _ridge(point, image, smooth)
        if ridge:
            return ridge
    warning = None
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=0.125)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=0.125)
    mag = cv2.magnitude(gx, gy)
    background = float(np.median(mag[_BACKGROUND]))
    threshold = max(0.016, 1.95 * background) * 8 * 215
    edges = cv2.Canny(np.uint8(215 * smooth), 0.53 * threshold, threshold, L2gradient=True)
    inner = np.uint8((edges != 0) & _INSIDE)
    if cv2.countNonZero(inner) < 0.85 * _RADIUS:
        return None

    count, labels, stats, _ = cv2.connectedComponentsWithStats(inner, connectivity=8)
    for i in range(1, count):
        _, _, width, height, area = stats[i]
        span = np.hypot(width - 1, height - 1) / _RADIUS
        if area < 0.85 * _RADIUS or span < 0.85:
            continue
        mask = labels == i
        strength, radius = mag[mask], _DIST[mask]
        ratio = float(np.median(strength)) / max(0.008, background)
        if ratio < 2.25 or np.count_nonzero(radius <= 0.55) < 0.12 * area:
            continue
        # An in-focus vesicle can have two concentric flanks. Keep those.
        # A transverse edge has normals inconsistent with this center.
        radial = np.abs((_X[mask] * gx[mask] + _Y[mask] * gy[mask]) / np.maximum(radius * strength, 1e-7))
        strong = strength > max(0.013, 1.6 * background)
        if (
            np.median(radial) > 0.90
            or np.count_nonzero(strong & (radius < 0.73)) < 0.60 * _RADIUS
            or np.count_nonzero(strong & (radial < 0.74)) < 0.32 * _RADIUS
        ):
            continue
        # Isolated gradients in a noisy core can form short connected chains.
        # Require a coherent orientation, or two opposite flanks on one axis.
        nx, ny = gx[mask] / np.maximum(strength, 1e-7), gy[mask] / np.maximum(strength, 1e-7)
        coherence = np.hypot(nx.mean(), ny.mean())
        axial = np.hypot(np.mean(nx**2 - ny**2), np.mean(2 * nx * ny))
        if (coherence < 0.60 and axial < 0.55) or area > 2.35 * span * _RADIUS:
            continue
        rim = float(np.percentile(mag[(_DIST > 0.84) & (_DIST < 1.14)], 85))
        relative = float(np.median(strength)) / max(rim, 1e-7)
        if relative < 0.40 and ratio < 3.50:
            continue
        # Sample actual pixel locations. Connecting them in scan order would
        # create false edges between disjoint parts of a curved component.
        kind = _arc_support(raw, point, mask) if r >= 18 else None
        record = dict(
            evidence=kind or "gradient", corroborated=bool(kind),
            spanR=round(float(span), 3), strengthRatio=round(ratio, 3), rimRatio=round(relative, 3),
            points=_points(point, mask),
        )
        if kind:
            return record
        if warning is None or record["spanR"] > warning["spanR"]:
            warning = record
    return warning


def witness(raw, point):
    """Reject grid-dependent peripheral warnings as hard exclusion evidence.

    For a radius below 30 native pixels, the angular detector upsamples the
    image. An isolated spot can appear as a long arc at one sampling phase.
    Re-evaluate only peripheral positive calls on eight subpixel grids.
    Neither the measured outline nor the stored center changes.
    """
    result = _single(raw, point)
    if not result or not result["corroborated"] or point[2] >= _RADIUS:
        return result
    x, y, r = point
    points = np.asarray(result["points"]).reshape(-1, 2)
    if np.percentile(np.linalg.norm(points - (x, y), axis=1), 5) < 0.38 * r:
        return result
    support = repeated = 0
    for dx in (-0.5, 0, 0.5):
        for dy in (-0.5, 0, 0.5):
            if not dx and not dy:
                continue
            other = _single(raw, np.array([x + dx, y + dy, r]))
            if not other:
                continue
            curve = np.asarray(other["points"]).reshape(-1, 2)
            delta = points[:, None] - curve[None]
            distance = np.einsum("ijk,ijk->ij", delta, delta).min(axis=1)
            if np.mean(distance < (0.12 * r) ** 2) >= 0.60:
                support += 1
                repeated += int(other["corroborated"])
    result.update(shiftSupport=support, shiftConfirmed=repeated)
    if support < 4 or not repeated:
        result["corroborated"] = False
    return result
