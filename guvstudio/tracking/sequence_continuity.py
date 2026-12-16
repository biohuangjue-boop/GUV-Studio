"""Recover fixed cohort identities from their appearance on the locating channel."""

from bisect import bisect_left
from collections import OrderedDict
from functools import lru_cache

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.segmentation.boundary import _refine
from guvstudio.segmentation.edge_circle import measure_edge
from guvstudio.tracking.recovery import frame_drift

SOURCE = "整段原图连续追踪"
ANGLES = np.arange(48, dtype=np.float32) * (2 * np.pi / 48)
RADII = np.linspace(0.13, 1.24, 18, dtype=np.float32)[:, None]
POLAR_X = RADII * np.cos(ANGLES)
POLAR_Y = RADII * np.sin(ANGLES)


def _point(obj, scale):
    return (np.array([obj["x"], obj["y"]]) + 0.5) * scale - 0.5


def _geometry(obj, scale):
    return _point(obj, scale), float(obj["r"] * scale)


class _FrameNeighbors:
    """Index one fixed set of centers; all acceptance tests use the original distances."""

    def __init__(self, by_id):
        self.by_id = by_id
        self.ids = list(by_id)
        self.tree = cKDTree(np.array([by_id[i][0] for i in self.ids]).reshape(-1, 2))

    def nearby(self, point, reach):
        # The enclosing square includes all candidates of the circular tests below.
        return (self.ids[j] for j in self.tree.query_ball_point(point, reach, p=np.inf))

    def overlaps(self, point, radius, factor, exclude=None):
        for i in self.nearby(point, factor * radius):
            xy, r = self.by_id[i]
            if i != exclude and np.linalg.norm(xy - point) < factor * min(radius, r):
                return True
        return False

    def closer_prediction(self, track, point, radius, own):
        # A rival qualifies only below 1.52 times the radius and 0.56 of its
        # own radius away. Round that product upward for the enclosing search.
        for j in self.nearby(point, 0.86 * radius):
            q, s = self.by_id[j]
            if (
                j != track
                and 0.66 < s / radius < 1.52
                and np.linalg.norm(point - q) / s < min(0.56, own + 0.14)
            ):
                return True
        return False


def _drift(frames, tracks, scale, cancel):
    drift = np.zeros((len(frames), 2))
    last = None
    for t, frame in enumerate(frames):
        cancel()
        if t:
            drift[t] = drift[t - 1]
        if frame["reg"] is None:
            continue
        if last is not None:
            pairs = [
                _point(tr[t], scale) - _point(tr[last], scale) for tr in tracks if t in tr and last in tr
            ]
            delta = None
            if len(pairs) >= 3:
                middle = np.median(pairs, axis=0)
                inliers = np.linalg.norm(np.asarray(pairs) - middle, axis=1) <= max(2.4, 1.7 * scale)
                if np.count_nonzero(inliers) >= max(3, 0.55 * len(pairs)):
                    delta = np.median(np.asarray(pairs)[inliers], axis=0)
            if delta is None:
                shift = frame_drift(frames[last]["reg"].astype("float32"), frame["reg"].astype("float32"))
                if shift is not None:
                    delta = 2 * scale * shift
            if delta is not None:
                drift[t] += delta
        last = t
    return drift


def _sample(raw, xy, step, half):
    """A local square in a common sampling grid. Coordinates remain native."""
    axis = np.arange(-half, half + 1, dtype="float32") * step
    left, top = np.maximum(0, np.floor(xy + axis[0] - 2).astype(int))
    right, bottom = np.minimum(raw.shape[::-1], np.ceil(xy + axis[-1] + 3).astype(int))
    if left >= right or top >= bottom:
        return None
    crop = raw[top:bottom, left:right].astype("float32")
    xx, yy = np.meshgrid(axis + float(xy[0] - left), axis + float(xy[1] - top))
    return cv2.remap(
        crop, xx.astype("float32"), yy.astype("float32"), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )


def _normalized(values):
    norm = np.linalg.norm(values)
    return values.ravel() / norm if norm > 1.0e-6 else None


