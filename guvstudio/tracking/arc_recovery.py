"""Second opinion for gaps missed by the pixel-template matcher.

Only two verified global detections of the same ID can open a request. A
bounded search is allowed in exposed arcs near a contact, never inside a
competing core. The locator is the only channel read. No fragment merging,
new identity, end extrapolation, or recursive use of results happens here.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import cv2
import numpy as np

from guvstudio.tracking.arc_evidence import compare, fit
from guvstudio.tracking.bracket_recovery import _anchor, _global_times, _validated_relinks
from guvstudio.tracking.open_recovery import _Index
from guvstudio.tracking.scale_tracking import _xy


VERSION = 2
# The 13th missing exposure is beyond all ordinary fragment-relink levels.
SHORT_LIMIT = 12


def limits(settings):
    """Use the same user gates as fragment association with physical safety caps."""
    return (
        min(0.90, settings.get("max_shift", 0.60)),
        min(0.25, settings.get("max_size_change", 0.25)),
        max(0.70, settings.get("min_similarity", 0.75)),
    )


# Values preserve the ordinary clear / touching / blocked states. Internal
# comparisons also distinguish an isolated punctum on a much larger rim.
_CLEAR, _TOUCH, _SPOT, _BLOCKED = range(4)


def _neighbors(index, point, r, skip=None):
    level = _CLEAR
    for j in index.tree.query_ball_point(point, 1.10 * (r + index.maximum) + 1):
        if j == skip:
            continue
        distance = np.linalg.norm(point - index.xy[j])
        other = index.r[j]
        if other < 0.28 * r and distance + other < 0.90 * r:
            continue
        if distance < max(1.05 * max(r, other), 0.73 * (r + other)):
            # A speck on a large ring is not a competing center of the same
            # scale. It requires the stricter contact check on the real rim.
            if other < 0.23 * r:
                level = _SPOT
                continue
            return _BLOCKED
        if distance < 0.94 * (r + other) + 1:
            level = max(level, _TOUCH)
    return level


def contact(index, point, r, skip=None):
    """Conservative three-state check for callers without a punctum audit."""
    return min(2, _neighbors(index, point, r, skip))


def _check(target, left, right, fraction, correction, touch, gap, minimum):
    """Return evidence or an explicit first failure. No comparison of absolute signals."""
    ref = (1 - fraction) * left.center + fraction * right.center + correction
    size = (1 - fraction) * left.radius + fraction * right.radius
    residual = float(np.linalg.norm(target.center - ref))
    change = abs(target.radius / size - 1)
    if residual > (0.16 if touch else 0.22) * size or change > (0.075 if touch else 0.09):
        return None, "motion"
    if touch and (target.coverage < 0.65 or target.longest > 10):
        return None, "contact_arc"
    if gap > SHORT_LIMIT and (
        residual > 0.13 * size or change > 0.07 or target.coverage < 0.68
        or min(left.coverage, right.coverage) < 0.60
    ):
        return None, "stationary"
    a, b = compare(target, left), compare(target, right)
    if min(a[0], b[0]) < max(0.78 if touch else 0.70, minimum) or min(a[1], b[1]) < 0.60 or min(a[2], b[2]) < 7:
        return None, "profile"
    near, far = max(a[3], b[3]), min(a[3], b[3])
    # Different circular objects often share a radial profile. Require texture
    # or neighborhood evidence left after the shared circle has been removed.
    strict = touch or gap > 2
    if far < (0.27 if strict else 0.15) or near < (0.55 if strict else 0.43):
        return None, "context"
    context_a, context_b = [
        float((target.surroundings * end.surroundings).sum()) for end in (left, right)
    ]
    reference = float((left.surroundings * right.surroundings).sum())
    # Compare nearby structure independently of the center. Where the two
    # endpoints agree strongly, require similarly good evidence in the gap.
    if min(context_a, context_b) < 0.04 or (context_a + context_b) / 2 < max(0.25, reference - 0.22):
        return None, "surroundings"
    if gap > SHORT_LIMIT and (
        min(context_a, context_b) < 0.20 or (context_a + context_b) / 2 < 0.35
        or min(a[0], b[0]) < 0.80
    ):
        return None, "stationary"
    return dict(
        leftSurroundings=context_a, rightSurroundings=context_b, endpointSurroundings=reference,
        centerResidualPx=residual, radiusResidual=float(change), gradientPolarity=-1,
        edgeSupport=target.coverage, leftEdgeSupport=left.coverage, rightEdgeSupport=right.coverage,
        leftRimSimilarity=a[0], rightRimSimilarity=b[0],
        leftContext=a[3], rightContext=b[3], agreeingSectors=min(a[2], b[2]),
        largestBlindArcDeg=5 * target.longest, peripheralContact=bool(touch),
        templateRefined=False, arcVersion=VERSION,
    ), None


def _measurement(target, search, a, b, left, right, evidence, version):
    scale, unit = search.scale, search.unit
    pos = (target.center + 0.5) / scale - 0.5
    p, q = [(_xy(o) + 0.5) * scale - 0.5 for o in (left, right)]
    evidence.update(
        method="bracketed_native_edges", ringGapVersion=version,
        anchorFrame=search.times[a] + 1, anchorCandidate=left["_review_index"] + 1,
        anchorX=float(p[0]), anchorY=float(p[1]),
        rightAnchorFrame=search.times[b] + 1, rightAnchorCandidate=right["_review_index"] + 1,
        rightAnchorX=float(q[0]), rightAnchorY=float(q[1]),
    )
    area = cv2.contourArea(target.outline)
    r = float(np.sqrt(area / np.pi))
    return dict(
        x=float(pos[0]), y=float(pos[1]), r=r / scale, d=2 * r * unit, area=area * unit**2,
        poly=np.float32((target.outline + 0.5) / scale - 0.5),
        quality=100 * min(evidence["leftRimSimilarity"], evidence["rightRimSimilarity"]),
        source="原图局部补找", recovery_evidence=evidence,
    )


@dataclass(slots=True)
class _Gap:
    track: object
    a: int
    b: int
    left: dict
    right: dict
    missing: list
    touch: int = 0


def _batches(groups):
    # Chunk by the number of independent endpoint signatures, not by movie
    # length. Keep the referencing frames in sorted order, including over NAS.
    batch = []
    count = 0
    for a, b in sorted(groups):
        for request in groups[a, b]:
            batch.append(request)
            count += len(request.missing)
            if len(batch) >= 384 or count >= 4096:
                yield batch
                batch = []
                count = 0
    if batch:
        yield batch


def _references(batch, search, cancel, ridge):
    """Load each required endpoint image once within the block."""
    by_time = defaultdict(dict)
    for gap in batch:
        for t, obj in ((gap.a, gap.left), (gap.b, gap.right)):
            by_time[t][id(obj)] = obj
    refs = {}
    for t in sorted(by_time):
        cancel()
        raw = search.raw(t)
        for key, obj in by_time[t].items():
            cancel()
            seed = (_xy(obj) + 0.5) * search.scale - 0.5
            refs[t, key] = fit(raw, seed, obj["r"] * search.scale, ridge=ridge)
    return refs


def _probe(raw, index, scale, u, v, fraction, correction, touch, length, minimum, ridge):
    point = (1 - fraction) * u.center + fraction * v.center + correction
    radius = (1 - fraction) * u.radius + fraction * v.radius
    center = (point + 0.5) / scale - 0.5
    touch = max(touch, _neighbors(index, center, radius / scale))
    if touch == _BLOCKED:
        return None, None, "occupied"
    target = fit(raw, point, radius, ridge=ridge)
    if target is None or not target.supported():
        return None, None, "edge"
    position = (target.center + 0.5) / scale - 0.5
    touch = max(touch, _neighbors(index, position, target.radius / scale))
    if touch == _BLOCKED:
        return None, None, "occupied"
    evidence, reason = _check(target, u, v, fraction, correction, touch, length, minimum)
    if evidence:
        if touch == _SPOT:
            evidence["rimPunctum"] = True
        if ridge:
            evidence["arcRidge"] = True
            evidence["gradientPolarity"] = 0
    return target, evidence, reason


def _attempt(batch, search, frames, offsets, minimum, cancel, progress, failure, accept, tested, *, ridge=False):
    """All three fits in a comparison must use the same physical landmark."""
    refs = _references(batch, search, cancel, ridge)
    tasks = defaultdict(list)
    for gap in batch:
        u = refs[gap.a, id(gap.left)]
        v = refs[gap.b, id(gap.right)]
        if not all(ref is not None and ref.supported(reference=True) for ref in (u, v)):
            failure(gap, gap.missing, "anchor_edge")
        elif min(u.radius, v.radius) < 0.82 * max(u.radius, v.radius):
            failure(gap, gap.missing, "anchor_size")
        else:
            for t in gap.missing:
                tasks[t].append((gap, u, v))
    for t in sorted(tasks):
        cancel()
        if frames[t].get("reg") is None:
            for gap, u, v in tasks[t]:
                failure(gap, (t,), "missing_frame")
            continue
        if progress:
            progress(search.times[t] + 1)
        raw = search.raw(t)
        index = search.index(t)
        for gap, u, v in tasks[t]:
            cancel()
            a, b = gap.a, gap.b
            fraction = (t - a) / (b - a)
            correction = search.scale * (offsets[t] - (1 - fraction) * offsets[a] - fraction * offsets[b])
            tested.add((gap.track.number, t))
            target, evidence, reason = _probe(
                raw, index, search.scale, u, v, fraction, correction, gap.touch, b - a - 1, minimum, ridge
            )
            if reason:
                failure(gap, (t,), reason)
            else:
                accept(gap, t, target, evidence)


def supplement(frames, plan, tracks, search, pending, drifts, audit, cancel, progress, *, diagnostics=None):
    """Add measured candidates to the existing symmetric conflict check."""
    limit = audit["searchMaxGap"]
    shift, size_change, similarity = limits(plan["relinkSettings"])
    times, scale = search.times, search.scale
    report = dict(
        version=VERSION, limits=[shift, size_change, similarity], missing=0, tested=0,
        proposed=0, added=0, adjacent=0, multiFrame=0, maxGap=limit, extended=0, shorterReserved=0,
        ridgeRetried=0, ridgeAdded=0, spotAdded=0, longAdded=0, longUnsupported=0, separated=0,
    )
    audit["arcs"] = report
    if getattr(plan["source"], "brightfield", None) == plan["locator"]:
        report["disabled"] = "brightfield"
        return
    relinks = _validated_relinks(plan)
    offsets = np.asarray(drifts) if drifts is not None else np.zeros((len(times), 2))
    if offsets.shape != (len(times), 2) or not np.isfinite(offsets).all():
        offsets = np.zeros((len(times), 2))
    existing = {t: _Index([obj for _, _, _, obj in row]) for t, row in pending.items() if row}
    used = {(tr.number, t) for t, row in pending.items() for tr, _, _, _ in row}
    failures = Counter()
    jobs = defaultdict(list)
    observer = plan.get("_gap_observer")

    def reject(gap, wanted, why):
        failures[why] += len(wanted)
        if diagnostics is not None:
            diagnostics.record(gap, wanted, why)
        if observer:
            observer(gap, wanted, why)

    for tr in tracks:
        cancel()
        if tr.tentative:
            continue
        seq = _global_times(tr)
        for a, b in zip(seq, seq[1:]):
            if b == a + 1:
                continue
            wanted = [t for t in range(a + 1, b) if t not in tr.hits and (tr.number, t) not in used]
            if not wanted:
                continue
            left, right = tr.hits[a], tr.hits[b]
            gap = _Gap(tr, a, b, left, right, wanted)
            report["missing"] += len(wanted)
            if b - a - 1 > limit:
                reject(gap, wanted, "gap_limit")
                continue
            if any(times[t] - times[a] != t - a for t in range(a + 1, b + 1)):
                reject(gap, wanted, "timeline")
                continue
            if not all(_anchor(o, tr, relinks) and frames[t].get("reg") is not None
                       for t, o in ((a, left), (b, right))):
                reject(gap, wanted, "unverified")
                continue
            if b - a - 1 > audit["maxGap"] and any("original_open_number" in o for o in (left, right)):
                reject(gap, wanted, "joined_endpoint")
                continue
            r = min(left["r"], right["r"])
            if r * scale < 8:
                reject(gap, wanted, "small")
                continue
            if 1 - r / max(left["r"], right["r"]) > size_change:
                reject(gap, wanted, "size")
                continue
            movement = np.linalg.norm(_xy(right) - _xy(left) - (offsets[b] - offsets[a]))
            if b - a - 1 > SHORT_LIMIT and (
                movement > 0.30 * r or r * scale < 12 or r < 0.85 * max(left["r"], right["r"])
            ):
                reject(gap, wanted, "stationary")
                continue
            if movement > shift * r:
                reject(gap, wanted, "shift")
                continue
            jobs[a, b].append(gap)

    def accept(gap, t, target, evidence):
        if gap.b - gap.a - 1 > audit["maxGap"]:
            evidence["extendedSameId"] = True
        if gap.b - gap.a - 1 > SHORT_LIMIT:
            evidence["longStationary"] = True
        obj = _measurement(target, search, gap.a, gap.b, gap.left, gap.right, evidence, audit["version"])
        if t in existing and existing[t].occupied(_xy(obj), obj["r"]):
            reject(gap, (t,), "occupied")
            return
        pending[t].append((gap.track, gap.a, gap.b, obj))
        report["proposed"] += 1
        if diagnostics is not None:
            diagnostics.record(gap, (t,), "offered")
        if observer:
            observer(gap, (t,), "offered")

    def retry_or_reject(gap, wanted, why):
        if (
            why in ("anchor_edge", "edge", "contact_arc", "profile")
            and min(gap.left["r"], gap.right["r"]) * scale >= 12
        ):
            retry = retries.setdefault(id(gap), replace(gap, missing=[]))
            retry.missing.extend(wanted)
            for t in wanted:
                first_reason[gap.track.number, t] = why
        else:
            reject(gap, wanted, why)

    def final_reject(gap, wanted, why):
        # Each missing frame must contribute exactly one terminal result.
        for t in wanted:
            reject(gap, (t,), first_reason[gap.track.number, t])

    for batch in _batches(jobs):
        retries, first_reason, tested = {}, {}, set()
        initial = []
        for gap in batch:
            cancel()
            gap.touch = max(
                _neighbors(search.index(t), _xy(o), o["r"], o["_review_index"])
                for t, o in ((gap.a, gap.left), (gap.b, gap.right))
            )
            if gap.touch == _BLOCKED:
                reject(gap, gap.missing, "anchor_conflict")
                continue
            initial.append(gap)
        _attempt(initial, search, frames, offsets, similarity, cancel, progress, retry_or_reject, accept, tested)
        if retries:
            report["ridgeRetried"] += len(first_reason)
            _attempt(list(retries.values()), search, frames, offsets, similarity, cancel, progress,
                     final_reject, accept, tested, ridge=True)
        report["tested"] += len(tested)
    report["rejected"] = dict(failures)
