"""Add fine- and coarse-scale proposals using the native locating plane."""

from dataclasses import replace
from itertools import chain

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

from guvstudio.segmentation.auto_strategy import _shape_flags
from guvstudio.segmentation.boundary import _refine
from guvstudio.segmentation.edge_circle import DIRECTIONS, edge_proposals, measure_edge


def _hough_proposals(image, minimum, maximum, sensitivity, cache=None):
    """The large band is identical at both diameter floors within this plane."""
    for band in ((0.45, 16.0, maximum), (1.0, minimum, min(20.0, maximum))):
        if cache is None:
            yield from _hough_band(image, band, sensitivity)
        else:
            if band not in cache:
                cache[band] = list(_hough_band(image, band, sensitivity))
            yield from cache[band]


def _hough_band(image, band, sensitivity):
    """Two overlapping radius bands. Compress highlights to retain dim vesicles."""
    scale, low, high = band
    if high <= low:
        return
    work = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    if min(work.shape) < 10:
        return
    work = cv2.GaussianBlur(work, (0, 0), 1.45)
    black, white = np.percentile(work[::4, ::4], [3, 99.7])
    if white <= black:
        return
    compressed = np.sqrt(0.09 + np.clip((work - black) / (white - black), 0, 1))
    byte = np.uint8(255 * (compressed - 0.3) / (np.sqrt(1.09) - 0.3))
    circles = cv2.HoughCircles(
        byte,
        cv2.HOUGH_GRADIENT,
        1,
        max(6, 1.6 * low * scale),
        param1=55,
        param2=19 / sensitivity,
        minRadius=max(3, int(low * scale)),
        maxRadius=max(4, round(high * scale)),
    )
    if circles is not None:
        for begin in range(0, len(circles[0]), 96):
            group = circles[0][begin : begin + 96]
            rays = DIRECTIONS[::4]
            steps = np.array([0.72, 0.88, 1.0, 1.13, 1.32, 1.49], dtype="float32")
            sample = group[:, None, None, :2] + group[:, None, None, 2:] * steps[None, :, None, None] * rays
            maps = sample.reshape(-1, len(rays), 2).astype("float32")
            values = cv2.remap(work, maps[:, :, 0], maps[:, :, 1], cv2.INTER_LINEAR).reshape(
                len(group), len(steps), -1
            )
            exterior = values[:, 4:].mean(axis=1)
            noise = np.maximum(0.85, np.median(abs(values[:, 5] - values[:, 4]), axis=1))
            delta = values[:, :4] - exterior[:, None]
            score = np.maximum(delta.max(axis=1), -delta.min(axis=1))
            support = (score > 2.4 * noise[:, None]).mean(axis=1)
            for x, y, r in group[(support > 0.68) & (np.median(score, axis=1) > 3.7 * noise)]:
                yield (x + 0.5) / scale - 0.5, (y + 0.5) / scale - 0.5, r / scale