def _signature(panel, r):
    c = (len(panel) - 1) / 2
    z = cv2.remap(panel, np.float32(c + r * POLAR_X), np.float32(c + r * POLAR_Y), cv2.INTER_LINEAR)
    trimmed = np.clip(z, *np.percentile(z, [1, 99]))
    signal = trimmed - trimmed.mean()
    if np.std(signal) < 0.55:
        return None
    detail = trimmed - trimmed.mean(axis=1, keepdims=True)
    core = trimmed[RADII[:, 0] <= 0.76]
    core = core - np.median(core, axis=1, keepdims=True)
    contrast = max(1.0, np.percentile(trimmed, 90) - np.percentile(trimmed, 10))
    core_feature = float(np.percentile(abs(core), 96) / contrast)
    body = z[(RADII[:, 0] >= 0.22) & (RADII[:, 0] <= 1.13)]
    highlighted = body - np.median(body, axis=1, keepdims=True)
    body_feature = float(np.percentile(highlighted, 98) / contrast)
    rim = trimmed[RADII[:, 0] > 0.74]
    rim = rim - rim.mean(axis=0)
    rim /= np.maximum(np.linalg.norm(rim, axis=0), 1.0e-5)
    # The angular component supplies independent evidence when the object has
    # such structure. Isolated, textureless vesicles still have a boundary.
    return (
        _normalized(signal),
        _normalized(detail),
        np.linalg.norm(detail) / np.linalg.norm(signal),
        core_feature,
        rim,
        body_feature,
    )


def _reference(raw, xy, r):
    if r < 3.5:
        return None
    step = max(1.0, r / 16)
    panel = _sample(raw, xy, step, int(np.ceil(1.64 * r / step)) + 3)
    if panel is None:
        return None
    panel = cv2.GaussianBlur(panel, (0, 0), 0.82)
    sig = _signature(panel, r / step)
    return (panel, step, sig) if sig is not None else None


def _cap_peaks(panel, r):
    c = len(panel) // 2
    half = min(c, int(np.ceil(1.48 * r)))
    lo, hi = np.percentile(panel[c - half : c + half + 1, c - half : c + half + 1], [2, 95])
    return np.clip(panel, np.float32(lo), np.float32(hi))


@lru_cache(maxsize=180)
def _template_grid(half, ratio, origin):
    n = int(np.round(half * ratio))
    axis = np.arange(-n, n + 1, dtype="float32") / ratio + origin
    return n, *np.meshgrid(axis, axis)


def _localize(base, raw, expected, radius, reach, robust=False):
    panel, step, _ = base
    rad = radius / step
    search = max(2, int(np.ceil(reach / step)))
    half = int(np.ceil(1.21 * rad))
    outer = int(np.ceil(1.24 * half)) + search + 1
    target = _sample(raw, expected, step, outer)
    if target is None:
        return None
    target = cv2.GaussianBlur(target, (0, 0), 0.82)
    if robust:
        panel, target = _cap_peaks(panel, rad), _cap_peaks(target, rad)
    origin = (len(panel) - 1) / 2
    best = None
    for ratio in (1.0, 0.91, 1.10, 0.82, 1.21):
        n, xx, yy = _template_grid(half, ratio, origin)
        template = cv2.remap(panel, xx, yy, cv2.INTER_LINEAR)
        if float(template.std()) < 0.55:
            continue
        span = n + search
        region = target[outer - span : outer + span + 1, outer - span : outer + span + 1]
        scores = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (x, y) = cv2.minMaxLoc(scores)
        delta = np.array([x - search, y - search], dtype=float)
        if 0 < x < 2 * search and 0 < y < 2 * search:
            before = np.array([scores[y, x - 1], scores[y - 1, x]])
            after = np.array([scores[y, x + 1], scores[y + 1, x]])
            delta += np.clip(
                0.5 * (after - before) / np.maximum(2 * peak - before - after, 1.0e-6), -0.5, 0.5
            )
        rank = peak - 0.07 * abs(np.log(ratio)) - 0.018 * np.linalg.norm(delta) / search
        if best is None or rank > best[0]:
            best = rank, peak, delta, ratio
    if best is None:
        return None
    _, score, delta, ratio = best
    return expected + delta * step, score, ratio


