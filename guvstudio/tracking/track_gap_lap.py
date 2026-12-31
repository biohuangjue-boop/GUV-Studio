"""Second-stage, one-to-one segment assignment from native-pixel evidence."""

from collections import Counter, defaultdict
from tempfile import SpooledTemporaryFile

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree

from guvstudio.tracking import track_relink as prev

LABELS = {
    **prev.BLOCKED,
    "unresolved_feature": "两端都看不清独立的膜环，保留原编号或待定状态",
    "interleaved": "片段跨越同一原编号的多个观测区间",
    "outside_envelope": "位置、尺寸或原图相似度超出可调范围",
    "near_tie": "全局替代方案代价接近",
    "assignment_rival": "同一端点的一对一分配指向另一条轨迹",
    "unmatched": "端点保持分离的代价更低",
    "dense_component": "局部有过多相互竞争的片段",
    "unsafe_chain": "连续接回会形成环或同帧编号冲突",
    "reserved_endpoint": "此端点已由原有唯一且经原图认证的连接占用",
    "unverified_window": "断点前后原图未能持续确认同一条清晰边界",
}
UNMATCHED = 650
MARGIN = 65
MAX_COMPONENT = 48
DUMMY = np.ones(1, dtype=np.float32)


def _adjacent(track, t, direction, times):
    other = t + direction
    return other in track.hits and abs(times[other] - times[t]) == 1


def sources(tracks, times, drifts, check):
    """Index both terminal ends spatially; independent new IDs can persist arbitrarily long."""
    candidates = {tr.number: set(tr.possible) for tr in tracks if tr.tentative and tr.possible}
    prior = {n: set(values) for n, values in candidates.items()}
    ended = defaultdict(list)
    for tr in tracks:
        if tr.tentative or len(tr.hits) < 2:
            continue
        t = max(tr.hits)
        o = tr.hits[t]
        if o["r"] > 0:
            ended[t].append(
                (tr.number, prev._xy(o) - drifts[t], o["r"], len(tr.hits) >= 3, _adjacent(tr, t, -1, times))
            )
    trees = {t: (cKDTree([item[1] for item in rows]), rows) for t, rows in ended.items()}
    for tr in tracks:
        if tr.tentative or len(tr.hits) < 2:
            continue
        b = min(tr.hits)
        if b == 0:
            continue
        old_fragment = len(tr.hits) <= 8
        repeated = _adjacent(tr, b, 1, times)
        if not old_fragment and not repeated:
            continue
        check()
        o = tr.hits[b]
        r = o["r"]
        xy = prev._xy(o) - drifts[b]
        for a in range(b - 1, -1, -1):
            if times[b] - times[a] - 1 > 12:
                break
            if a not in trees:
                continue
            tree, rows = trees[a]
            for i in tree.query_ball_point(xy, 1.5 * r):
                n, pos, other, old_source, adjacent = rows[i]
                small = min(r, other)
                if small >= 0.2 * max(r, other) and np.linalg.norm(xy - pos) <= 1.5 * small:
                    if old_fragment and old_source:
                        prior.setdefault(tr.number, set()).add(n)
                    if (old_fragment and old_source) or (repeated and adjacent):
                        candidates.setdefault(tr.number, set()).add(n)
    return candidates, prior


def _key(track, t):
    o = track.hits[t]
    return t, float(o["x"]), float(o["y"]), float(o["r"])


def _pairs(owner, frag, times, edges, independent):
    joins = [(_key(owner, a), _key(frag, b)) for a, b in edges]
    internal = []
    seq = sorted(frag.hits)
    for a, b in zip(seq, seq[1:]):
        if times[b] > times[a] + 1:
            internal.append((_key(frag, a), _key(frag, b)))
    if independent:
        # New definite identities must have local repeated image support on both sides.
        a, b = edges[0]
        internal.extend([(_key(owner, a - 1), _key(owner, a)), (_key(frag, b), _key(frag, b + 1))])
    return joins, internal


