"""Experimental motion compensation and diagnostic assignment.

Only coordinates, final sizes and frame indices enter the matching cost.
There are no GUI, file access, signal intensity or selection dependencies.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import pairwise
from math import hypot, isfinite, log, sqrt
from statistics import median

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import min_weight_full_bipartite_matching
from scipy.spatial import cKDTree


@dataclass(frozen=True)
class Observation:
    frame: int
    label: str
    x: float
    y: float
    diameter: float
    area: float
    uncertain: bool = False

    def __post_init__(self):
        if (
            type(self.frame) is not int
            or not all(isfinite(x) for x in (self.x, self.y, self.diameter, self.area))
            or self.diameter <= 0
            or self.area <= 0
        ):
            raise ValueError("需要有效的帧号、位置和实测尺寸。")

    @property
    def xy(self):
        return self.x, self.y


@dataclass(frozen=True)
class Parameters:
    # Experimental settings in original frame numbers and diameter ratios.
    max_missing: int = 2
    history: int = 6
    before: int = 3
    after: int = 3
    min_area_ratio: float = 0.55
    max_area_ratio: float = 1.6
    max_centroid_error: float = 0.31

    def __post_init__(self):
        if not (
            all(type(v) is int for v in (self.max_missing, self.history, self.before, self.after))
            and 0 <= self.max_missing <= 6
            and 2 <= self.before <= self.history
            and 2 <= self.after <= 12
            and all(
                type(v) in (int, float) and isfinite(v)
                for v in (self.min_area_ratio, self.max_area_ratio, self.max_centroid_error)
            )
            and 0 < self.min_area_ratio < self.max_area_ratio
            and 0 < self.max_centroid_error < 1
        ):
            raise ValueError("请检查漂移复核的帧数和范围。")


@dataclass
class Motion:
    tracks: dict[int, dict[int, Observation]]
    drift: dict[int, tuple[float, float]]
    support: dict[int, int]
    edges: dict[tuple[int, int], tuple[int, float]]
    ambiguous: set[tuple[int, int]]
    contacts: set[tuple[int, int]]
    velocity: bool
    by_frame: dict[int, list[tuple[int, Observation]]]


def _shared_shift(old, new):
    """Robust common translation from mutually closest comparable observations."""
    if min(len(old), len(new)) < 3:
        return (0.0, 0.0), 0
    p, q = (np.asarray([o.xy for o in pts]) for pts in (old, new))
    d, matches = cKDTree(q).query(p)
    inverse = cKDTree(p).query(q)[1]
    steps = [
        q[j] - p[i]
        for i, j in enumerate(matches)
        if inverse[j] == i
        and d[i] < old[i].diameter * 1.45 + 3
        and 0.74 <= new[j].diameter / old[i].diameter <= 1.35
    ]
    if len(steps) >= 3:
        shifts = np.array(steps)
        diff = np.linalg.norm(shifts - np.median(shifts, axis=0), axis=1)
        good = shifts[diff <= max(2.5, 0.11 * median(o.diameter for o in old))]
        if len(good) >= max(3, 0.55 * len(steps)):
            return tuple(float(x) for x in np.median(good, axis=0)), len(good)
    # Never extrapolate the stage from just the target and one neighbor.
    return (0.0, 0.0), 0


def predict(points, to, drift, use_velocity=True):
    last = points[-1]
    elapsed = to - last.frame
    start, end = drift[last.frame], drift[to]
    x, y = (last.x + end[0] - start[0], last.y + end[1] - start[1])
    if not use_velocity or len(points) < 2:
        return x, y
    # Subtract common motion first. A single bad center must not dominate prediction.
    steps = []
    recent = points[-5:]
    for a, b in pairwise(recent):
        dt = b.frame - a.frame
        da, db = drift[a.frame], drift[b.frame]
        steps.append(((b.x - a.x - db[0] + da[0]) / dt, (b.y - a.y - db[1] + da[1]) / dt))
    dx, dy = (median(values) for values in zip(*steps))
    bound = 0.65 * last.diameter + 1
    # When a single object moves on a smooth curve, the median of its recent
    # velocities lags behind. Fit a small acceleration only on consistent,
    # consecutive displacements. Abrupt changes keep the robust predictor.
    if (
        len(steps) >= 3
        and abs(elapsed) <= 3
        and all(abs(b.frame - a.frame) == 1 for a, b in pairwise(recent))
    ):
        direction = recent[-1].frame - recent[-2].frame
        span = len(steps)
        offsets = [direction * (i - (span - 1) / 2) for i in range(span)]
        weight = sum(u * u for u in offsets)
        vx, vy = (sum(s) / span for s in zip(*steps))
        ax, ay = (sum(u * v for u, v in zip(offsets, s)) / weight for s in zip(*steps))
        worst = max(hypot(sx - vx - u * ax, sy - vy - u * ay) for u, (sx, sy) in zip(offsets, steps))
        # The mean speed at a turning point may be small even if the
        # direction is changing consistently on both axes.
        brisk = hypot(dx, dy) > 0.12 * last.diameter
        smooth_turn = span >= 4 and hypot(ax, ay) > max(0.012 * last.diameter, 2 * worst)
        if (brisk or smooth_turn) and worst < 0.07 * last.diameter and hypot(ax, ay) < 0.115 * last.diameter:
            # Shrink the acceleration for noisy finite differences.
            horizon = 0.8 * (direction * span + elapsed) / 2
            dx, dy = vx + horizon * ax, vy + horizon * ay
            factor = min(1.0, bound / max(hypot(dx, dy), 1e-9)) * elapsed
            return x + dx * factor, y + dy * factor
    scatter = median(hypot(vx - dx, vy - dy) for vx, vy in steps)
    horizon = 3.0 if len(steps) >= 3 and scatter <= 0.045 * last.diameter else 2.5
    factor = min(1.0, bound / max(hypot(dx, dy), 1e-9)) * max(-horizon, min(elapsed, horizon))
    return x + dx * factor, y + dy * factor


def associate(frames, options=Parameters(), *, moving=True, check=None):
    """Sparse global one-to-one assignment with explicit no-match choices."""
    tracks, drift, support, edges, ambiguous = {}, {}, {}, {}, set()
    contacts = set()
    previous, shift = [], (0.0, 0.0)
    active = {}
    last_number = None
    for n, rows in frames.items():
        if check is not None:
            check()
        if type(n) is not int or any(row.frame != n for row in rows):
            raise ValueError("观测和时序帧号不一致。")
        if last_number is not None and n <= last_number:
            raise ValueError("时序帧号必须递增。")
        last_number = n
        delta, count = _shared_shift(previous, rows) if moving else ((0.0, 0.0), 0)
        previous = rows
        shift = drift[n] = (shift[0] + delta[0], shift[1] + delta[1])
        support[n] = count
        active = {k: v for k, v in active.items() if n - v[-1].frame <= options.max_missing + 1}
        keys = list(active)
        used = set()
        if keys and rows:
            search = cKDTree([o.xy for o in rows])
            left, right, costs, err = [], [], [], {}
            near_left, near_right = defaultdict(list), defaultdict(list)
            for i, key in enumerate(keys):
                tr = active[key]
                predicted = predict(tr, n, drift, moving)
                last = tr[-1]
                dt = n - last.frame
                diameter = median(x.diameter for x in tr[-3:])
                radius = (diameter * (0.72 if len(tr) < 2 else 0.55) + 3) * sqrt(dt)
                for j in search.query_ball_point(predicted, radius):
                    now = rows[j]
                    deviation = abs(log(now.diameter / diameter))
                    if deviation > 0.53:
                        continue
                    residual = hypot(now.x - predicted[0], now.y - predicted[1])
                    cost = 0.83 * (residual / radius) ** 2 + 0.43 * (deviation / 0.4) ** 2 + 0.12 * (dt - 1)
                    if cost >= 1.0:
                        continue
                    left.append(i)
                    right.append(j)
                    costs.append(cost + 1e-7)
                    err[i, j] = residual, cost, last.frame
                    near_left[i].append((cost, j))
                    near_right[j].append((cost, i))
                left.append(i)
                right.append(len(rows) + i)
                costs.append(1.0)
            for alternatives in near_right.values():
                if len(alternatives) > 1:
                    contacts.update((keys[i], n) for _, i in alternatives)
            matrix = coo_matrix((costs, (left, right)), shape=(len(keys), len(rows) + len(keys))).tocsr()
            for i, j in zip(*min_weight_full_bipartite_matching(matrix), strict=True):
                if j >= len(rows):
                    continue
                key = keys[i]
                residual, cost, prior = err[i, j]
                if any(c <= cost + 0.045 and j2 != j for c, j2 in near_left[i]) or any(
                    c <= cost + 0.045 and i2 != i for c, i2 in near_right[j]
                ):
                    ambiguous.add((key, n))
                active[key].append(rows[j])
                edges[key, n] = (prior, residual)
                used.add(j)
        for j, obj in enumerate(rows):
            if j not in used:
                k = len(tracks) + 1
                active[k] = tracks[k] = [obj]
    by_frame = defaultdict(list)
    for k, trace in tracks.items():
        for obs in trace:
            by_frame[obs.frame].append((k, obs))
    # Identity through a close encounter can be underdetermined, even if a
    # unique lowest-cost path exists. Keep this separate from measured gaps.
    for t, entries in by_frame.items():
        if check is not None:
            check()
        if len(entries) < 2:
            continue
        points = cKDTree([o.xy for k, o in entries])
        for i, (k, r) in enumerate(entries):
            for j in points.query_ball_point(r.xy, r.diameter):
                key, other = entries[j]
                if (
                    i != j
                    and r.diameter >= other.diameter
                    and hypot(r.x - other.x, r.y - other.y) < 0.48 * (r.diameter + other.diameter)
                ):
                    contacts.update(((k, t), (key, t)))
    return Motion(
        {k: {o.frame: o for o in v} for k, v in tracks.items()},
        drift,
        support,
        edges,
        ambiguous,
        contacts,
        moving,
        dict(by_frame),
    )


def reverse_disagreements(frames, motion, options=Parameters(), *, check=None):
    """Find measurements whose incident one-to-one links depend on time direction.

    Use original observation order within each frame, not the label, as the
    correspondence between the two passes. A split may be ambiguous too.
    Disagreements are review flags and do not splice tracks or invent points.
    """
    if not frames:
        return set()
    rev_frames = {-n: [replace(o, frame=-n) for o in rows] for n, rows in reversed(frames.items())}
    reverse = associate(rev_frames, options, moving=motion.velocity, check=check)
    ids = {}
    for n, rows in frames.items():
        for i, o in enumerate(rows):
            ids[id(o)] = ids[id(rev_frames[-n][i])] = (n, i)

    def links(m, direction):
        out = set()
        for (k, t), (previous, _) in m.edges.items():
            tr = m.tracks[k]
            a, b = ids[id(tr[previous])], ids[id(tr[t])]
            out.add((a, b) if direction > 0 else (b, a))
        return out

    affected = {idx for edge in links(motion, 1) ^ links(reverse, -1) for idx in edge}
    return {(k, t) for k, tr in motion.tracks.items() for t, o in tr.items() if ids[id(o)] in affected}
