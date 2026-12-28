"""Snap a hand-drawn seed to local evidence in one native, unscaled image.

The returned support is the fraction of sampled boundary normals consistent
with the chosen edge. It is neither an identity score nor a probability.
"""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

from guvstudio.segmentation.outline_profile import _normals, _sample_outline

_WEAK = "原图边缘证据不足，请缩小选区、沿轮廓重画或手动确认。"


def validate_outline(points, shape):
    """Validate an open or explicitly closed simple polygon in native pixels."""
    try:
        p = np.asarray(points, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("轮廓需要原图上的二维坐标。") from exc
    if p.ndim != 2 or p.shape[1] != 2 or not 3 <= len(p) <= 1024 or not np.isfinite(p).all():
        raise ValueError("请提供 3 到 1024 个有效的轮廓点。")
    h, w = shape
    if np.any(p < 0) or np.any(p > [w - 1, h - 1]):
        raise ValueError("轮廓超出原图，请调整位置。")
    p = p[np.any(p != np.roll(p, -1, axis=0), axis=1)]
    if len(p) < 3:
        raise ValueError("请画出有面积的闭合轮廓。")

    # Test non-neighbouring segment pairs, including collinear overlaps.
    q = np.roll(p, -1, axis=0)
    lo, hi = np.minimum(p, q), np.maximum(p, q)
    overlap = (hi[:, None, 0] >= lo[:, 0]) & (hi[:, None, 1] >= lo[:, 1])
    overlap[0, -1] = False
    i, j = np.nonzero(np.triu(overlap & overlap.T, 2))
    d = q - p

    def side(k, point):
        delta = point - p[k]
        return d[k, 0] * delta[:, 1] - d[k, 1] * delta[:, 0]

    if np.any((side(i, p[j]) * side(i, q[j]) <= 0) & (side(j, p[i]) * side(j, q[i]) <= 0)):
        raise ValueError("轮廓交叉或重叠，请重画。")
    if cv2.contourArea(np.float32(p)) < 4:
        raise ValueError("圈选的面积太小，请放大图像后重画。")
    return p


def _translation(old, new, p, span):
    """Bounded, brightness-invariant match of the previous contour's surroundings."""
    margin = int(np.ceil(span))
    x, y, w, h = cv2.boundingRect(np.float32(p))
    x, y = max(margin, x - 3), max(margin, y - 3)
    w, h = min(w + 6, new.shape[1] - margin - x), min(h + 6, new.shape[0] - margin - y)
    if min(w, h) < 5:
        raise ValueError(_WEAK)
    # Modest smoothing suppresses independent pixel noise between exposures.
    template = cv2.GaussianBlur(np.float32(old[y : y + h, x : x + w]), (0, 0), 0.90)
    search = new[y - margin : y + h + margin, x - margin : x + w + margin]
    search = cv2.GaussianBlur(search, (0, 0), 0.90)
    mask = np.zeros_like(template, dtype=np.uint8)
    cv2.polylines(mask, [np.int32(np.round(p - [x, y]))], True, 1, 7)
    if not np.isfinite(template).all() or not np.any(mask) or not np.ptp(template[mask > 0]):
        raise ValueError("上一帧的轮廓附近没有可匹配的纹理。")
    score = cv2.matchTemplate(
        search - search.mean(), template - template[mask > 0].mean(), cv2.TM_CCOEFF_NORMED, mask=mask
    )
    yy, xx = np.mgrid[-margin : margin + 1, -margin : margin + 1]
    distance = np.hypot(xx, yy)
    score[(distance > span) | ~np.isfinite(score)] = -1
    row, col = np.unravel_index(np.argmax(score - 0.12 * (distance / span) ** 2), score.shape)
    if score[row, col] < 0.22:
        raise ValueError("相邻帧的边缘变化较大，请在本帧手动定位。")
    return np.array([xx[row, col], yy[row, col]])


def _evidence(image, seeds, normals, radius, span):
    """Choose one consistent bright/dark ridge or step around the full perimeter."""
    sigma = float(np.clip(radius * 0.03, 0.75, 1.5))
    smooth = cv2.GaussianBlur(image, (0, 0), sigma)
    residual = image - smooth
    noise = max(
        1.4826 * np.median(np.abs(residual - np.median(residual))),
        np.ptp(smooth) * 1e-5,
        1e-12,
    )
    # Offsets are sampled in half pixels. A two-sided peak identifies the
    # membrane centreline. A step instead uses the strongest gradient.
    reach = int(np.clip(round(radius * 0.24), 4, 9))
    half = int(np.ceil(2 * span))
    offsets = np.arange(-half - reach, half + reach + 1) / 2
    grid = np.float32(seeds[:, None] + normals[:, None] * offsets[None, :, None])
    samples = cv2.remap(smooth, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    samples = gaussian_filter1d(samples, 0.85, axis=0, mode="wrap")
    inner, mid, outer = samples[:, : -2 * reach], samples[:, reach:-reach], samples[:, 2 * reach :]
    slope = samples[:, reach + 2 : 2 - reach] - samples[:, reach - 2 : -reach - 2]
    offsets = offsets[reach:-reach]
    rows = np.arange(len(seeds))
    results = []
    prior = 1 + 0.32 * (offsets / span) ** 2
    baseline = np.median(np.abs(samples[:, 4:] - samples[:, :-4]), axis=1)
    for polarity in (1, -1):
        ridge = np.minimum(polarity * (mid - inner), polarity * (mid - outer))
        for is_ridge, strength in ((True, ridge), (False, polarity * slope)):
            peak = np.argmax(strength / prior, axis=1)
            value = strength[rows, peak]
            left = strength[rows, np.maximum(peak - 1, 0)]
            right = strength[rows, np.minimum(peak + 1, len(offsets) - 1)]
            step = offsets[peak] + np.clip(
                0.25 * (right - left) / np.maximum(2 * value - left - right, noise * 0.05), -0.25, 0.25
            )
            good = (value > 1.8 * noise) & (peak > 0) & (peak < len(offsets) - 1)
            # Reject smooth ramps and scattered high responses from texture.
            if not is_ridge:
                good &= value > 1.35 * baseline
            local = median_filter(step, size=7, mode="wrap")
            good &= np.abs(step - local) <= max(1.25, 0.16 * span)
            score = good.mean() - 0.09 * np.mean(np.abs(step)) / span + 0.12 * is_ridge
            results.append((score, good, step))
    _, good, step = max(results, key=lambda r: r[0])
    if good.mean() < 0.53:
        raise ValueError(_WEAK)
    return good, step


def _fit_circle(boundary, good):
    origin = boundary[good].mean(axis=0)
    delta = boundary - origin
    design = np.column_stack([2 * delta, np.ones(len(delta))])
    a, b, c = np.linalg.lstsq(design[good], (delta[good] ** 2).sum(axis=1), rcond=None)[0]
    radius = np.sqrt(max(0.0, c + a * a + b * b))
    center = origin + [a, b]
    residual = np.abs(np.linalg.norm(boundary - center, axis=1) - radius)
    good &= residual <= max(1.2, 0.06 * radius)
    angles = np.arange(max(96, len(boundary))) * (2 * np.pi / max(96, len(boundary)))
    return center + radius * np.column_stack([np.cos(angles), np.sin(angles)])


def local_spike(seed, fitted):
    """Flag a narrow departure from a valid seed without changing either contour.

    This heuristic only suggests an area for human review. A real local
    deformation can also trigger it, even with strong full-perimeter support.
    """

    def centroid(p):
        m = cv2.moments(np.float32(p))
        return np.array([m["m10"], m["m01"]]) / m["m00"]

    points = _sample_outline(np.asarray(fitted, dtype=float))
    prior = np.float32(seed)
    prior = np.float32(prior + centroid(points) - centroid(prior))
    distance = np.array([cv2.pointPolygonTest(prior, (x, y), True) for x, y in points])
    # Remove broad local changes over roughly 9% of the perimeter. The pixel
    # floor prevents small digitisation errors from dominating small targets.
    width = 2 * int(np.ceil(0.045 * len(distance))) + 1
    peak = float(np.max(np.abs(distance - median_filter(distance, size=width, mode="wrap"))))
    radius = np.sqrt(cv2.contourArea(np.float32(points)) / np.pi)
    return peak if peak > max(3.0, 0.08 * radius) else 0.0


def snap(plane, points, *, circle=False, previous=None):
    """Return a native polygon and measured edge support. Never edit source arrays."""
    raw = np.asarray(plane)
    if raw.ndim != 2 or raw.dtype.kind not in "iuf" or not raw.size:
        raise ValueError("需要原图的一个定位通道。")
    p = validate_outline(points, raw.shape)
    area = cv2.contourArea(np.float32(p))
    radius = np.sqrt(area / np.pi)
    if radius < 3:
        raise ValueError("目标过小，无法可靠贴边，请手动确认轮廓。")
    span = float(np.clip(0.24 * radius, 3, 16))
    pad = int(np.ceil(2 * span + 10))
    x, y, w, h = cv2.boundingRect(np.float32(p))
    left, top = max(0, x - pad), max(0, y - pad)
    crop = np.s_[top : y + h + pad, left : x + w + pad]
    image = np.float32(raw[crop])
    if not np.isfinite(image).all() or not np.ptp(image):
        raise ValueError(_WEAK)
    seeds = _sample_outline(p - [left, top])
    if previous is not None:
        prior = np.asarray(previous)
        if prior.shape != raw.shape or prior.dtype.kind not in "iuf":
            raise ValueError("相邻帧的图像尺寸或通道不一致。")
        seeds += _translation(prior[crop], image, seeds, span)
    # Smoothed tangents prevent adjacent probes crossing at digitised corners.
    # Keep the actual, unsmoothed anchors to avoid shrinking the seed.
    normals = _normals(gaussian_filter1d(seeds, np.clip(span * 0.42, 1, 3), axis=0, mode="wrap"))
    good, step = _evidence(image, seeds, normals, radius, span)
    if circle:
        contour = _fit_circle(seeds + normals * step[:, None], good)
    else:
        values = np.interp(np.arange(len(seeds)), np.flatnonzero(good), step[good], period=len(seeds))
        shift = gaussian_filter1d(values, 1.6, mode="wrap")
        good &= abs(shift - step) < max(1.2, 0.15 * span)
        contour = gaussian_filter1d(seeds + normals * shift[:, None], 0.65, axis=0, mode="wrap")
    valid = np.flatnonzero(good)
    if (
        good.mean() < 0.53
        or np.diff(np.r_[valid, valid[0] + len(good)]).max() > 0.19 * len(good)
        or np.linalg.norm(contour.mean(0) - seeds.mean(0)) > span
    ):
        raise ValueError(_WEAK)
    contour = validate_outline(contour + [left, top], raw.shape)
    if not 0.57 < cv2.contourArea(np.float32(contour)) / area < 1.62:
        raise ValueError("贴边后面积变化过大，请先调整轮廓。")
    return contour.tolist(), float(good.mean())