def _inspect(proposals, requests, sample, check):
    """Process requested patches frame by frame. Spill feature vectors at 24 MiB."""
    dimension = int(prev.DISK.sum())
    keys = {key for pairs, internal in requests.values() for pair in pairs + internal for key in pair}
    offsets = {}
    with SpooledTemporaryFile(max_size=24 * 1024 * 1024, mode="w+b") as buf:
        for key in sorted(keys):
            check()
            vec, edge = sample(*key)
            if vec is None:
                offsets[key] = (-1, False, None)
                continue
            if vec.shape != (dimension,):
                raise ValueError("定位通道的原图特征维数异常")
            offsets[key] = (buf.tell(), edge, vec.dtype)
            buf.write(vec.tobytes())
        # Patches can occur in several candidate pairs. Cache scalar results without holding images.
        cache = {}

        def compare(pair):
            if pair in cache:
                return cache[pair]
            (a, ea, da), (b, eb, db) = (offsets[k] for k in pair)
            if a < 0 or b < 0:
                result = None, "missing_image"
            else:
                buf.seek(a)
                va = np.frombuffer(buf.read(da.itemsize * dimension), dtype=da)
                buf.seek(b)
                vb = np.frombuffer(buf.read(db.itemsize * dimension), dtype=db)
                result = float(np.clip(va @ vb, -1.0, 1.0)), None if ea and eb else "unclear_boundary"
            cache[pair] = result
            return result

        for i, (joins, internal) in requests.items():
            check()
            p = proposals[i]
            checks = [compare(pair) for pair in joins]
            if all(value is not None for value, _ in checks):
                p["similarity"] = min(value for value, _ in checks)
            reason = next((issue for _, issue in checks if issue), None)
            for pair in internal:
                value, issue = compare(pair)
                if issue or value < 0.40:
                    reason = reason or issue or "trajectory_conflict"
                    break
            if not reason and p["similarity"] < 0.4:
                reason = "outside_envelope"
            p["blocked"] = reason
    return len(keys)


def _slot(owner, frag):
    first = min(frag.hits)
    last = max(frag.hits)
    if any(first < t < last for t in owner.hits):
        return None
    return (
        owner.number,
        max((t for t in owner.hits if t < first), default=-1),
        min((t for t in owner.hits if t > last), default=-1),
    )


def _cost(p):
    # Fixed physical search limits, independent of the four display/export sliders.
    value = (
        0.45 * (p["shift"] / 1.5) ** 2
        + 0.20 * (p["sizeChange"] / 0.8) ** 2
        + 0.30 * (1 - p["similarity"]) / 0.60
        + 0.05 * p["gap"] / 12
    )
    return int(np.floor(1000 * value + 0.5))


def _components(edges):
    adj = defaultdict(list)
    for i, (slot, fragment) in edges.items():
        adj[slot].append(i)
        adj[fragment].append(i)
    pending = set(edges)
    for start in edges:
        if start not in pending:
            continue
        todo = [start]
        members = []
        while todo:
            i = todo.pop()
            if i not in pending:
                continue
            pending.remove(i)
            members.append(i)
            slot, fragment = edges[i]
            todo.extend(adj.pop(slot, ()))
            todo.extend(adj.pop(fragment, ()))
        yield sorted(members)


def _assign(proposals, edges, check):
    """One private unmatched column per old slot. Exact alternate optimum for each selected edge."""
    counts = Counter()
    for members in _components(edges):
        check()
        slots = sorted({edges[i][0] for i in members})
        fragments = sorted({edges[i][1] for i in members})
        counts["components"] += 1
        if len(slots) + len(fragments) > MAX_COMPONENT:
            for i in members:
                proposals[i]["blocked"] = "dense_component"
            continue
        row = {s: j for j, s in enumerate(slots)}
        col = {f: j for j, f in enumerate(fragments)}
        m = len(row)
        n = len(col)
        matrix = np.full((m, n + m), 1000000, dtype=np.int32)
        matrix[np.arange(m), n + np.arange(m)] = UNMATCHED
        lookup = {}
        for i in members:
            slot, fragment = edges[i]
            pos = (row[slot], col[fragment])
            p = proposals[i]
            matrix[pos] = p["assignmentCost"] = _cost(p)
            lookup[pos] = i
            p["blocked"] = "unmatched" if matrix[pos] >= UNMATCHED else "assignment_rival"
        rr, cc = linear_sum_assignment(matrix)
        optimum = int(matrix[rr, cc].sum())
        for x, y in zip(rr, cc):
            if (x, y) not in lookup:
                continue
            check()
            p = proposals[lookup[x, y]]
            cost = matrix[x, y]
            matrix[x, y] = 1000000
            ar, ac = linear_sum_assignment(matrix)
            margin = int(matrix[ar, ac].sum()) - optimum
            matrix[x, y] = cost
            p["alternativeMargin"] = margin
            p["blocked"] = None if margin >= MARGIN else "near_tie"
    return dict(counts)


