"""Estimate an optical rim band from one native channel without changing the contour.

Only geometry is rasterized. Even angular sectors choose the peak and widths.
Odd sectors check paired peak excesses at that fixed location. The sign-test
tail areas are a technical consistency check, not inferential p-values for a
biological effect: neighbouring sectors can be correlated by the optics.
"""

from math import comb

import cv2
import numpy as np

from guvstudio.measurement.region_signal import normalize

METHOD = "signed-distance-split24-v1"
_SECTORS = 24
_MIN = 9
_WIDTH = 0.5


def _pixels(raw, contours, key):
    """Use the same centre convention and raster as region_signal._crop."""
    i = contours.index[key]
    plan = contours.plan
    height, width = raw.shape
    if (height, width) != (plan["height"], plan["width"]):
        raise ValueError("原图与轮廓分辨率不符")
    ratio = plan["size"] / contours.side

    def polygon(index):
        shape = contours.objects[index][1]["poly"]
        if shape is None:
            raise ValueError("没有可用的实测轮廓")
        xy = (np.asarray(shape, np.float32).reshape(-1, 2) + 0.5) * ratio - 0.5
        if len(xy) < 3 or not np.isfinite(xy).all():
            raise ValueError("实测轮廓无效")
        return xy

    xy = polygon(i)
    left, top = xy.min(axis=0)
    right, bottom = xy.max(axis=0)
    margin = min(left, top, width - 1 - right, height - 1 - bottom)
    if margin < 6.5:
        raise ValueError("轮廓过近或超出原图边缘，缺少外侧基线")
    m = cv2.moments(xy)
    radius = 2 * m["m00"] / max(cv2.arcLength(xy, True), 1)
    if radius < 9.5 or min(right - left, bottom - top) < 16:
        raise ValueError("轮廓太小，无法同时分辨膜峰与内部平台")
    depth = min(16, int(0.7 * radius), int(margin - 0.5))
    x, y = max(0, int(left) - depth - 1), max(0, int(top) - depth - 1)
    w, h = min(width, int(right) + depth + 2) - x, min(height, int(bottom) + depth + 2) - y
    if w * h > 12_000_000:
        raise ValueError("单个轮廓过大，请裁剪或手动指定膜区")
    k = 3 if w * h <= 1_000_000 else 1
    vertices = np.rint((xy - (x, y)) * k).astype(np.int32)
    grid = np.ones((h * k, w * k), np.uint8)
    cv2.polylines(grid, [vertices], True, 0)
    distance = cv2.distanceTransform(grid, cv2.DIST_L2, 5)[::k, ::k].copy() / k
    grid.fill(0)
    cv2.fillPoly(grid, [vertices], 1)
    distance[grid[::k, ::k] == 0] *= -1
    keep = np.abs(distance) <= depth + 0.25

    # Never borrow a neighbouring interior or a halo as the outer baseline.
    # Use a halo at least as wide as the half-width we can reliably resolve.
    l, t, r, b = contours.bounds.T
    halo = max(4, int(np.ceil(0.6 * depth)))
    near = np.flatnonzero((l <= x + w + halo) & (r >= x - halo) & (t <= y + h + halo) & (b >= y - halo))
    if len(near) > 1:
        mask = np.ones((h + 2 * halo, w + 2 * halo), np.uint8)
        for j in near:
            if j != i:
                pts = np.rint(polygon(j) - (x - halo, y - halo)).astype(np.int32)
                cv2.fillPoly(mask, [pts], 0)
        clean = cv2.distanceTransform(mask, cv2.DIST_L2, 5)[halo : halo + h, halo : halo + w] > halo
        if np.count_nonzero(keep & clean) < 0.75 * np.count_nonzero(keep):
            raise ValueError("邻球遮挡过多，无法获得独立的双侧基线")
        keep &= clean
    yy, xx = np.nonzero(keep)
    dx, dy = xx + x - m["m10"] / m["m00"], yy + y - m["m01"] / m["m00"]
    angle = np.arctan2(dy, dx)
    sectors = np.floor(angle * (_SECTORS / (2 * np.pi))).astype(int) % _SECTORS
    return distance[yy, xx], raw[y + yy, x + xx], sectors, depth


