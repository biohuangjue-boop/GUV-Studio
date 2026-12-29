"""Add conservative, auditable links to the original open-cohort tracker.

A second pass sees the entire field, including competing and provisional detections.
It may only retire a whole, later fragment. It can never overwrite an observation,
split an existing track, create a measurement or borrow a gap recovery as an anchor.
"""

from collections import Counter
from math import dist, pi
from statistics import median

from guvstudio.core.geometry import SIDE, fixed_guv_id, native_center
from guvstudio.tracking.motion_paths import (
    Observation,
    Parameters,
    associate,
    predict,
    reverse_disagreements,
)
from guvstudio.tracking.track_gap_lap import _remap_possible
from guvstudio.tracking.track_relink import _apply, _raw_descriptors


def _observations(tracks, plan):
    times = plan["times"]
    frames = {int(t + 1): [] for t in times}
    scale = plan["size"] / SIDE
    for tr in tracks:
        for t, hit in tr.hits.items():
            n = int(times[t] + 1)
            x, y = native_center(hit, plan["size"])
            d = 2 * float(hit["r"]) * scale
            frames[n].append(
                Observation(n, tr.number, float(x), float(y), d, pi * (d / 2) ** 2, tr.tentative)
            )
    return frames


def _neighbors(motion, a, b):
    """Reject a rival in the swept corridor even if it has no currently visible successor."""
    for n in range(a.frame + 1, b.frame):
        f = (n - a.frame) / (b.frame - a.frame)
        if n not in motion.drift:
            continue
        here = tuple(
            motion.drift[n][k]
            + (a.xy[k] - motion.drift[a.frame][k]) * (1 - f)
            + (b.xy[k] - motion.drift[b.frame][k]) * f
            for k in (0, 1)
        )
        for _, other in motion.by_frame.get(n, ()):
            if dist(other.xy, here) < 0.45 * (min(a.diameter, b.diameter) + other.diameter):
                return True
    return False


def _check(motion, key, n, prev, before, after, settings, sample, indices, conflicts, plan, check):
    trace = motion.tracks[key]
    a, b = trace[prev], trace[n]
    if before.tentative or (after.tentative and after.possible != {before.number}):
        return "ambiguous_id"
    if (key, n) in conflicts or (key, prev) in conflicts:
        return "direction_disagrees"
    if any((key, t) in motion.contacts or (key, t) in motion.ambiguous for t in (prev, n)):
        return "near_neighbor"
    gap = n - prev - 1
    if gap and (not settings["enabled"] or gap > settings["max_gap"]):
        return "gap"
    ia, ib = indices[prev], indices[n]
    oa, ob = before.hits[ia], after.hits[ib]
    if any(o.get("recovery_evidence") for o in (oa, ob)):
        return "recovery_anchor"
    # A two-sided velocity estimate needs more than a coincident pair. Allow
    # repeated single-frame fragments only inside a coherent moving path.
    left = [o for t, o in trace.items() if prev - 5 <= t <= prev]
    right = [o for t, o in trace.items() if n <= t <= n + 5]
    if len(left) + len(right) < 4 or (gap and min(len(left), len(right)) < 2):
        return "short"
    # Consecutive isolated detections are common in fast flow. A singleton
    # next to missing frames cannot serve as a stepping stone across a gap.
    if len(before.hits) == 1 or len(after.hits) == 1:
        if gap:
            return "isolated"
        if len(before.hits) == 1 and prev > min(trace) and prev - 1 not in trace:
            return "isolated"
        if len(after.hits) == 1 and n < max(trace) and n + 1 not in trace:
            return "isolated"
    if any(
        len(path) > 1 and path[1].label != path[0].label and len(original.hits) > 1
        for path, original in ((left[::-1], before), (right, after))
    ):
        return "inconsistent_path"
    if any((key, x.frame) in conflicts for x in left[-2:] + right[:2]):
        return "unstable_context"
    d = min(a.diameter, b.diameter)
    size = 1 - d / max(a.diameter, b.diameter)
    size_limit = min(0.23, settings["max_size_change"])
    if (
        size > size_limit
        or abs(median(x.diameter for x in left[-3:]) - median(x.diameter for x in right[:3])) > 0.26 * d
    ):
        return "size"
    forward = dist(predict(left, n, motion.drift), b.xy) / d
    backward = dist(predict(right[::-1], prev, motion.drift), a.xy) / d
    errors = [v for v, points in [(forward, left), (backward, right)] if len(points) >= 2]
    # Residuals are in minimum diameters; the UI shift limit uses radii.
    if max(errors) > min(0.30 + 0.025 * gap, settings["max_shift"] / 2) + 0.6 / d:
        return "prediction"
    if _neighbors(motion, a, b):
        return "corridor"
    u, edge_u = sample(ia, oa["x"], oa["y"], oa["r"])
    v, edge_v = sample(ib, ob["x"], ob["y"], ob["r"])
    valid = u is not None and v is not None and edge_u and edge_v
    sim = float(u @ v) if valid else 0
    if sim >= max(0.68, settings["min_similarity"]):
        evidence = dict(method="endpoint", similarity=round(min(1.0, sim), 5), verifiedFrames=[prev, n])
    else:
        from guvstudio.tracking.motion_rim import verify

        evidence = verify(plan, indices, motion, a, b, settings["min_similarity"], check)
        if evidence is None:
            # A detector switching between two nearby radii can lower normalised
            # correlation even on identical images. Compare the same physical
            # area at both ends, requiring a stronger match, without measuring a gap.
            r = (oa["r"] + ob["r"]) / 2
            x, good_a = sample(ia, oa["x"], oa["y"], r)
            y, good_b = sample(ib, ob["x"], ob["y"], r)
            if not good_a or not good_b or x is None or y is None:
                return "rim"
            fixed = float(x @ y)
            if fixed < max(0.90, settings["min_similarity"]):
                return "appearance" if valid else "rim"
            evidence = dict(
                method="fixed_scale", similarity=round(min(1.0, fixed), 5), verifiedFrames=[prev, n]
            )
    return {
        "old": a.label,
        "fragment": b.label,
        "from": prev,
        "to": n,
        "gap": gap,
        "sizeChange": round(size, 5),
        **evidence,
        "residual": round(max(errors), 5),
        "distancePx": round(dist(a.xy, b.xy), 4),
        "supportBefore": len(left),
        "supportAfter": len(right),
        "measurements": len(after.hits),
        "provisional": after.tentative,
    }