def _reciprocal(base, fresh, radius, ratio, robust=False):
    """The current object must point back to the original center and scale."""
    past, past_step, _ = base
    current, current_step, _ = fresh
    if robust:
        past = _cap_peaks(past, radius / past_step)
        current = _cap_peaks(current, radius * ratio / current_step)
    half = int(np.ceil(1.16 * radius / past_step))
    center = (len(current) - 1) / 2
    axis = np.float32(
        np.arange(-half, half + 1, dtype="float32") * (past_step * ratio / current_step) + center
    )
    xx, yy = np.meshgrid(axis, axis)
    template = cv2.remap(current, xx, yy, cv2.INTER_LINEAR)
    if float(template.std()) < 0.55:
        return False
    scores = cv2.matchTemplate(past, template, cv2.TM_CCOEFF_NORMED)
    _, peak, _, (x, y) = cv2.minMaxLoc(scores)
    middle = (len(scores) - 1) / 2
    return peak >= 0.72 and np.hypot(x - middle, y - middle) * past_step <= max(1.8, 0.16 * radius)


def _ring_agreement(a, b):
    spokes = np.sum(a[4] * b[4], axis=0)
    return float(np.median(spokes)), float(np.mean(spokes >= 0.57))


def _lost_landmark(a, b):
    # A distinct lumen feature can migrate to the perimeter. Confirm that an
    # angular highlight still exists on the same object before accepting that
    # change. Replacing a textured vesicle with a smooth twin fails both tests.
    return a[3] > 0.23 and b[3] < 0.30 * a[3] and (a[5] < 0.18 or b[5] < max(0.20, 0.34 * a[5]))


def _realign_anchor(anchor, image, pos, radius, fixed_r):
    """Locate the fixed landmark again on the current image before comparing spokes."""
    fixed_r = float(fixed_r)
    hit = _localize(anchor, image, pos, fixed_r, 0.34 * radius, True)
    if hit is None:
        return None
    center, score, k = hit
    new_r = fixed_r * k
    if score < 0.88 or np.linalg.norm(pos - center) > 0.27 * radius or not 0.82 < new_r / radius < 1.22:
        return None
    panel = _reference(image, center, new_r)
    if panel is None or not _reciprocal(anchor, panel, fixed_r, k, True):
        return None
    radial, coverage = _ring_agreement(anchor[2], panel[2])
    if radial < 0.82 or coverage < 0.73 or _lost_landmark(anchor[2], panel[2]):
        return None
    return center, new_r, score, radial, panel[2]


def _other_peak(base, image, expected, pos, r, ratio, robust):
    """Search beyond the tight tracking gate for an undetected look-alike."""
    panel, step, _ = base
    n = int(np.ceil(1.17 * r * ratio / step))
    search = max(3, int(np.ceil(2.20 * r / step)))
    target = _sample(image, expected, step, n + search)
    if target is None:
        return None
    target = cv2.GaussianBlur(target, (0, 0), 0.82)
    if robust:
        panel = _cap_peaks(panel, r / step)
        target = _cap_peaks(target, r / step)
    axis = np.arange(-n, n + 1, dtype="float32") / ratio + (len(panel) - 1) / 2
    xx, yy = np.meshgrid(axis, axis)
    template = cv2.remap(panel, xx, yy, cv2.INTER_LINEAR)
    if template.std() < 0.55:
        return None
    scores = cv2.matchTemplate(target, template, cv2.TM_CCOEFF_NORMED)
    offset = search + (pos - expected) / step
    y, x = np.rint(offset[::-1]).astype(int)
    reference = float(scores[y, x])
    iy, ix = np.ogrid[: scores.shape[0], : scores.shape[1]]
    competing = (ix - offset[0]) ** 2 + (iy - offset[1]) ** 2 >= (0.85 * r * ratio / step) ** 2
    competing &= (ix - search) ** 2 + (iy - search) ** 2 <= search**2
    scores[~competing] = -1.0
    _, peak, _, (px, py) = cv2.minMaxLoc(scores)
    if peak < max(0.83, reference - 0.12):
        return None
    return expected + step * (np.array([px, py]) - search)


