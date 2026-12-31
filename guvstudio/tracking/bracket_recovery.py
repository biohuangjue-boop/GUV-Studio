"""Measure one missing exposure independently from the two adjacent global observations."""

from collections import Counter, defaultdict
from functools import lru_cache

import numpy as np

from guvstudio.selection.shape_quality import assess_frame
from guvstudio.tracking.open_recovery import _exclude_background, _Index, measure_missing
from guvstudio.tracking.scale_tracking import _xy


def _independent(obj):
    # Only detector rows can anchor recovery, including after using an alternate fit.
    return (
        obj.get("_review_index", -1) >= 0
        and "recovery_evidence" not in obj
        and "original_open_number" not in obj
        and obj.get("open_status") not in ("ambiguous", "relink")
    )


def _validated_relinks(plan):
    """Only an accepted, unique, recorded mapping may certify an original detector row."""
    by_fragment = defaultdict(list)
    for p in plan.get("relinkAudit", {}).get("proposals", ()):
        if p.get("accepted"):
            by_fragment[p["fragment"]].append(p.get("savedTarget", p["old"]))
    return {(fragment, targets[0]) for fragment, targets in by_fragment.items() if len(targets) == 1}


def _global_times(owner):
    # Earlier one-sided local recovery can occupy some of a gap. Keep those
    # observations, but never let them replace the two independent endpoints.
    return sorted(t for t, obj in owner.hits.items() if "recovery_evidence" not in obj)


def _anchor(obj, owner, relinks):
    return _independent(obj) or (
        obj.get("open_status") == "relink"
        and obj.get("_review_index", -1) >= 0
        and "recovery_evidence" not in obj
        and (obj.get("original_open_number"), owner.number) in relinks
    )


def _clear(raw, obj, scale, unit):
    """Apply the standard shape screen in a native-resolution crop."""
    center = (_xy(obj) + 0.5) * scale - 0.5
    radius = obj["r"] * scale
    pad = int(np.ceil(2.1 * radius)) + 2
    x, y = np.maximum(0, np.rint(center).astype(int) - pad)
    right, bottom = np.minimum(raw.shape[::-1], np.rint(center).astype(int) + pad + 1)
    crop = raw[y:bottom, x:right]
    local = dict(x=center[0] - x, y=center[1] - y, r=radius)
    if "recovery_evidence" in obj and obj.get("poly") is not None:
        local["measured_outline"] = ((obj["poly"] + 0.5) * scale - 0.5 - [x, y]).astype("float32")
    from guvstudio.core.geometry import SIDE

    return assess_frame(crop, [local], SIDE, unit)[0]["keep"]


def _requests(frames, plan, tracks, cancel):
    times = plan["times"]
    low, high = plan.get("bracketSizeRange", plan.get("smartSizeRange", (0.0, 0.0)))
    requests = defaultdict(list)
    for tr in tracks:
        cancel()
        if tr.tentative:
            continue
        observed = sorted(tr.hits)
        for a, b in zip(observed, observed[1:]):
            if b != a + 2 or times[b] != times[a] + 2 or times[a + 1] != times[a] + 1:
                continue
            t = a + 1
            if frames[t].get("reg") is None:
                continue
            left, right = tr.hits[a], tr.hits[b]
            if not (_independent(left) and _independent(right)):
                continue
            if any(o["d"] < low or (high and o["d"] > high) for o in (left, right)):
                continue
            r = min(left["r"], right["r"])
            if r <= 0 or r < 0.8 * max(left["r"], right["r"]):
                continue
            if np.linalg.norm(_xy(left) - _xy(right)) > 1.2 * r:
                continue
            requests[t].append((tr, left, right))
    return requests


def _measure(t, left, right, center, raw, scale, unit, membrane):
    if not _clear(raw(t - 1), left, scale, unit) or not _clear(raw(t + 1), right, scale, unit):
        return None
    current = raw(t)
    measured = []
    for ref, obj in ((t - 1, left), (t + 1, right)):
        found = measure_missing(raw(ref), current, obj, center, scale, unit, membrane)
        if found is None:
            return None
        ev = found["recovery_evidence"]
        if min(ev["forwardSimilarity"], ev["reverseSimilarity"]) < 0.86:
            return None
        measured.append(found)
    first, second = measured
    delta = np.linalg.norm(_xy(first) - _xy(second)) * scale
    ratio = min(first["r"], second["r"]) / max(first["r"], second["r"])
    if delta > max(1.5, 0.12 * scale * min(left["r"], right["r"])) or ratio < 0.90:
        return None
    if not _clear(current, first, scale, unit):
        return None
    # Keep one actual measured contour. The arithmetic midpoint only seeded the searches.
    a, b = first["recovery_evidence"], second["recovery_evidence"]
    a.update(
        method="bracketed_native_edges",
        rightForwardSimilarity=b["forwardSimilarity"],
        rightReverseSimilarity=b["reverseSimilarity"],
        rightEdgeSupport=b["edgeSupport"],
        centerDifferencePx=float(delta),
        radiusAgreement=float(ratio),
    )
    return first


