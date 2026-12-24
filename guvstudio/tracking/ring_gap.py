"""Recover short stationary gaps from independently visible native rims.

This pass runs after association. It cannot assign an existing detection to
another identity or use a recovered frame as the endpoint of another gap.
"""

from collections import defaultdict
from functools import lru_cache

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.segmentation.edge_circle import DIRECTIONS
from guvstudio.tracking.bracket_recovery import _attach, _continuity, _independent
from guvstudio.tracking.open_recovery import _exclude_background, _Index
from guvstudio.tracking.scale_tracking import _observed_edge, _xy

VERSION = 1


def gap_limit(settings):
    return min(2, settings.get("max_gap", 0)) if settings.get("enabled") else 0


def enabled(plan, options):
    return (
        "localRecovery" in plan
        and "relinkSettings" in plan
        and getattr(options, "local_tracking", False)
        and getattr(options, "candidate_mode", None) != "free_outline"
        and gap_limit(plan["relinkSettings"]) > 0
    )


def _blocked(index, point, r, skip=None):
    # Do not mistake a small, fully enclosed bright punctum for the outer rim.
    # A large inner ring, any comparable neighbor or a crossing core still vetoes.
    for i in index.tree.query_ball_point(point, 0.85 * (r + index.maximum) + 1):
        if i == skip:
            continue
        d = np.linalg.norm(point - index.xy[i])
        other = index.r[i]
        if other < 0.30 * r and d + other < 0.90 * r:
            continue
        if d < 0.85 * (r + other) + 1:
            return True
    return False


def _rim(raw, seed, radius, membrane, sign=None):
    # Suppress independent photon noise on sparse fluorescence rings.
    sigma = max(0.85, min(2.75, 0.07 * radius)) if membrane else 0
    edge = _observed_edge(raw, seed, radius, sign, blur_sigma=sigma)
    if edge is None:
        return None
    center, r, poly, polarity, support = edge
    if (
        support < 0.84
        or np.linalg.norm(center - seed) > max(1.5, 0.16 * radius)
        or abs(r / radius - 1) > 0.15
    ):
        return None
    # Compare the membrane neighborhood, not a whole disk dominated by
    # changing lumen brightness. Each signature uses its own measured rim.
    grid = center + (r * np.linspace(0.78, 1.22, 17)[:, None, None]) * DIRECTIONS
    samples = cv2.remap(raw, grid.astype("float32"), None, cv2.INTER_LINEAR).astype("float32")
    patch = cv2.GaussianBlur(samples, (3, 3), 0.8)
    if membrane:
        patch = cv2.GaussianBlur(patch, (13, 3), 3.0)
    patch -= patch.mean()
    length = np.linalg.norm(patch)
    if length <= 0:
        return None
    return center, r, poly, polarity, support, patch / length


def _measure(t, a, b, left, right, raw, index, scale, unit, times, membrane):
    # A predicted center and size are search hints only, never measurements.
    fraction = (t - a) / (b - a)
    p = (_xy(left) + 0.5) * scale - 0.5
    q = (_xy(right) + 0.5) * scale - 0.5
    seed = p + (q - p) * fraction
    radius = (left["r"] * (1 - fraction) + right["r"] * fraction) * scale
    if _blocked(index(t), (seed + 0.5) / scale - 0.5, radius / scale):
        return None
    target = _rim(raw(t), seed, radius, membrane)
    if target is None:
        return None
    center, r, poly, sign, support, signature = target
    pos = (center + 0.5) / scale - 0.5
    if _blocked(index(t), pos, r / scale):
        return None
    similarities, supports = [], []
    for ref, obj, xy in ((a, left, p), (b, right, q)):
        endpoint = _rim(raw(ref), xy, obj["r"] * scale, membrane, sign)
        if endpoint is None:
            return None
        origin, size, _, _, coverage, pattern = endpoint
        similarity = float(np.clip(np.sum(pattern * signature), 0, 1))
        if (
            abs(r / size - 1) > 0.11
            or np.linalg.norm(center - origin) > max(2.0, 0.22 * size)
            or similarity < 0.75
        ):
            return None
        similarities.append(similarity)
        supports.append(coverage)
    return dict(
        x=float(pos[0]),
        y=float(pos[1]),
        r=float(r / scale),
        d=float(2 * r * unit),
        area=float(cv2.contourArea(poly) * unit**2),
        poly=((poly + 0.5) / scale - 0.5).astype("float32"),
        quality=100 * min(similarities),
        source="原图局部补找",
        recovery_evidence=dict(
            method="bracketed_native_edges",
            ringGapVersion=VERSION,
            gradientPolarity=int(sign),
            edgeSupport=support,
            leftRimSimilarity=similarities[0],
            rightRimSimilarity=similarities[1],
            leftEdgeSupport=supports[0],
            rightEdgeSupport=supports[1],
            anchorFrame=times[a] + 1,
            anchorCandidate=left["_review_index"] + 1,
            anchorX=float(p[0]),
            anchorY=float(p[1]),
            rightAnchorFrame=times[b] + 1,
            rightAnchorCandidate=right["_review_index"] + 1,
            rightAnchorX=float(q[0]),
            rightAnchorY=float(q[1]),
        ),
    )