def _match_object(base, image, expected, r, age, robust):
    reach = max(3.0, (0.77 if robust or age > 1 else 0.55) * r)
    match = _localize(base, image, expected, r, reach, robust)
    if match is None:
        return None
    pos, score, ratio = match
    motion = np.linalg.norm(pos - expected) / r
    if robust:
        if score < (0.79 if age == 1 else 0.86) or motion > (0.72 if age == 1 else 0.58):
            return None
    elif score < (0.77 if age == 1 else 0.84) or motion > (0.50 if age == 1 else 0.64):
        return None
    fresh = _reference(image, pos, r * ratio)
    if fresh is None:
        return None
    a, b = base[2], fresh[2]
    if _lost_landmark(a, b):
        return None
    shape = float(a[0] @ b[0])
    if robust:
        shape, coverage = _ring_agreement(a, b)
        if shape < 0.79 or coverage < 0.70:
            return None
    else:
        detail = float(a[1] @ b[1]) if a[1] is not None and b[1] is not None else 0.0
        if shape < (0.69 if age == 1 else 0.78):
            return None
        if min(a[2], b[2]) > 0.29 and detail < (0.24 if age == 1 else 0.46):
            return None
    if not _reciprocal(base, fresh, r, ratio, robust):
        return None
    return pos, score, ratio, motion, b, shape


def _observed(raw, ref, loc, ratio, scale, unit, membrane, strategy):
    r = ref["r"] * scale
    xy = (loc + 0.5) / scale - 0.5
    poly = ref.get("poly")
    if poly is not None:
        poly = ((poly - [ref["x"], ref["y"]]) * ratio + xy).astype("float32")
    seed = dict(x=float(xy[0]), y=float(xy[1]), r=ref["r"] * ratio, poly=poly)
    kind = strategy if strategy in ("rim", "disk") else "auto"
    result = _refine(raw, seed, scale, unit, membrane, kind)
    if result["edge_status"].startswith("原图") and result["edge_support"] >= 0.75:
        moments = cv2.moments(result["poly"])
        if moments["m00"] > 0:
            center = np.array([moments["m10"], moments["m01"]]) / moments["m00"]
            if np.linalg.norm(center - xy) * scale <= max(1.5, 0.15 * r * ratio):
                result["x"], result["y"] = map(float, center)
        return result, float(result["edge_support"])
    # A dim dark core or an uneven membrane can have a clear edge of the
    # opposite polarity. It still needs distributed, independently measured rays.
    edge = measure_edge(raw, *loc, r * ratio)
    if edge is None:
        return None
    point, poly, support, _ = edge
    area = cv2.contourArea(poly)
    radius = np.sqrt(area / np.pi)
    if support < 0.77 or np.linalg.norm(point - loc) > max(1.8, 0.15 * radius):
        return None
    x, y = (point + 0.5) / scale - 0.5
    return dict(
        x=float(x),
        y=float(y),
        r=radius / scale,
        d=2 * radius * unit,
        area=area * unit**2,
        poly=((poly + 0.5) / scale - 0.5).astype("float32"),
    ), float(support)