def _attach(t, j, obj, owner, plan, channel, possible=()):
    from guvstudio.core.geometry import native_center

    status = "ambiguous" if owner.tentative else "local_recovery"
    kind = "环边双端实测" if obj["recovery_evidence"].get("ringGapVersion") else "双端实测"
    if obj["recovery_evidence"].get("arcVersion"):
        evidence = obj["recovery_evidence"]
        kind = "分区圆弧双端实测"
        for key, label in (
            ("arcRidge", "亮膜定位"), ("rimPunctum", "膜边有小亮点"),
            ("separatorLines", "邻球分界已核对"), ("longStationary", "长缺口补测"),
        ):
            if evidence.get(key):
                kind += " · " + label
    hit = dict(obj, source=channel + " · 原图局部补找（" + kind + "）", open_status=status)
    if possible:
        hit["open_possible_numbers"] = possible
    owner.hits[t] = hit
    owner.last = max(owner.last, t)
    counts = plan["open_frame_counts"][t]
    for key in ("localRecovered", "bracketRecovered", "observed", "candidates"):
        counts[key] = counts.get(key, 0) + 1
    if owner.tentative:
        counts["provisional"] += 1
    x, y = native_center(obj, plan["size"])
    plan["open_events"].append(
        dict(
            t=t,
            sourceFrame=plan["times"][t] + 1,
            number=owner.number,
            event=status,
            candidate=j + 1,
            x=float(x),
            y=float(y),
            diameter=float(obj["d"]),
            possibleNumbers=list(possible),
            gap=0,
            recoveryEvidence=dict(obj["recovery_evidence"]),
        )
    )


def _continuity(plan, changed, channel):
    for e in plan["open_events"]:
        tr = changed.get((e["number"], e["t"]))
        if tr is None or e["event"] not in ("reappear", "relink") or not e.get("gap"):
            continue
        # A partially measured interval remains a reappearance. Preserve
        # the original missing count for auditing and report the remainder.
        remaining = sum(t not in tr.hits for t in range(e["t"] - e["gap"], e["t"]))
        if remaining:
            e.update(gapBeforeRecovery=e["gap"], gap=remaining)
            continue
        if e["event"] == "relink":
            e.update(gapBeforeRecovery=e["gap"], gap=0)
            plan["open_frame_counts"][e["t"]]["reappeared"] -= 1
            continue
        e.update(event="local_continuity", gap=0)
        tr.hits[e["t"]] = dict(
            tr.hits[e["t"]], open_status="linked", source=channel + "逐帧实测 · 原图补找后连续观测"
        )
        plan["open_frame_counts"][e["t"]]["reappeared"] -= 1
    plan["open_events"].sort(key=lambda e: (e["t"], e["candidate"]))