def _group_safety(proposals, by_number):
    valid = [p for p in proposals if p["blocked"] is None]
    parent = {p["fragment"]: p["old"] for p in valid}
    for p in valid:
        if p["fragment"] == p["old"]:
            p["blocked"] = "unsafe_chain"
    adjacent = defaultdict(set)
    for child, old in parent.items():
        adjacent[child].add(old)
        adjacent[old].add(child)
    unsafe = set()
    while adjacent:
        queue = [next(iter(adjacent))]
        group = set()
        used = set()
        overlap = False
        while queue:
            n = queue.pop()
            if n in group:
                continue
            group.add(n)
            queue.extend(adjacent.pop(n, ()))
            hits = by_number[n].hits.keys()
            if used.intersection(hits):
                overlap = True
            used.update(hits)
        if overlap or sum(n not in parent for n in group) != 1:
            unsafe.update(group)
    for p in valid:
        if p["fragment"] in unsafe and p.get("certification") != "classic_unique":
            p["blocked"] = "unsafe_chain"


def resolve(audit, settings):
    parent = {p["fragment"]: p["old"] for p in audit["proposals"] if prev.passes(p, settings)}
    targets = {}
    for n in parent:
        path = set()
        t = n
        while t in parent and t not in targets:
            if t in path:
                raise ValueError("接回候选形成编号循环")
            path.add(t)
            t = parent[t]
        root = targets.get(t, t)
        for member in path:
            targets[member] = root
    return targets


def _remap_possible(tracks, events, targets):
    """Keep ambiguity after an ID retires; retain the original candidate numbers for review."""

    def update(row, key, previous):
        old = row.get(key)
        if old and any(n in targets for n in old):
            row[previous] = list(old)
            row[key] = sorted({targets.get(n, n) for n in old})

    for tr in tracks:
        if not tr.tentative:
            continue
        tr.possible = {targets.get(n, n) for n in tr.possible}
        for o in tr.hits.values():
            update(o, "open_possible_numbers", "original_open_possible_numbers")
    for event in events:
        update(event, "possibleNumbers", "beforeRelinkPossibleNumbers")