def reconnect(tracks, plan, drifts, channel, check):
    """Keep the ordinary detector, gap recovery and one-to-one association intact."""
    from guvstudio.selection.relink_settings import normalize

    settings = normalize(plan.get("relinkSettings"))
    limit = min(6, settings["max_gap"]) if settings["enabled"] else 0
    audit = plan["motionAudit"] = dict(
        version=1, accepted=0, considered=0, links=[], blocked={}, maxMissing=limit
    )
    if len(plan["times"]) < 4 or "trackingStartFrame" in plan:
        audit["skip"] = "fixed" if "trackingStartFrame" in plan else "short"
        return tracks
    if len(tracks) < 2:
        return tracks
    check()
    observations = _observations(tracks, plan)
    options = Parameters(max_missing=limit)
    m = associate(observations, options, check=check)
    check()
    conflicts = reverse_disagreements(observations, m, options, check=check)
    check()
    by_number = {tr.number: tr for tr in tracks}
    indices = {n: i for i, n in enumerate(observations)}
    starts = {tr.number: min(tr.hits) for tr in tracks}
    sample = _raw_descriptors(plan)
    blocked = Counter()
    proposals = []
    for (key, n), (prev, _) in m.edges.items():
        a, b = m.tracks[key][prev], m.tracks[key][n]
        if a.label == b.label:
            continue
        first, second = by_number[a.label], by_number[b.label]
        if first.last != indices[prev] or starts[b.label] != indices[n]:
            continue
        check()
        audit["considered"] += 1
        result = _check(m, key, n, prev, first, second, settings, sample, indices, conflicts, plan, check)
        if isinstance(result, str):
            blocked[result] += 1
        else:
            proposals.append(result)
    audit["blocked"] = dict(blocked)
    if not proposals:
        return tracks
    # Each endpoint participates in at most one edge in each direction. Process
    # chronologically to flatten chains and keep the earliest number throughout.
    targets = {}
    applied = []
    for p in sorted(proposals, key=lambda v: (v["to"], v["old"])):
        target = targets[p["fragment"]] = targets.get(p["old"], p["old"])
        applied.append(dict(p, old=target))
        link = dict(p, target=target)
        for name in ("old", "fragment", "target"):
            link[name] = fixed_guv_id(plan["key"], link[name])
        audit["links"].append(link)
    audit["accepted"] = len(applied)
    retired = _apply(applied, by_number, plan, drifts, channel)
    remaining = [tr for tr in tracks if tr.number not in retired]
    _remap_possible(remaining, plan["open_events"], targets)
    for number, target in targets.items():
        for t, hit in by_number[number].hits.items():
            updated = by_number[target].hits[t]
            updated["source"] = hit["source"].replace("身份待定", "逐帧候选") + " · 漂移追踪接回"
            updated["motion_original"] = number
    for e in plan["open_events"]:
        if e.get("originalNumber") in targets and e["number"] == targets[e["originalNumber"]]:
            e["motionJoin"] = True
    for p in plan.get("relinkAudit", {}).get("proposals", ()):
        previous = p.get("savedTarget")
        if previous is not None and abs(previous) in targets:
            p["beforeMotion"] = previous
            p["savedTarget"] = targets[abs(previous)]
    return remaining