def _profile_contour(raw, center, r):
    """Fit an outer edge with same-polarity contrast on independent angular sectors."""
    if r < 4.5 or min(*center, *(np.array(raw.shape[::-1]) - 1 - center)) < 1.10 * r:
        return None
    extent = int(np.ceil(1.55 * r)) + 5
    left, top = np.maximum(0, center.astype(int) - extent)
    patch = raw[top : int(center[1]) + extent + 1, left : int(center[0]) + extent + 1].astype("float32")
    sigma = float(np.clip(0.065 * r, 0.9, 2.8))
    sm = cv2.GaussianBlur(patch, (0, 0), sigma)
    rays = DIRECTIONS[::2]
    radii = np.arange(0.51 * r, 1.50 * r, 0.5)
    locations = (center - [left, top] + radii[:, None, None] * rays).astype("float32")
    curves = cv2.remap(sm, locations[:, :, 0], locations[:, :, 1], cv2.INTER_LINEAR)
    gap = max(2, round(np.clip(0.12 * r, 1.6, 5.0) / 0.5))
    mids = radii[gap:-gap]
    contrast = curves[: -2 * gap] - curves[2 * gap :]
    # Estimate uncertainty from the exterior at the same image scale. In
    # shot-noise-limited images the center may be much noisier than the exterior.
    exterior = curves[-2 * gap :]
    floor = max(0.75, 1.2 * float(np.median(abs(exterior - np.median(exterior, axis=0)))))
    eligible = (mids > 0.72 * r) & (mids < 1.29 * r)
    if not np.any(eligible):
        return None
    med = np.median(contrast, axis=1)
    idx = np.argmax(np.where(eligible, abs(med) / (1 + ((mids / r - 1) * 2) ** 2), -1))
    sign = np.sign(med[idx])
    edge = sign * contrast
    # Refuse smooth puncta, for which the contrast builds gradually through
    # the entire inner half; and weak, textured rings with disconnected arcs.
    inner = np.median(curves[:gap], axis=0)
    outer = np.median(exterior, axis=0)
    interior = curves[radii <= mids[idx]]
    plateau = np.percentile(interior, 85 if sign > 0 else 15, axis=0)
    if np.mean(sign * (plateau - outer) > max(2.5 * floor, 0.32 * abs(med[idx]))) < 0.73:
        return None
    band = abs(mids - mids[idx]) <= max(1.5, 0.11 * r)
    indices = np.flatnonzero(band)
    j = indices[
        np.argmax(edge[indices] / (1 + ((mids[indices, None] - mids[idx]) / max(2.0, 0.09 * r)) ** 2), axis=0)
    ]
    amp = edge[j, np.arange(len(rays))]
    local = mids[j]
    support = amp > max(2.5 * floor, 0.24 * abs(med[idx]))
    if support.mean() < 0.79 or abs(med[idx]) < 4 * floor:
        return None
    # At small radii require a resolved flat lumen or a membrane elevated
    # over its lumen. A broad unimodal punctum has neither at this edge.
    shoulder = curves[j, np.arange(len(rays))]
    if r < 15 and np.median(sign * (inner - shoulder)) > 0.82 * abs(med[idx]):
        return None
    valid = np.flatnonzero(support)
    if np.diff(np.r_[valid, valid[0] + len(rays)]).max() > len(rays) / 6:
        return None
    fitted = np.interp(np.arange(len(rays)), valid, local[valid], period=len(rays))
    fitted = gaussian_filter1d(median_filter(fitted, size=5, mode="wrap"), 1.0, mode="wrap")
    poly = (center + fitted[:, None] * rays).astype("float32")
    return center, poly, float(support.mean()), sign


def _fine_proposals(image, minimum, maximum, sensitivity):
    """Propose small rings from local contrast without amplifying per-pixel noise."""
    smooth = cv2.GaussianBlur(image, (0, 0), 1.05)
    background = cv2.GaussianBlur(smooth, (0, 0), max(6.0, min(22.0, maximum * 0.8)))
    residual = np.abs(image - smooth)
    noise = cv2.blur(residual, (31, 31))
    noise = np.maximum(noise, max(0.35, np.median(residual[::6, ::6]) * 0.50))
    contrast = (smooth - background) / noise
    for level in (2.0, 4.0):
        mask = np.uint8(contrast > level / sensitivity)
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for curve in contours:
            if len(curve) < 8:
                continue
            _, _, w, h = cv2.boundingRect(curve)
            if min(w, h) < 1.45 * minimum or max(w, h) > 2.7 * maximum or min(w, h) < 0.70 * max(w, h):
                continue
            area = cv2.contourArea(curve)
            if area < 0.59 * w * h:
                continue
            (x, y), (a, b), _ = cv2.fitEllipse(curve)
            radius = 0.25 * (a + b)
            if minimum <= radius <= maximum and min(a, b) > 0.74 * max(a, b):
                yield x, y, radius


def _overlaps(center, radius, geometry):
    for pos, other in geometry:
        similar = min(radius, other) > 0.62 * max(radius, other)
        big, small = max(radius, other), min(radius, other)
        # A ring around two known vesicles and a bright cap on a much larger
        # membrane both yield high circular votes without defining a new lumen.
        limit = max(0.58 * (radius + other) if similar else 0.0, big - 0.60 * small)
        if small < 0.30 * big:
            limit = max(limit, big + 0.15 * small)
        if (
            abs(center[0] - pos[0]) < limit
            and (center[0] - pos[0]) ** 2 + (center[1] - pos[1]) ** 2 < limit**2
        ):
            return True
    return False