def _median(values):
    return float(np.median(values))


def _bins(values, ids, count):
    order = np.argsort(ids, kind="stable")
    indexes = np.bincount(ids, minlength=count).cumsum()
    return np.array(
        [_median(group) if len(group) >= 3 else np.nan for group in np.split(values[order], indexes[:-1])]
    )


def _tail(wins, n):
    # Treat ties as non-wins, conservatively.
    return sum(comb(n, i) for i in range(wins, n + 1)) / 2**n


def _crossing(x, y, peak, base, step, fraction):
    threshold = base + (y[peak] - base) * fraction
    for j in range(peak + step, len(y) - 1 if step > 0 else 0, step):
        if y[j] <= threshold < y[j - step] and y[j + step] <= threshold:
            w = (y[j - step] - threshold) / (y[j - step] - y[j])
            return float(x[j - step] + step * _WIDTH * w)
    raise ValueError("膜峰没有回落到稳定的两侧平台")


def _fit(result, raw, contours, key):
    if raw is None or np.ndim(raw) != 2 or np.asarray(raw).dtype.kind not in "uif":
        raise ValueError("需要单个通道的原生强度图")
    raw = np.asarray(raw)
    d, values, sector, depth = _pixels(raw, contours, key)
    if not len(d) or not np.isfinite(values).all():
        raise ValueError("轮廓附近缺少有效原图像素")
    x = np.arange(-depth, depth + 0.25, _WIDTH)
    ids = np.rint((d + depth) / _WIDTH).astype(int)
    v = values.astype(float)
    if np.max(np.abs(v)) > np.finfo(float).max / 32:
        raise ValueError("强度超出可计算的数值范围")
    profile = _bins(v, ids, len(x))
    result["profile"] = [dict(x=float(a), y=float(b) if np.isfinite(b) else None) for a, b in zip(x, profile)]
    train = sector % 2 == 0
    inner = d >= 0.70 * depth
    outer = d <= -0.70 * depth
    if min(np.sum(train & m) for m in (inner, outer)) < 20:
        raise ValueError("双侧平台的有效像素不足")
    inside, outside = (_median(v[train & m]) for m in (inner, outer))
    result.update(inside=inside, outside=outside)
    sigma = max(
        1.4826 * _median(np.abs(v[train & m] - base)) for m, base in ((inner, inside), (outer, outside))
    )
    # Quantisation guard only. Do not impose an absolute fluorescence threshold.
    floor = max(sigma, np.finfo(float).eps * max(abs(inside), abs(outside), float(np.max(abs(v[train])))))
    y = _bins(v[train], ids[train], len(x))
    seen = np.isfinite(y)
    if np.mean(seen) < 0.5 or np.max(np.diff(x[seen])) > 1.5:
        raise ValueError("距离剖面缺少连续的采样点")
    # Fill isolated empty *profile bins* for crossing interpolation only.
    # Neither the measured pixels nor the independent validation are interpolated.
    y = np.interp(x, x[seen], y[seen])
    seek = seen & (abs(x) <= min(3, 0.35 * depth))
    peak = int(np.argmax(np.where(seek, y, -np.inf)))
    height = float(y[peak] - max(inside, outside))
    result.update(noise=float(floor), contrast=height)
    if not seek.any() or height <= 3.5 * floor:
        raise ValueError("未见高于内外两侧基线的显著膜峰，可能是平线、填充信号或低信噪比")
    fixed = float(x[peak])
    result["peakPx"] = fixed
    band = np.abs(d - fixed) <= 0.75
    if raw.dtype.kind in "ui" and np.mean(values[band] >= np.iinfo(raw.dtype).max) >= 0.01:
        raise ValueError("候选膜峰像素达到编码上限，无法可靠估宽")
    # A second ridge that rises after a distinct valley makes the interior
    # ambiguous even when the first ridge alone gives valid half heights.
    for flank, base in ((y[peak:], inside), (y[peak::-1], outside)):
        amplitude = flank[0] - base
        rebound = flank - np.minimum.accumulate(flank)
        if np.any((flank - base > 0.60 * amplitude) & (rebound > max(3 * floor, 0.25 * amplitude))):
            raise ValueError("距离剖面出现多个强峰，无法确认唯一膜区")
    # Paired contrast is measured at this fixed peak, never at each sector's maximum.
    pairs = []
    for s in range(1, _SECTORS, 2):
        masks = [(sector == s) & m for m in (band, inner, outer)]
        if min(map(np.count_nonzero, masks)) < 3:
            continue
        top, a, b = (_median(v[m]) for m in masks)
        pairs.append([top - a, top - b])
    n = len(pairs)
    result["total"] = n
    if n < _MIN:
        raise ValueError("可用留出扇区不足，轮廓过小或被遮挡")
    paired = np.asarray(pairs)
    p_inside, p_outside = (_tail(int(k), n) for k in np.sum(paired > 0, axis=0))
    support = int(np.sum(np.min(paired, axis=1) > max(2 * floor, 0.15 * height)))
    result.update(support=support, p=max(p_inside, p_outside), pInside=p_inside, pOutside=p_outside)
    if support < 0.8 * n or result["p"] > 0.01:
        raise ValueError("不同方向的双侧膜峰不一致，请检查亮点、遮挡或通道")
    inward = _crossing(x, y, peak, inside, 1, 0.5)
    outward = -_crossing(x, y, peak, outside, -1, 0.5)
    end = _crossing(x, y, peak, inside, 1, 0.10)
    result.update(halfInnerPx=inward, halfOuterPx=outward)
    # An outer-gradient contour can land just beyond the half-height band.
    # A fixed-contour aperture cannot represent a negative width. Accept a
    # small discrepancy only when substantial rim signal reaches the contour.
    clamped = min(inward, outward) < 0.25
    if clamped:
        base = outside if outward < inward else inside
        contour_bin = len(x) // 2
        fraction = float((y[contour_bin] - base) / (y[peak] - base))
        result["contourFraction"] = fraction
        if (
            min(inward, outward) < -1
            or not seen[contour_bin]
            or fraction < 0.30
            or max(y[peak - 1], y[peak + 1]) > y[peak]
        ):
            raise ValueError("膜峰与实测轮廓偏离过大，建议核对定位通道和轮廓")
    if max(inward, outward) > 0.60 * depth or end > 0.80 * depth:
        raise ValueError("轮廓内外的可用距离不足以确认膜峰平台")

    def nearest(a):
        return float(np.floor(2 * a + 0.5) / 2)

    inner, outer = max(0, nearest(inward)), max(0, nearest(outward))
    widths = list(normalize([inner, outer, max(0, nearest(end) - inner)]))
    reason = "双侧峰值与留出扇区方向一致"
    if clamped:
        side = "外" if outward < inward else "内"
        reason = f"半高交点接近轮廓，{side}宽截断为 0 px，属于近似建议，请核对叠图"
    result.update(ok=True, widths=widths, reason=reason, clamped=clamped)


def infer(raw, contours, key):
    """Return a serializable local width suggestion, never an automatic measurement."""
    result = dict(
        ok=False,
        reason="",
        widths=None,
        profile=[],
        peakPx=None,
        halfInnerPx=None,
        halfOuterPx=None,
        clamped=False,
        inside=None,
        outside=None,
        support=0,
        total=0,
        p=None,
        method=METHOD,
    )
    try:
        _fit(result, raw, contours, key)
    except ValueError as exc:
        result["reason"] = str(exc)
    except (cv2.error, KeyError, IndexError, TypeError, OverflowError):
        result["reason"] = "当前编号缺少可用的原图或实测轮廓"
    return result