def add_bracketed(frames, plan, tracks, channel, cancel, progress=None):
    """Append certified measurements once to the shared physical pool and primary tracks."""
    from guvstudio.core.geometry import SIDE
    from guvstudio.imaging.sources import spatial_scale

    times = plan["times"]
    scale = plan["size"] / SIDE
    src = plan["source"]
    unit = spatial_scale(src)
    audit = dict(version=1, considered=0, measured=0, added=0, competing=0)
    plan["localRecovery"]["bracketed"] = audit
    requests = _requests(frames, plan, tracks, cancel)
    changed = {}

    @lru_cache(maxsize=3)
    def raw(t):
        from guvstudio.core.runtime import tracking_plane

        return tracking_plane(plan, t, plan["locator"])

    @lru_cache(maxsize=3)
    def index(t):
        return _Index(frames[t]["objects"])

    for t in sorted(requests):
        cancel()
        if progress:
            progress(times[t] + 1)
        pending = []
        for tr, left, right in requests[t]:
            cancel()
            r = min(left["r"], right["r"])
            expected = (_xy(left) + _xy(right)) * 0.5
            if r * scale < 4.5 or index(t).occupied(expected, r):
                continue
            if any(
                index(q).occupied(_xy(o), o["r"], skip=o["_review_index"])
                for q, o in ((t - 1, left), (t + 1, right))
            ):
                continue
            audit["considered"] += 1
            found = _measure(
                t, left, right, (expected + 0.5) * scale - 0.5, raw, scale, unit, src.membrane is not None
            )
            if found is None or index(t).occupied(_xy(found), found["r"]):
                continue
            a, b = [(_xy(o) + 0.5) * scale - 0.5 for o in (left, right)]
            found["recovery_evidence"].update(
                anchorFrame=times[t - 1] + 1,
                anchorCandidate=left["_review_index"] + 1,
                anchorX=float(a[0]),
                anchorY=float(a[1]),
                rightAnchorFrame=times[t + 1] + 1,
                rightAnchorCandidate=right["_review_index"] + 1,
                rightAnchorX=float(b[0]),
                rightAnchorY=float(b[1]),
            )
            pending.append((tr, found))
        audit["measured"] += len(pending)
        competing = _Index([o for _, o in pending])
        for i, (tr, obj) in enumerate(pending):
            if competing.occupied(_xy(obj), obj["r"], skip=i):
                audit["competing"] += 1
                continue
            pool = frames[t]["objects"]
            j = len(pool)
            obj["_review_index"] = j
            pool.append(obj)
            _exclude_background(frames[t].get("exterior"), obj, scale)
            _attach(t, j, obj, tr, plan, channel)
            changed[tr.number, t + 1] = tr
            audit["added"] += 1
        if pending:
            # Later frames can use an isolated global endpoint next to this newly occupied site.
            index.cache_clear()
    if changed:
        _continuity(plan, changed, channel)
    plan["localRecovery"]["added"] += audit["added"]
    return audit["added"]


def attach_bracketed(rows, tracks, plan, channel, cancel):
    """Replay a shared physical pool. Require both global endpoints to own the same ID."""
    from guvstudio.tracking.open_tracking import Identity
    from guvstudio.tracking.ring_gap import MAX_GAP

    times = plan["times"]
    time_indices = {frame + 1: t for t, frame in enumerate(times)}
    relinks = _validated_relinks(plan)
    by_end = {
        (times[t] + 1, o["_review_index"] + 1): tr
        for tr in tracks
        for t, o in tr.hits.items()
        if _anchor(o, tr, relinks)
    }
    # Offline review can restore retired segment numbers when replaying a looser or tighter fit.
    used_numbers = {tr.number for tr in tracks}
    for proposal in plan.get("relinkAudit", {}).get("proposals", ()):
        used_numbers.update((proposal["fragment"], proposal["old"]))
    next_number = max(used_numbers, default=0) + 1
    changed = {}
    # Snapshot gaps before replay. An alternate fit may already have a global
    # detection in the interval, making reuse of the old evidence unsafe.
    gaps = {
        (tr.number, times[a] + 1, times[b] + 1)
        for tr in tracks
        for seq in [_global_times(tr)]
        for a, b in zip(seq, seq[1:])
        if 2 <= b - a <= MAX_GAP + 1 and times[b] - times[a] == b - a
    }
    for t, row in enumerate(rows):
        cancel()
        claims = []
        for j, obj in row:
            e = obj["recovery_evidence"]
            left = by_end.get((e["anchorFrame"], e["anchorCandidate"]))
            right = by_end.get((e["rightAnchorFrame"], e["rightAnchorCandidate"]))
            owner = (
                left
                if (left is right and left is not None and not left.tentative and t not in left.hits)
                else None
            )
            if owner is not None and e.get("ringGapVersion"):
                if (owner.number, e["anchorFrame"], e["rightAnchorFrame"]) not in gaps:
                    owner = None
            possible = sorted({tr.number for tr in (left, right) if tr is not None})
            claims.append((owner, possible))
        numbers = Counter(tr.number for tr, _ in claims if tr is not None)
        for (j, obj), (owner, possible) in zip(row, claims, strict=True):
            if owner is None or numbers[owner.number] != 1:
                if "trackingStartFrame" in plan:
                    continue
                owner = Identity(next_number, tentative=True, possible=set(possible))
                tracks.append(owner)
                next_number += 1
            else:
                possible = []
                right = obj["recovery_evidence"]["rightAnchorFrame"]
                changed[owner.number, time_indices[right]] = owner
            _attach(t, j, obj, owner, plan, channel, possible)
    if changed or any(rows):
        _continuity(plan, changed, channel)