def _dim_edge(raw, loc, r, scale, unit):
    """Two starting radii must independently find the same weak native contour."""
    from guvstudio.tracking.temporal import _tracking_patch

    panel = _tracking_patch(raw, loc, int(np.ceil(1.5 * r)) + 5)
    if panel is None:
        return None
    im, corner = panel
    first = measure_edge(im, *(loc - corner), 0.96 * r, sensitivity=1.55)
    if first is None or first[2] < 0.75:
        return None
    second = measure_edge(im, *(loc - corner), 1.06 * r, sensitivity=1.55, polarity=first[3])
    if second is None or second[2] < 0.75:
        return None
    if np.percentile(np.linalg.norm(first[1] - second[1], axis=1), 85) > max(1.3, 0.07 * r):
        return None
    fitted, poly, support, _ = first if first[2] >= second[2] else second
    area = cv2.contourArea(poly)
    x, y = (fitted + corner + 0.5) / scale - 0.5
    radius = np.sqrt(area / np.pi)
    return dict(
        x=float(x),
        y=float(y),
        r=radius / scale,
        d=2 * radius * unit,
        area=area * unit**2,
        poly=((poly + corner + 0.5) / scale - 0.5).astype("float32"),
    ), float(support)


def complete_sequence(frames, tracks, plan, options, cancel, progress=None):
    """Finish one field in place. Accept only new, measured observations."""
    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale, tracking_channel

    if len(frames) < 2 or not tracks or all(len(tr) == len(frames) for tr in tracks):
        return 0
    src = plan["source"]
    data = source_io.source_data(src)
    times = plan["times"]
    unit = spatial_scale(src)
    scale = plan["size"] / 976
    drift = _drift(frames, tracks, scale, cancel)
    original = [sorted(tr) for tr in tracks]
    channel = tracking_channel(src)

    planes = OrderedDict()
    plane_bytes = 0

    def raw(t):
        nonlocal plane_bytes
        if t in planes:
            planes.move_to_end(t)
            return planes[t]
        image = data.plane(plan["scene"], src.z, times[t], channel)
        # Keep up to 64 MiB for old anchors in the two sweeps. Large images
        # retain the previous three-plane working set.
        while len(planes) >= 3 and plane_bytes + image.nbytes > 64 * 1024**2:
            _, old = planes.popitem(last=False)
            plane_bytes -= old.nbytes
        planes[t] = image
        plane_bytes += image.nbytes
        return image

    templates = [{} for _ in tracks]

    def reference(i, t):
        cache = templates[i]
        if t not in cache:
            xy, r = _geometry(tracks[i][t], scale)
            cache[t] = _reference(raw(t), xy, r)
        return cache[t]

    def fixed_anchors(hits, t):
        k = bisect_left(hits, t)
        return hits[k - 1] if k else None, hits[k] if k < len(hits) else None

    def prediction(i, ref, t, opposite):
        xy, r = _geometry(tracks[i][ref], scale)
        predicted = xy + drift[t] - drift[ref]
        if opposite is not None:
            far, _ = _geometry(tracks[i][opposite], scale)
            fraction = (times[t] - times[ref]) / (times[opposite] - times[ref])
            residual = far - xy - (drift[opposite] - drift[ref])
            if np.linalg.norm(residual) < 2.8 * r:
                predicted += fraction * residual
        return predicted, r

    @lru_cache(maxsize=2)
    def detections(t):
        items = frames[t]["objects"]
        return (
            np.array([_point(o, scale) for o in items]).reshape(-1, 2),
            np.array([o["r"] * scale for o in items]),
        )

    @lru_cache(maxsize=256)
    def appearance(t, j):
        return _reference(raw(t), *_geometry(frames[t]["objects"][j], scale))

    def competes(t, ref, expected, pos, r, ratio, base, occupied, image, robust, motion):
        points, radii = detections(t)
        current_r = r * ratio
        indices = np.flatnonzero(
            (radii > 0.70 * current_r)
            & (radii < 1.37 * current_r)
            & (np.linalg.norm(points - pos, axis=1) > 0.70 * np.minimum(radii, current_r))
            & (np.linalg.norm(points - expected, axis=1) < 2.45 * r)
        )
        alternate = [(points[j], radii[j], int(j)) for j in indices]
        if motion > 0.20 or abs(times[t] - times[ref]) > 2:
            peak = _other_peak(base, image, expected, pos, r, ratio, robust)
            if peak is not None and not any(np.linalg.norm(peak - p) < 0.65 * s for p, s, _ in alternate):
                alternate.append((peak, current_r, None))
        for p, s, j in alternate:
            if occupied.overlaps(p, s, 0.78):
                continue
            twin = appearance(t, j) if j is not None else _reference(image, p, s)
            if twin is None or float(twin[2][0] @ base[2][0]) < 0.78:
                continue
            # A neighbour already visible beside the reference has its own
            # spatial history. A newly appearing, similar neighbour does not.
            previous = p - (drift[t] - drift[ref])
            before = _reference(raw(ref), previous, s)
            if before is not None and float(before[2][0] @ twin[2][0]) >= 0.85:
                continue
            return True
        return False

    def find(i, t, ref, fixed, expected, r, image, occupied, robust):
        base = reference(i, ref)
        if base is None:
            return None
        age = abs(times[t] - times[ref])
        border = np.minimum(expected, np.array(image.shape[::-1]) - 1 - expected)
        if min(border) < 0.84 * r:
            return None
        observed = _match_object(base, image, expected, r, age, robust)
        if observed is None:
            return None
        pos, score, ratio, motion, b, shape = observed
        # Keep an independent pre-gap anchor. An evolving, nearly uniform
        # vesicle can continue through adjacent frames if independently seen at
        # every step, while jumping an unobserved interval needs extra evidence.
        anchor = reference(i, fixed)
        if anchor is None:
            return None
        sig = anchor[2]
        anchor_shape = float(sig[0] @ b[0])
        if robust or anchor_shape < 0.44:
            anchor_ring, coverage = _ring_agreement(sig, b)
            if anchor_ring < 0.65 or coverage < 0.60:
                # The older detection and the immediately preceding template
                # may use centers on different sides of a bright patch.
                # Align the old landmark independently on this image.
                if age > 2 or motion > 0.23 or score < 0.90 or shape < 0.88:
                    return None
                corrected = _realign_anchor(anchor, image, pos, r * ratio, tracks[i][fixed]["r"] * scale)
                if corrected is None:
                    return None
                pos, aligned_r, old_score, anchor_ring, b = corrected
                ratio = aligned_r / r
                score = min(score, old_score)
                motion = np.linalg.norm(pos - expected) / r
            anchor_shape = anchor_ring
        if _lost_landmark(sig, b):
            return None
        if competes(t, ref, expected, pos, r, ratio, base, occupied, image, robust, motion):
            return None
        if age > 1 and (motion > 0.36 or age > 5):
            anchor_xy, anchor_r = _geometry(tracks[i][fixed], scale)
            dist = np.linalg.norm(pos - anchor_xy - drift[t] + drift[fixed]) / max(r, anchor_r)
            angular = float(sig[1] @ b[1]) if sig[1] is not None and b[1] is not None else 0.0
            detail_fraction = min(sig[2], b[2])
            distinctive = (detail_fraction > 0.22 and angular >= 0.62) or (
                detail_fraction > 0.10 and angular >= 0.91 and score >= 0.90
            )
            if not distinctive and (dist > 0.28 or score < 0.92 or anchor_shape < 0.84):
                return None
            points, radii = detections(t)
            close = np.flatnonzero(np.max(np.abs(points - expected), axis=1) <= 2.45 * r)
            for j in close:
                p, rad = points[j], radii[j]
                if (
                    0.73 < rad / (r * ratio) < 1.35
                    and np.linalg.norm(p - pos) > 0.68 * min(rad, r * ratio)
                    and np.linalg.norm(p - expected) < 2.45 * r
                ):
                    return None
        result = _observed(
            image,
            tracks[i][ref],
            pos,
            ratio,
            scale,
            unit,
            src.membrane is not None,
            options.segmentation_strategy,
        )
        if result is None and age <= 2 and motion < 0.19 and score >= 0.82 and shape >= 0.75:
            result = _dim_edge(image, pos, r * ratio, scale, unit)
        if result is None:
            return None
        obj, support = result
        if robust and support < 0.84:
            return None
        point, measured_r = _geometry(obj, scale)
        poly = (obj["poly"] + 0.5) * scale - 0.5
        if (
            not 0.80 < measured_r / (r * ratio) < 1.24
            or np.any(poly < 0.5)
            or np.any(poly >= np.array(image.shape[::-1]) - 1)
            or np.linalg.norm(point - pos) > max(1.8, 0.16 * measured_r)
        ):
            return None
        fixed_r = tracks[i][fixed]["r"] * scale
        if not 0.65 < measured_r / fixed_r < 1.55 and (anchor_shape < 0.69 or shape < 0.83):
            return None
        obj.update(
            source=SOURCE,
            quality=100 * min(score, shape, support),
            sequence_evidence=dict(
                ref_frame=times[ref] + 1,
                match=round(float(score), 4),
                support=round(support, 4),
                gap=age - 1,
                direction="正向" if ref < t else "反向",
                comparison="周边轮廓" if robust else "局部外观",
            ),
        )
        return obj

    added = 0
    for forward in (True, False):
        anchors = original
        if not forward:
            # A strongly observed return after an interruption can also anchor
            # a backward search into the gap, including at the end of a stack.
            anchors = []
            for tr, old in zip(tracks, original):
                returns = []
                for t, obj in tr.items():
                    ev = obj.get("sequence_evidence")
                    if (
                        ev
                        and ev["gap"] > 0
                        and ev["match"] >= 0.88
                        and ev["support"] >= 0.83
                        and (t + 1 in tr or ev["match"] >= 0.95)
                    ):
                        returns.append(t)
                anchors.append(sorted(old + returns))
        latest = [None] * len(tracks)
        order = range(len(frames)) if forward else range(len(frames) - 1, -1, -1)
        for index, t in enumerate(order, 1):
            cancel()
            if progress is not None:
                stage = "整段连续追踪（首遍）" if forward else "整段连续追踪（回扫）"
                progress(stage, index, len(frames), times[t] + 1)
            if frames[t]["reg"] is None:
                continue
            requests = []
            priors = {}
            occupied_geometry = {}
            for i, tr in enumerate(tracks):
                if t in tr:
                    latest[i] = t
                    occupied_geometry[i] = _geometry(tr[t], scale)
                    if templates[i] and t in original[i]:
                        templates[i].clear()
                    continue
                ref = latest[i]
                if ref is None:
                    continue
                left, right = fixed_anchors(anchors[i], t)
                fixed, opposite = (left, right) if forward else (right, left)
                if fixed is None:
                    continue
                # Keep only the independent anchor and most recent observation for
                # this gap. Cache unusable templates too, until either anchor changes.
                cache = templates[i]
                for old in tuple(cache):
                    if old != ref and old != fixed:
                        del cache[old]
                priors[i] = prediction(i, ref, t, opposite)
                requests.append((i, ref, fixed, opposite))
            if not requests:
                continue
            proposed = {}
            image = raw(t)
            occupied = _FrameNeighbors(occupied_geometry)
            predicted = _FrameNeighbors(priors)
            for i, ref, fixed, opposite in requests:
                cancel()
                expected, radius = priors[i]
                obj = find(i, t, ref, fixed, expected, radius, image, occupied, False)
                if obj is None:
                    obj = find(i, t, ref, fixed, expected, radius, image, occupied, True)
                if obj is None and ref != fixed:
                    expected, radius = prediction(i, fixed, t, opposite)
                    obj = find(i, t, fixed, fixed, expected, radius, image, occupied, True)
                if obj is None:
                    continue
                p, r = _geometry(obj, scale)
                if occupied.overlaps(p, r, 0.85):
                    continue
                own = np.linalg.norm(p - priors[i][0]) / r
                if predicted.closer_prediction(i, p, r, own):
                    continue
                proposed[i] = (obj, p, r)
            peers = _FrameNeighbors({i: (p, r) for i, (_, p, r) in proposed.items()})
            for i, (obj, p, r) in proposed.items():
                if peers.overlaps(p, r, 0.9, exclude=i):
                    continue
                tracks[i][t] = obj
                latest[i] = t
                added += 1
    return added