def _consistent_normals(raw, center, radius, divided):
    """Check that the strongest local edges point toward a common center."""
    extent = int(np.ceil(1.6 * radius)) + 5
    left, top = np.maximum(0, np.floor(center).astype(int) - extent)
    patch = raw[
        top : int(np.ceil(center[1])) + extent + 1, left : int(np.ceil(center[0])) + extent + 1
    ].astype("float32")
    smooth = cv2.GaussianBlur(patch, (0, 0), float(np.clip(0.08 * radius, 1.0, 4.0)))
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3, scale=0.125)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3, scale=0.125)
    rays = DIRECTIONS[::2]
    offsets = np.arange(0.85, 1.16, 0.035)
    points = (center - [left, top] + radius * offsets[:, None, None] * rays).astype("float32")
    dx, dy = [cv2.remap(g, points[:, :, 0], points[:, :, 1], cv2.INTER_LINEAR) for g in (gx, gy)]
    magnitude = np.hypot(dx, dy)
    radial = dx * rays[:, 0] + dy * rays[:, 1]
    # Selecting by total gradient magnitude avoids crediting noise on an arc
    # whose true strongest gradient points to the center of an adjacent vesicle.
    j = np.argmax(magnitude / (1 + 5 * (offsets[:, None] - 1) ** 2), axis=0)
    angles = np.arange(len(rays))
    alignment = radial[j, angles] / np.maximum(0.1, magnitude[j, angles])
    alignment *= np.sign(np.median(alignment))
    coverage = 0.875 if divided else 2 / 3
    if np.mean(alignment >= np.sqrt(0.5)) < coverage:
        return False
    supported = np.flatnonzero(alignment > 0.68)
    return np.diff(np.r_[supported, supported[0] + len(rays)]).max() <= len(rays) / 4


def _filled_core(raw, center, radius):
    """A resolved, fairly flat lumen can support a small disk without a bright rim."""
    extent = int(np.ceil(1.5 * radius)) + 2
    left, top = np.maximum(0, np.floor(center).astype(int) - extent)
    patch = raw[top : int(center[1]) + extent + 1, left : int(center[0]) + extent + 1].astype("float32")
    radii = np.array([0.18, 0.42, 0.66, 1.24, 1.42]) * radius
    xy = (center - [left, top] + radii[:, None, None] * DIRECTIONS).astype("float32")
    profiles = cv2.remap(cv2.GaussianBlur(patch, (0, 0), 0.75), xy[:, :, 0], xy[:, :, 1], cv2.INTER_LINEAR)
    inside = np.median(profiles[:3], axis=0)
    contrast = inside - np.mean(profiles[3:], axis=0)
    strength = abs(float(np.median(contrast)))
    signed = contrast * np.sign(np.median(contrast))
    return (
        strength > 1
        and np.mean(signed > 0.42 * strength) >= 0.85
        and np.median(np.ptp(profiles[:3], axis=0)) < 0.30 * strength
    )


def _min_search_radius(diameter, unit):
    return max(3.0, 0.4 * diameter / unit)


