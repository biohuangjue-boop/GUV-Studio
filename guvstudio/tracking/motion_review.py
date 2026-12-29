"""Experimental motion and 1→2 review. Never changes the study or official IDs.

The moving assignment is a shadow of the measured data. It receives all measured
objects, before cohort or quality selection. IDs are labels, not correspondence
constraints. Geometry proposes events. Independent image evidence can narrow a
time interval, but a 2-D dark gap cannot establish membrane scission.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations
from math import hypot, isfinite, log
from statistics import median, multimode

import numpy as np
from scipy.ndimage import gaussian_filter1d, map_coordinates
from scipy.signal import find_peaks
from scipy.spatial import cKDTree

from guvstudio.measurement.size import final_size
from guvstudio.selection.track_stability import signed_numbers
from guvstudio.tracking.motion_paths import (
    Motion,
    Observation,
    Parameters,
    associate,
    predict,
    reverse_disagreements,
)

__all__ = [
    "Candidate",
    "Motion",
    "Observation",
    "Parameters",
    "associate",
    "find_splits",
    "fitted_center",
    "membrane_strip",
    "observations",
    "reverse_disagreements",
    "rim_gap",
]


@dataclass(frozen=True)
class Candidate:
    parent: int
    first: int
    second: int
    reference: int
    last_single: int
    first_pair: int
    last_pair: int
    area_ratio: float
    centroid_error: float
    separation: float
    parent_area: float
    gap_frame: int | None = None
    status: str = "待核对"
    profiles: tuple = ()
    ambiguous_link: bool = False
    provisional: bool = False


def fitted_center(obj, circle):
    """Use the same fitted position as the single-track review, if present."""
    if not circle or len(obj) <= 18 or obj[14] == "原图人工自由轮廓":
        return None
    fit = obj[18]
    if (
        isinstance(fit, (list, tuple))
        and len(fit) >= 3
        and all(type(v) in (int, float) and isfinite(v) for v in fit[:3])
        and fit[2] > 0
    ):
        return fit[0], fit[1]
    return None


def observations(field):
    """Return fresh immutable data in source pixels. Never infer a missing size."""
    scale = field["pixelScale"]
    if type(scale) not in (int, float) or not isfinite(scale) or scale <= 0:
        raise ValueError("缺少有效的像素标定。")
    result = {}
    for frame, ids in zip(field["frames"], signed_numbers(field), strict=True):
        n = frame["sourceFrame"]
        if type(n) is not int or result and n <= next(reversed(result)):
            raise ValueError("需要按原始帧顺序排列的时序图像。")
        rows = result[n] = []
        for number, obj in zip(ids, frame["objects"], strict=True):
            d, a = final_size(obj, field.get("circleSize", False))
            if d is None or not all(isinstance(c, (float, int)) and isfinite(c) for c in obj[1:3]):
                continue
            x, y = fitted_center(obj, field.get("circleSize")) or obj[1:3]
            rows.append(Observation(n, obj[0], x, y, d / scale, a / scale**2, number <= 0))
    return result


def membrane_strip(image, a, b):
    """Read five parallel center chords in original image pixels for plotting and testing."""
    if image is None or image.ndim != 2:
        return None
    distance = hypot(b.x - a.x, b.y - a.y)
    if distance < 8 or min(a.diameter, b.diameter) < 8:
        return None
    dx, dy = (b.x - a.x) / distance, (b.y - a.y) / distance
    u = np.linspace(0, distance, int(distance * 2) + 1)
    v = np.linspace(-1, 1, 5)[:, None] * max(1.0, 0.045 * min(a.diameter, b.diameter))
    x, y = a.x + dx * u - dy * v, a.y + dy * u + dx * v
    if min(x.min(), y.min()) < 0 or x.max() > image.shape[1] - 1 or y.max() > image.shape[0] - 1:
        return None
    samples = map_coordinates(image, [y, x], order=1, output=np.float32)
    profile = gaussian_filter1d(np.median(samples, axis=0), 1.1)
    if not np.all(np.isfinite(samples)):
        return None
    return u, samples, profile


def rim_gap(image, a, b):
    """Require two opposing, separated bright rims on a narrow strip. Image is
    a 2-D membrane channel in the same pixel coordinates as a and b.
    Never use this on transmitted-light or diffuse internal fluorescence.
    """
    strip = membrane_strip(image, a, b)
    if strip is None:
        return None
    u, samples, profile = strip
    distance = u[-1]
    base = np.percentile(profile, 15)
    amp = float(profile.max() - base)
    noise = 1.4826 * np.median(np.abs(np.diff(samples, axis=1)))
    if (
        not isfinite(amp)
        or amp <= 0
        or amp < max(7 * noise, 2.5 * np.median(np.abs(profile - np.median(profile))))
    ):
        return None
    peaks, _ = find_peaks(profile, prominence=0.22 * amp, distance=4)
    for i, j in combinations(peaks, 2):
        if abs(u[i] - a.diameter / 2) > 0.19 * a.diameter + 2:
            continue
        if abs(distance - u[j] - b.diameter / 2) > 0.19 * b.diameter + 2 or u[j] - u[i] < 2.5:
            continue
        weaker = float(min(profile[i], profile[j]) - base)
        if weaker < 0.38 * amp:
            continue
        drop = float((min(profile[i], profile[j]) - profile[i : j + 1].min()) / weaker)
        if drop >= 0.45:
            # Require the two rims and the valley on a majority of parallel chords.
            levels = np.minimum(samples[:, i], samples[:, j])
            separate = levels - np.min(samples[:, i : j + 1], axis=1)
            if np.count_nonzero((separate >= 0.22 * amp) & (levels > base + 0.32 * amp)) >= 3:
                return round(float(u[j] - u[i]), 2), round(min(1.0, drop), 3)
    return None


def _prior_pair(motion, previous, start, config, d0, area0):
    """A temporary merge can be assigned a brand new ID. Search before its
    birth too. Two earlier measured pairs must support the competing path.
    """
    # Drop an earlier branch that the one-to-one assignment joined to the
    # larger merged blob. Its off-center position would hide its companion.
    previous = [o for o in previous if abs(log(o.diameter / d0)) <= 0.22]
    t0 = previous[0].frame
    conflicts = 0
    for t in range(t0 - 1, start - 2 * config.history - 1, -1):
        rows = motion.by_frame.get(t, ())
        if len(rows) < 2:
            continue
        # Walk back about the earlier end of the measured history.
        x, y = predict(previous[:4][::-1], t, motion.drift, motion.velocity)
        local = [
            o for k, o in rows if 0.19 * d0 <= o.diameter <= 1.03 * d0 and hypot(o.x - x, o.y - y) < 1.12 * d0
        ]
        if len(local) > 10:
            return True
        for a, b in combinations(local, 2):
            total = a.area + b.area
            if not config.min_area_ratio <= total / area0 <= config.max_area_ratio:
                continue
            if not 0.35 * d0 < hypot(a.x - b.x, a.y - b.y) < 1.72 * d0:
                continue
            cx = (a.area * a.x + b.area * b.x) / total
            cy = (a.area * a.y + b.area * b.y) / total
            if hypot(cx - x, cy - y) < 0.38 * d0:
                conflicts += 1
                break
        if conflicts >= 2:
            return True
    return False


def _hypothesis(motion, previous, key, a, b, start, config):
    tracks = motion.tracks
    p = previous[-1]
    d0 = median(o.diameter for o in previous)
    area0 = median(o.area for o in previous)
    if sum(abs(log(o.diameter / d0)) <= 0.22 for o in previous) < config.before:
        return None
    if key not in (a, b) and start in tracks[key]:
        return None
    # The two existing neighbors interpretation takes precedence even if temporary
    # contact replaced an ID. No training labels or truth coordinates are read.
    recent_start = start - config.history
    for child in (a, b):
        if child != key and any(recent_start <= n < start for n in tracks[child]):
            return None
    if any(
        (child, n) in motion.ambiguous for child in (a, b) for n in range(start + 1, start + config.after)
    ):
        return None
    if any((key, o.frame) in motion.ambiguous for o in previous[-2:]):
        return None
    x, y = predict(previous, start, motion.drift, motion.velocity)
    ca, cb = tracks[a][start], tracks[b][start]
    if max(hypot(c.x - x, c.y - y) for c in (ca, cb)) > 0.98 * d0:
        return None
    if not (0.19 * d0 <= min(ca.diameter, cb.diameter) and max(ca.diameter, cb.diameter) <= 0.954 * d0):
        return None
    cx = (ca.area * ca.x + cb.area * cb.x) / (ca.area + cb.area)
    cy = (ca.area * ca.y + cb.area * cb.y) / (ca.area + cb.area)
    center_error = hypot(cx - x, cy - y) / d0
    if center_error > config.max_centroid_error:
        return None
    # If a nearly unchanged contour still follows the predicted path more
    # closely than the pair centroid, prefer a newly arriving neighbor.
    if any(
        child.diameter >= 0.90 * d0 and hypot(child.x - x, child.y - y) / d0 < min(0.22, center_error)
        for child in (ca, cb)
    ):
        return None
    # Reject a transient merge and re-split. Count independent old centers
    # behind the proposed parent in at least two observed preceding frames.
    conflicts = 0
    for o in previous:
        if any(
            k != key and hypot(r.x - o.x, r.y - o.y) < d0 * 0.98 and r.diameter > 0.24 * d0
            for k, r in motion.by_frame.get(o.frame, ())
        ):
            conflicts += 1
    if conflicts >= 2 or _prior_pair(motion, previous, start, config, d0, area0):
        return None
    end = start
    for t in range(start, start + config.after):
        left, right = tracks[a].get(t), tracks[b].get(t)
        if not left or not right:
            return None
        if not all(
            0.72 < current.diameter / first.diameter < 1.33 for current, first in ((left, ca), (right, cb))
        ):
            return None
        gap = 2 * hypot(left.x - right.x, left.y - right.y) / (left.diameter + right.diameter)
        if gap < 0.76 or (t == start and gap > 1.72):
            return None
        if t == start:
            initial_separation = gap
        end = t
    ratio = median((tracks[a][n].area + tracks[b][n].area) / area0 for n in range(start, end + 1))
    if not config.min_area_ratio <= ratio <= config.max_area_ratio:
        return None
    if max(tracks[c][n].diameter for n in range(start, end + 1) for c in (a, b)) > 0.99 * d0:
        return None
    while end + 1 in tracks[a] and end + 1 in tracks[b]:
        end += 1
    # Temporary over-segmentation can last several frames. If a large single
    # contour immediately returns at the predicted pair center, withhold it.
    if end < start + config.after + 2:
        centers = []
        for t in range(start, end + 1):
            r, s = tracks[a][t], tracks[b][t]
            total = r.area + s.area
            centers.append(
                Observation(
                    t,
                    "",
                    (r.x * r.area + s.x * s.area) / total,
                    (r.y * r.area + s.y * s.area) / total,
                    d0,
                    total,
                )
            )
        for t in range(end + 1, end + 3):
            rows = motion.by_frame.get(t, ())
            if not rows or (t in tracks[a] and t in tracks[b]):
                continue
            px, py = predict(centers, t, motion.drift, motion.velocity)
            if any(
                0.94 * d0 <= o.diameter <= 1.16 * d0 and hypot(o.x - px, o.y - py) < 0.43 * d0
                for _, o in rows
            ):
                return None
    stable = [o for o in previous if abs(log(o.diameter / d0)) <= 0.12] or previous
    base_id = multimode(o.label for o in stable)[0]
    reference = max(o.frame for o in stable if o.label == base_id)
    return Candidate(
        key, a, b, reference, p.frame, start, end, ratio, center_error, initial_separation, area0
    )


def find_splits(motion, config=Parameters(), *, read_membrane=None, check=None):
    """Candidate time is the first simultaneous *measured* pair. Retain the
    identity ambiguity separately from visible membrane evidence. Any image
    reader must return a registered 2-D image in original pixel coordinates.
    """
    tracks = motion.tracks
    events, proposals = [], []
    starts = defaultdict(list)
    for k, trace in tracks.items():
        starts[min(trace)].append(k)
    for start, fresh in starts.items():
        if check is not None:
            check()
        frames = motion.by_frame[start]
        if len(frames) < 2:
            continue
        fresh = {k for k in fresh if all(t in tracks[k] for t in range(start, start + config.after))}
        if not fresh:
            continue
        # Include new-new and new-continuing pairs. A daughter can keep the
        # earlier ID and one missing parent observation is common near a neck.
        local_tree = cKDTree([o.xy for _, o in frames])
        parents = {}
        for n in range(start - 1, start - 2 - config.max_missing, -1):
            for k, _ in motion.by_frame.get(n, ()):
                if k in parents:
                    continue
                # A missing observation should not shorten the motion estimate.
                hist = [tracks[k][t] for t in range(n - config.history + 1, n + 1) if t in tracks[k]]
                if len(hist) >= config.before:
                    parents[k] = hist
        for key, history in parents.items():
            x, y = predict(history, start, motion.drift, motion.velocity)
            diameter = median(o.diameter for o in history)
            near = [frames[j][0] for j in local_tree.query_ball_point([x, y], 0.98 * diameter)]
            if len(near) < 2 or len(near) > 10 or not fresh.intersection(near):
                continue
            for a, b in combinations(sorted(near), 2):
                if a not in fresh and b not in fresh:
                    continue
                candidate = _hypothesis(motion, history, key, a, b, start, config)
                if candidate:
                    proposals.append(candidate)
    # Avoid claiming two parents for a daughter or multiple incompatible
    # outcomes for one parent. Competing explanations stay unassigned.
    for c in proposals:
        if any(
            d is not c
            and abs(d.first_pair - c.first_pair) < config.after
            and (c.parent == d.parent or {c.first, c.second} & {d.first, d.second})
            for d in proposals
        ):
            continue
        evidence, seen, gap = [], None, None
        if read_membrane is not None:
            for n in range(c.first_pair, min(c.last_pair + 1, c.first_pair + 6)):
                image = read_membrane(n)
                result = rim_gap(image, tracks[c.first][n], tracks[c.second][n])
                if result:
                    evidence.append((n, *result))
                    if seen == n - 1 and gap is None:
                        gap = seen
                    seen = n
        uncertain = any(
            v.uncertain
            for k in (c.first, c.second)
            for n, v in tracks[k].items()
            if c.first_pair <= n < c.first_pair + config.after
        )
        uncertain |= tracks[c.parent][c.last_single].uncertain
        status = "可见双峰间隔" if gap is not None else "仅几何候选"
        ambiguous_link = any((k, c.first_pair) in motion.ambiguous for k in (c.first, c.second))
        events.append(
            replace(
                c,
                gap_frame=gap,
                status=status,
                profiles=tuple(evidence),
                ambiguous_link=ambiguous_link,
                provisional=uncertain,
            )
        )
    return sorted(events, key=lambda c: (c.first_pair, c.parent))