def add_ring_gaps(frames, plan, tracks, channel, cancel, progress=None):
    """Add one or two complete exposures only if the entire gap passes."""
    from guvstudio.core.runtime import tracking_plane
    from guvstudio.imaging.sources import spatial_scale

    limit = gap_limit(plan["relinkSettings"])
    times = plan["times"]
    audit = dict(version=VERSION, maxGap=limit, considered=0, measured=0, competing=0, added=0)
    plan["localRecovery"]["ringGap"] = audit
    if not limit or len(times) < 3:
        return 0
    scale = plan["size"] / SIDE
    unit = spatial_scale(plan["source"])
    membrane = plan["source"].membrane == plan["locator"]

    @lru_cache(maxsize=4)
    def raw(t):
        return tracking_plane(plan, t, plan["locator"])

    @lru_cache(maxsize=4)
    def index(t):
        return _Index(frames[t]["objects"])

    requests = defaultdict(list)
    for tr in tracks:
        cancel()
        if tr.tentative:
            continue
        observed = sorted(tr.hits)
        for a, b in zip(observed, observed[1:]):
            if not 1 <= b - a - 1 <= limit:
                continue
            if any(times[t] != times[a] + t - a or frames[t].get("reg") is None for t in range(a, b + 1)):
                continue
            left, right = tr.hits[a], tr.hits[b]
            if not (_independent(left) and _independent(right)):
                continue
            r = min(left["r"], right["r"])
            if r * scale < 7 or r < 0.83 * max(left["r"], right["r"]):
                continue
            if np.linalg.norm(_xy(left) - _xy(right)) > 0.32 * r:
                continue
            requests[a].append((tr, b, left, right))

    proposals = []
    competing = defaultdict(list)
    for a in sorted(requests):
        cancel()
        if progress:
            progress(times[a + 1] + 1)
        for tr, b, left, right in requests[a]:
            cancel()
            if any(
                _blocked(index(t), _xy(o), o["r"], o["_review_index"]) for t, o in ((a, left), (b, right))
            ):
                continue
            audit["considered"] += b - a - 1
            group = {}
            for t in range(a + 1, b):
                obj = _measure(t, a, b, left, right, raw, index, scale, unit, times, membrane)
                if obj is None:
                    break
                if (
                    group
                    and group[t - 1]["recovery_evidence"]["gradientPolarity"]
                    != obj["recovery_evidence"]["gradientPolarity"]
                ):
                    break
                group[t] = obj
            else:
                for t, obj in group.items():
                    competing[t].append((len(proposals), obj))
                audit["measured"] += len(group)
                proposals.append((tr, b, group))

    # Veto both complete gaps when they claim the same site, regardless of
    # processing order. Never assemble a two-frame gap from partial evidence.
    blocked = set()
    for row in competing.values():
        cancel()
        if len(row) < 2:
            continue
        neighbors = _Index([obj for _, obj in row])
        for j, (i, obj) in enumerate(row):
            if neighbors.occupied(_xy(obj), obj["r"], skip=j):
                blocked.add(i)
    changed = {}
    for i, (tr, b, group) in enumerate(proposals):
        cancel()
        if i in blocked:
            audit["competing"] += len(group)
            continue
        for t, obj in group.items():
            pool = frames[t]["objects"]
            j = len(pool)
            obj["_review_index"] = j
            pool.append(obj)
            _exclude_background(frames[t].get("exterior"), obj, scale)
            _attach(t, j, obj, tr, plan, channel)
            audit["added"] += 1
        changed[tr.number, b] = tr
    if changed:
        _continuity(plan, changed, channel)
    plan["localRecovery"]["added"] += audit["added"]
    return audit["added"]