class _Nearby:
    """Bin bounding boxes, then use the original exact overlap test on local neighbors."""

    def __init__(self, base, cell):
        self.bins = {}
        self.cell = cell
        for pair in base:
            self.append(pair)

    def cells(self, center, radius):
        x, y = center
        size = self.cell
        for ix in range(int((x - radius) // size), int((x + radius) // size) + 1):
            for iy in range(int((y - radius) // size), int((y + radius) // size) + 1):
                yield ix, iy

    def append(self, pair):
        for key in self.cells(*pair):
            self.bins.setdefault(key, []).append(pair)

    def overlaps(self, center, radius):
        # Each exclusion distance is <= the sum of the two radii.
        return any(
            _overlaps(center, radius, self.bins[k]) for k in self.cells(center, radius) if k in self.bins
        )


def _fit_proposal(raw, center, radius, kind, scale, unit, options):
    """Image-only evidence. Size acceptance and ordered suppression stay in the caller."""
    x, y = (center + 0.5) / scale - 0.5
    obj = dict(x=float(x), y=float(y), r=float(radius / scale), edge=False, proposal_scale=kind)
    ring = False
    if kind == "fine":
        rim = _refine(raw, obj, scale, unit, True, "rim")
        if rim["edge_status"] == "原图膜峰" and rim["edge_support"] >= 0.83:
            obj.update({k: rim[k] for k in ("x", "y", "r", "d", "area", "poly")})
            point = (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5
            radius = obj["r"] * scale
            obj["quality"] = 100 * rim["edge_support"]
            ring = True
    if not ring:
        profile_fit = _profile_contour(raw, center, radius) if kind == "fine" else None
        hit = (
            profile_fit
            if profile_fit is not None
            else measure_edge(raw, *center, radius, options.sensitivity)
        )
        if hit is None:
            return None
        point, poly, support, _ = hit
        if profile_fit is None and support < 0.85:
            return None
        area = cv2.contourArea(poly)
        radius = np.sqrt(area / np.pi)
        x, y = (point + 0.5) / scale - 0.5
        obj.update(
            x=float(x),
            y=float(y),
            r=float(radius / scale),
            poly=((poly + 0.5) / scale - 0.5).astype("float32"),
            area=area * unit**2,
            d=2 * radius * unit,
            quality=100 * support,
        )
        if kind == "fine" and profile_fit is None and not _filled_core(raw, point, radius):
            return None
    uneven, divided = _shape_flags(raw, point, radius)
    if (uneven or divided) and not ring and (kind != "fine" or profile_fit is None):
        return None
    if (
        kind == "fine"
        and not ring
        and profile_fit is not None
        and not _consistent_normals(raw, point, radius, divided)
    ):
        return None
    return obj, point, radius


def extend_candidates(raw, base, side, unit, options, cancel=lambda: None, *, cache=None):
    """Preserve base geometry and order. Return additional detections in working coordinates."""
    h, w = raw.shape
    native = max(w, h)
    scale = native / side
    min_radius = _min_search_radius(options.diameter, unit)
    objects = list(base)
    geometry = [(np.array([o["x"], o["y"]]) * scale + 0.5 * (scale - 1), o["r"] * scale) for o in base]
    geometry = _Nearby(geometry, max(16.0, native / 32))
    counts = {"base": len(base), "coarse": 0, "fine": 0}
    # Two coarse views reach above the standard detector's upper size limit.
    # The fine level runs on native pixels up to a bounded working dimension.
    for extent, kind in ((side * 0.5, "coarse"), (side * 0.25, "coarse"), (min(2600, native), "fine")):
        cancel()
        width, height = (max(1, round(n * extent / native)) for n in (w, h))
        if min(width, height) < 16:
            continue
        resized = cv2.resize(
            raw.astype("float32", copy=False),
            (width, height),
            interpolation=cv2.INTER_AREA if width <= w else cv2.INTER_LINEAR,
        )
        factor = np.array([w / width, h / height])
        if kind == "fine":
            lo = min_radius / factor.mean()
            hi = max(8.0, 0.067 * native) / factor.mean()
            proposals = chain(
                _fine_proposals(resized, lo, hi, options.sensitivity),
                _hough_proposals(resized, lo, hi, options.sensitivity, cache),
            )
        else:
            proposals = edge_proposals(resized, options.sensitivity)
        for i, (x, y, r) in enumerate(proposals):
            if i % 128 == 0:
                cancel()
            center = (np.array([x, y]) + 0.5) * factor - 0.5
            radius = r * float(factor.mean())
            if radius < max(3.5, min_radius):
                continue
            if kind == "coarse" and radius < 0.055 * native:
                continue
            if geometry.overlaps(center, radius):
                continue
            key = (kind, center[0], center[1], radius)
            if cache is not None and key in cache:
                fit = cache[key]
            else:
                fit = _fit_proposal(raw, center, radius, kind, scale, unit, options)
                if cache is not None and len(cache) < 40000:
                    cache[key] = fit
            if fit is None:
                continue
            obj, point, radius = fit
            if obj["d"] < options.diameter or geometry.overlaps(point, radius):
                continue
            geometry.append((point, radius))
            objects.append(obj)
            counts[kind] += 1
    return objects, counts


def extend_diameter_pools(raw, bases, side, unit, options, cancel):
    low = min(bases)
    # Never share geometry or fits across frames, fields, or sensitivities.
    cache = {} if len(bases) > 1 else None
    broad, _ = extend_candidates(
        raw, bases[low], side, unit, replace(options, diameter=low), cancel, cache=cache
    )
    result = {low: broad}
    for floor, base in bases.items():
        if floor == low:
            continue
        # These two floors produce identical coarse and fine proposals when
        # their lower search radii coincide. Suppression is unchanged if every
        # accepted small-floor object would also pass the larger floor.
        same_radii = _min_search_radius(floor, unit) == _min_search_radius(low, unit)
        if base is bases[low] and same_radii and all(o["d"] >= floor for o in broad):
            result[floor] = broad
        else:
            cancel()
            result[floor], _ = extend_candidates(
                raw, base, side, unit, replace(options, diameter=floor), cancel, cache=cache
            )
    return result