def reconcile(frames, plan, tracks, drifts, channel, check, *, sample=None):
    settings = plan["relinkSettings"]
    times = plan["times"]
    by_number = {tr.number: tr for tr in tracks}
    for row in plan["open_frame_counts"]:
        row["relinked"] = 0
    props = []
    edges = {}
    requests = {}
    index = prev._indices(tracks)
    owners, classic = sources(tracks, times, drifts, check)
    temporal = plan.get("relinkVersion", 2) >= 3
    extra = set()
    needs_window = set()
    if temporal:
        from guvstudio.tracking.temporal_relink import extra_sources, verify

        extra = extra_sources(tracks, times, drifts, owners, check)
    classic_referenced = set().union(*classic.values()) if classic else set()
    classic_claims = Counter(
        (n, t) for fid, values in classic.items() for n in values for t in by_number[fid].hits
    )
    for fid, candidates in sorted(owners.items()):
        frag = by_number[fid]
        seq = sorted(frag.hits)
        for old in sorted(candidates):
            check()
            owner = by_number.get(old)
            i = len(props)
            signed = -fid if frag.tentative else fid
            p = dict(
                old=int(old),
                fragment=int(fid),
                frames=[times[t] + 1 for t in seq],
                sourceIds=[signed] * len(seq),
                candidateIndices=[frag.hits[t]["_review_index"] for t in seq],
                origin="provisional" if frag.tentative else "terminal",
                accepted=False,
                blocked=None,
                gap=None,
                shift=None,
                sizeChange=None,
                similarity=None,
            )
            props.append(p)
            if owner is None or owner.tentative:
                p["blocked"] = "owner_unavailable"
                continue
            if owner.hits.keys() & frag.hits.keys():
                p["blocked"] = "coexistence"
                continue
            classic_unique = (
                classic.get(fid) == {old}
                and fid not in classic_referenced
                and all(classic_claims[old, t] == 1 for t in seq)
            )
            slot = _slot(owner, frag)
            if slot is None and not classic_unique:
                p["blocked"] = "interleaved"
                continue
            reason = prev._evidence(p, owner, frag, times, drifts, index, lambda *args: (DUMMY, True), check)
            p["similarity"] = None
            if not reason and (p["shift"] > 1.5 or p["sizeChange"] > 0.8):
                reason = "outside_envelope"
            p["blocked"] = reason
            if reason:
                continue
            anchors, _ = prev._anchors(owner, frag, times)
            need_history = not classic_unique and not frag.tentative
            if need_history and not (
                _adjacent(owner, anchors[0][0], -1, times) and _adjacent(frag, anchors[0][1], 1, times)
            ):
                if not temporal:
                    p["blocked"] = "insufficient_history"
                    continue
                need_history = False
                needs_window.add(i)
            if (old, fid) in extra:
                needs_window.add(i)
            requests[i] = _pairs(owner, frag, times, anchors, need_history)
            edges[i] = (slot, fid)
            if classic_unique:
                p["certification"] = "classic_unique"
    n_patches = _inspect(props, requests, sample or prev._raw_descriptors(plan), check)
    if temporal:
        for i in needs_window:
            if props[i]["blocked"] is None:
                props[i]["blocked"] = "unverified_window"
        verify(props, edges, by_number, plan, drifts, check)
    reserved = {
        i for i in edges if props[i]["blocked"] is None and props[i].get("certification") == "classic_unique"
    }
    used_fragments = {edges[i][1] for i in reserved}
    used_slots = {edges[i][0] for i in reserved if edges[i][0] is not None}
    graph = {}
    for i, (slot, fid) in edges.items():
        p = props[i]
        if i in reserved or p["blocked"] is not None:
            continue
        if fid in used_fragments or slot in used_slots:
            p["blocked"] = "reserved_endpoint"
            continue
        graph[i] = (slot, fid)
        p["certification"] = "assignment"
    stats = _assign(props, graph, check)
    _group_safety(props, by_number)
    if plan.get("relinkVersion", 2) >= 4:
        from guvstudio.tracking.local_rim_bridge import supplement

        supplement(props, by_number, plan, drifts, index, check)
        _group_safety(props, by_number)
    if plan.get("relinkVersion", 2) >= 5:
        from guvstudio.tracking.weak_link import screen

        screen(props, by_number, plan, check)
    audit = dict(
        version=2,
        algorithm="gap_lap_resolved_v4"
        if plan.get("relinkVersion", 2) >= 5
        else "gap_lap_local_rim_v3"
        if plan.get("relinkVersion", 2) >= 4
        else "gap_lap_temporal_v2"
        if temporal
        else "gap_lap_v1",
        settings=dict(settings),
        proposals=props,
        accepted=0,
        assignment=dict(
            unmatchedCost=UNMATCHED,
            minimumAlternativeMargin=MARGIN,
            maximumComponentVertices=MAX_COMPONENT,
            nativePatches=n_patches,
            **stats,
        ),
    )
    plan["relinkAudit"] = audit
    targets = resolve(audit, settings)
    applied = []
    for p in props:
        p["accepted"] = prev.passes(p, settings)
        p["savedTarget"] = targets.get(p["fragment"], p["sourceIds"][0])
        p["blockedLabel"] = LABELS.get(p["blocked"])
        if p["accepted"]:
            applied.append(dict(p, old=p["savedTarget"]))
    audit["accepted"] = len(applied)
    if not applied:
        return tracks
    retired = prev._apply(applied, by_number, plan, drifts, channel)
    remaining = [tr for tr in tracks if tr.number not in retired]
    _remap_possible(remaining, plan["open_events"], targets)
    return remaining
