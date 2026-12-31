"""Rejoin saved measured track fragments using native locator pixels and fixed identity vetoes."""

from bisect import bisect_left
from collections import Counter, defaultdict
from functools import lru_cache

import cv2
import numpy as np
from scipy.spatial import cKDTree

CURRENT_RELINK_VERSION = 5


BLOCKED = dict(
    multiple_owners="原轨迹存在多个可能编号",
    owner_unavailable="原编号没有明确身份",
    coexistence="两个编号在同一帧均有实测",
    competing_claim="多个片段同时主张该帧的同一原编号",
    chain_conflict="此建议需要依赖另一项编号合并",
    neighbor_conflict="邻近实测或相交路径使匹配不唯一",
    missing_image="定位通道缺图、贴边或局部对比不足",
    unclear_boundary="原图没有足够一致的边缘证据",
    insufficient_history="新旧轨迹缺少独立的连续实测支持",
    no_anchor="缺少原编号端点",
    trajectory_conflict="片段内部位置、尺寸或原图证据不连续",
    invalid_geometry="缺少有效圆心或半径",
    fragment_discontinuity="片段内部缺少连续原始帧，不能整段接回",
    outside_search="最近原编号超出可核对的 12 帧缺口",
)


def finalize_indices(audit, order, times):
    """Translate detector indices into actual sorted per-frame output row indices."""
    indices = {
        t + 1: {candidate: i for i, candidate in enumerate(row)} for t, row in zip(times, order, strict=True)
    }
    for p in audit["proposals"]:
        p["observationIndices"] = [
            indices[t][j] for t, j in zip(p["frames"], p["candidateIndices"], strict=True)
        ]
    return audit


def passes(proposal, settings):
    return bool(
        settings["enabled"]
        and proposal.get("blocked") is None
        and proposal["gap"] <= settings["max_gap"]
        and proposal["shift"] <= settings["max_shift"]
        and proposal["sizeChange"] <= settings["max_size_change"]
        and proposal["similarity"] >= settings["min_similarity"]
    )


def _xy(obj):
    return np.array((obj["x"], obj["y"]), dtype=float)


def _anchors(owner, frag, times):
    """Count the nearest missing-frame gap; verify both endpoints within the supported range."""
    previous = sorted(owner.hits)
    groups = defaultdict(list)
    for t in sorted(frag.hits):
        groups[bisect_left(previous, t)].append(t)
    edges = []
    gaps = []
    for index, group in groups.items():
        sides = []
        if index:
            sides.append((previous[index - 1], group[0]))
        if index < len(previous):
            sides.append((previous[index], group[-1]))
        if sides:
            gaps.append(min(abs(times[a] - times[b]) - 1 for a, b in sides))
            edges.extend((a, b) for a, b in sides if abs(times[a] - times[b]) - 1 <= 12)
    return edges, max(gaps, default=None)


GRID = np.linspace(-1.55, 1.55, 35, dtype=np.float32)
GX, GY = np.meshgrid(GRID, GRID)
DISK = GX * GX + GY * GY <= 1.15**2
ANGLES = (np.arange(32) * 2 * np.pi / 32).astype(np.float32)
RADII = np.linspace(0.57, 1.40, 15, dtype=np.float32)
POLAR_X = ((np.cos(ANGLES)[:, None] * RADII + 1.55) * 34 / 3.10).astype(np.float32)
POLAR_Y = ((np.sin(ANGLES)[:, None] * RADII + 1.55) * 34 / 3.10).astype(np.float32)


def _descriptor(image, x, y, radius):
    if image is None or radius < 2.5:
        return None, False
    width = 1.55 * radius
    lx, ly = int(np.floor(x - width)), int(np.floor(y - width))
    hx, hy = int(np.ceil(x + width)) + 1, int(np.ceil(y + width)) + 1
    if lx < 0 or ly < 0 or hx > image.shape[1] or hy > image.shape[0]:
        return None, False
    tile = np.asarray(image[ly:hy, lx:hx], dtype=np.float32)
    patch = cv2.remap(
        tile,
        (x - lx + radius * GX).astype(np.float32),
        (y - ly + radius * GY).astype(np.float32),
        cv2.INTER_LINEAR,
    )
    low, high = np.percentile(patch[DISK], [2, 98])
    if not np.isfinite([low, high]).all() or high <= low:
        return None, False
    norm = np.clip((patch - low) / (high - low), -0.3, 1.3)
    smooth = cv2.GaussianBlur(norm, (3, 3), 0.8)
    # Detect either polarity of a circular edge at a consistent radius across many directions.
    polar = cv2.remap(smooth, POLAR_X, POLAR_Y, cv2.INTER_LINEAR)
    derivative = polar[:, 3:] - polar[:, :-3]
    support = max(float(np.max(np.mean(sign * derivative > 0.08, axis=0))) for sign in (1, -1))
    vector = smooth[DISK].copy()
    vector -= vector.mean()
    length = np.linalg.norm(vector)
    if not np.isfinite(length) or length < 1e-6:
        return None, False
    return vector / length, support >= 0.50


def _raw_descriptors(plan):
    from guvstudio.core.geometry import SIDE
    from guvstudio.core.runtime import tracking_plane

    scale = plan["size"] / SIDE

    @lru_cache(maxsize=2)
    def raw(t):
        channel = plan["locator"]
        if plan["availability"][t].get(channel):
            return None
        try:
            return tracking_plane(plan, t, channel)
        except (OSError, ValueError, KeyError, IndexError):
            return None

    @lru_cache(maxsize=640)
    def sample(t, x, y, r):
        return _descriptor(raw(t), (x + 0.5) * scale - 0.5, (y + 0.5) * scale - 0.5, r * scale)

    return sample


def _indices(tracks):
    by_time = defaultdict(list)
    for tr in tracks:
        for t, o in tr.hits.items():
            by_time[t].append((tr.number, o))

    @lru_cache(maxsize=32)
    def get(t):
        rows = by_time[t]
        xy = np.array([_xy(o) for _, o in rows]).reshape(-1, 2)
        return cKDTree(xy), xy, np.array([o["r"] for _, o in rows]), [n for n, _ in rows]

    return get


def _formal_sources(tracks, times, drifts, cancel):
    """Only terminal old tracks can supply an independently founded short new track."""
    ended = defaultdict(list)
    for tr in tracks:
        if not tr.tentative and len(tr.hits) >= 3:
            t = max(tr.hits)
            o = tr.hits[t]
            ended[t].append((tr.number, _xy(o) - drifts[t], o["r"]))
    indices = {}
    for t, items in ended.items():
        points = np.array([p for _, p, _ in items])
        indices[t] = (cKDTree(points), items)
    proposals = {}
    for tr in tracks:
        if tr.tentative or not 2 <= len(tr.hits) <= 8:
            continue
        b = min(tr.hits)
        if b == 0:
            continue
        cancel()
        o = tr.hits[b]
        point = _xy(o) - drifts[b]
        owners = set()
        for a in range(b - 1, -1, -1):
            if times[b] - times[a] - 1 > 12:
                break
            if a not in indices:
                continue
            tree, items = indices[a]
            for i in tree.query_ball_point(point, 1.5 * o["r"]):
                number, pos, r = items[i]
                if min(r, o["r"]) >= 0.2 * max(r, o["r"]) and np.linalg.norm(pos - point) <= 1.5 * min(
                    r, o["r"]
                ):
                    owners.add(number)
        if owners:
            proposals[tr.number] = owners
    return proposals


def _competitor(indices, t, point, r, foreign, limit):
    tree, xy, radii, ids = indices(t)
    for i in tree.query_ball_point(point, limit):
        if ids[i] not in foreign and min(r, radii[i]) >= 0.45 * max(r, radii[i]):
            return True
    return False


def _evidence(p, owner, frag, times, drifts, indices, sample, cancel, *, max_fragment_step=3):
    edges, gap = _anchors(owner, frag, times)
    p["gap"] = gap
    if gap is None:
        return "no_anchor"
    if gap > 12:
        return "outside_search"
    p["anchors"] = [dict(oldFrame=times[a] + 1, fragmentFrame=times[b] + 1) for a, b in edges]
    ignored = {owner.number, frag.number}
    shifts = []
    sizes = []
    similarities = []
    reason = None
    for a, b in edges:
        cancel()
        oa = owner.hits[a]
        ob = frag.hits[b]
        xa, xb = _xy(oa), _xy(ob)
        ra, rb = oa["r"], ob["r"]
        r = min(ra, rb)
        if r <= 0 or not np.isfinite([*xa, *xb, ra, rb]).all():
            return "invalid_geometry"
        change = drifts[b] - drifts[a]
        distance = float(np.linalg.norm(xb - xa - change))
        shifts.append(distance / r)
        sizes.append(1 - r / max(ra, rb))
        va, edgea = sample(a, *xa, ra)
        vb, edgeb = sample(b, *xb, rb)
        if va is None or vb is None:
            reason = reason or "missing_image"
        else:
            similarities.append(float(np.clip(va @ vb, -1.0, 1.0)))
            if not edgea or not edgeb:
                reason = reason or "unclear_boundary"
        # At the source and target a rival cannot cover the same core or be an
        # equally good positional match for the other endpoint after field drift.
        for t, actual, predicted in [(a, xa, xb - change), (b, xb, xa + change)]:
            if _competitor(indices, t, actual, r, ignored, 1.05 * r) or _competitor(
                indices, t, predicted, r, ignored, distance + 0.3 * r
            ):
                reason = reason or "neighbor_conflict"
        for t in range(min(a, b) + 1, max(a, b)):
            frac = (times[t] - times[a]) / (times[b] - times[a])
            predicted = xa + drifts[t] - drifts[a] + frac * (xb - xa - change)
            if _competitor(indices, t, predicted, r, ignored, 0.90 * r):
                reason = reason or "neighbor_conflict"
                break
    p["shift"] = float(max(shifts))
    p["sizeChange"] = float(max(sizes))
    if len(similarities) == len(edges):
        p["similarity"] = min(similarities)
    # Avoid propagating an identity across a jump or a crossing hidden inside a provisional segment.
    sequence = sorted(frag.hits)
    for a, b in zip(sequence, sequence[1:]):
        oa, ob = frag.hits[a], frag.hits[b]
        xa, xb = _xy(oa), _xy(ob)
        r = min(oa["r"], ob["r"])
        if times[b] - times[a] > max_fragment_step:
            return reason or "fragment_discontinuity"
        delta = drifts[b] - drifts[a]
        d = float(np.linalg.norm(xb - xa - delta))
        if r <= 0 or d > 1.5 * r or r < 0.50 * max(oa["r"], ob["r"]):
            return reason or "trajectory_conflict"
        if _competitor(indices, b, xa + delta, r, ignored, d + 0.18 * r) or _competitor(
            indices, a, xb - delta, r, ignored, d + 0.18 * r
        ):
            return reason or "neighbor_conflict"
        if times[b] - times[a] > 1:
            va, ea = sample(a, *xa, oa["r"])
            vb, eb = sample(b, *xb, ob["r"])
            if va is None or vb is None:
                return reason or "missing_image"
            if not ea or not eb or float(va @ vb) < 0.40:
                return reason or "trajectory_conflict"
            for t in range(a + 1, b):
                frac = (times[t] - times[a]) / (times[b] - times[a])
                predicted = xa + drifts[t] - drifts[a] + frac * (xb - xa - delta)
                if _competitor(indices, t, predicted, r, ignored, 0.90 * r):
                    return reason or "neighbor_conflict"
    return reason


def _apply(accepted, by_number, plan, drifts, channel):
    times = plan["times"]
    counts = plan["open_frame_counts"]
    events = defaultdict(list)
    for e in plan["open_events"]:
        events[e["t"], e["number"]].append(e)
    groups = defaultdict(list)
    for p in accepted:
        groups[p["old"]].append(p)
    retired = set()
    for n, group in groups.items():
        tr = by_number[n]
        moved = {}
        for p in group:
            src = by_number[p["fragment"]]
            retired.add(src.number)
            for t, o in src.hits.items():
                moved[t] = (src, o)
        before = {t for t, o in tr.hits.items() if o["open_status"] == "reappear"}
        seq = sorted(tr.hits.keys() | moved.keys())
        for i, t in enumerate(seq):
            gap = times[t] - times[seq[i - 1]] - 1 if i else 0
            if t in moved:
                src, o = moved[t]
                tr.hits[t] = {
                    **o,
                    "source": channel + "逐帧实测 · 全段原图核对接回",
                    "open_status": "relink",
                    "original_open_number": src.number,
                }
                tr.hits[t].pop("open_possible_numbers", None)
                counts[t]["provisional"] -= int(src.tentative)
                counts[t]["new"] -= int(o["open_status"] in ("first", "new"))
                counts[t]["reappeared"] += int(gap > 0) - int(o["open_status"] == "reappear")
                counts[t]["relinked"] += 1
                rows = events[t, src.number]
                if not any(e["event"] != "duplicate" for e in rows):
                    from guvstudio.core.geometry import native_center

                    x, y = native_center(o, plan["size"])
                    e = dict(
                        t=t,
                        sourceFrame=times[t] + 1,
                        number=src.number,
                        event=o["open_status"],
                        candidate=o["_review_index"] + 1,
                        x=float(x),
                        y=float(y),
                        diameter=float(o["d"]),
                        possibleNumbers=[],
                        gap=0,
                    )
                    plan["open_events"].append(e)
                    rows.append(e)
                for e in rows:
                    e.update(number=n, originalNumber=src.number)
                    if e["event"] != "duplicate":
                        e.update(
                            originalPossibleNumbers=e["possibleNumbers"],
                            originalEvent=e["event"],
                            originalGap=e["gap"],
                            event="relink",
                            possibleNumbers=[],
                            gap=gap,
                        )
            elif i and seq[i - 1] in moved and t in before:
                counts[t]["reappeared"] -= int(not gap)
                if not gap:
                    tr.hits[t] = {
                        **tr.hits[t],
                        "open_status": "linked",
                        "source": channel + "逐帧实测 · 接回后连续实测",
                    }
                for e in events[t, n]:
                    if e["event"] == "reappear":
                        e.update(originalGap=e["gap"], gap=gap)
                        if not gap:
                            e.update(event="relink_continuity", originalEvent="reappear")
        tr.hits = {t: tr.hits[t] for t in seq}
        tr.last = seq[-1]
        last = tr.hits[tr.last]
        tr.pos = _xy(last)
        tr.radius = last["r"]
        tr.drift = drifts[tr.last].copy()
    plan["open_events"].sort(key=lambda e: (e["t"], e["candidate"]))
    return retired


def reconcile_classic(frames, plan, tracks, drifts, channel, cancel):
    settings = plan["relinkSettings"]
    times = plan["times"]
    by_number = {tr.number: tr for tr in tracks}
    audit = dict(version=1, settings=dict(settings), proposals=[], accepted=0)
    plan["relinkAudit"] = audit
    for row in plan["open_frame_counts"]:
        row["relinked"] = 0
    sources = {tr.number: set(tr.possible) for tr in tracks if tr.tentative and tr.possible}
    sources.update(_formal_sources(tracks, times, drifts, cancel))
    if not sources:
        return tracks
    referenced = set().union(*sources.values())
    claimed = Counter(
        (old, t) for fragment, owners in sources.items() for old in owners for t in by_number[fragment].hits
    )
    indices = _indices(tracks)
    sample = _raw_descriptors(plan)
    for fid, owners in sorted(sources.items()):
        frag = by_number[fid]
        seq = sorted(frag.hits)
        for n in sorted(owners):
            cancel()
            owner = by_number.get(n)
            p = dict(
                old=int(n),
                fragment=int(fid),
                frames=[times[t] + 1 for t in seq],
                sourceIds=[-fid if frag.tentative else fid] * len(seq),
                candidateIndices=[frag.hits[t]["_review_index"] for t in seq],
                origin="provisional" if frag.tentative else "terminal",
                accepted=False,
                gap=None,
                shift=None,
                sizeChange=None,
                similarity=None,
            )
            reason = None
            if len(owners) > 1:
                reason = "multiple_owners"
            elif owner is None or owner.tentative:
                reason = "owner_unavailable"
            elif owner.hits.keys() & frag.hits.keys():
                reason = "coexistence"
            elif fid in referenced:
                reason = "chain_conflict"
            elif any(claimed[n, t] > 1 for t in seq):
                reason = "competing_claim"
            else:
                reason = _evidence(p, owner, frag, times, drifts, indices, sample, cancel)
            p.update(blocked=reason, blockedLabel=BLOCKED.get(reason))
            p["accepted"] = passes(p, settings)
            audit["proposals"].append(p)
    accepted = [p for p in audit["proposals"] if p["accepted"]]
    audit["accepted"] = len(accepted)
    if not accepted:
        return tracks
    retired = _apply(accepted, by_number, plan, drifts, channel)
    return [tr for tr in tracks if tr.number not in retired]


def resolve(audit, settings):
    """Map original positive fragment numbers to the final identity under these thresholds."""
    if audit.get("version") == 1:
        return {p["fragment"]: p["old"] for p in audit["proposals"] if passes(p, settings)}
    if audit.get("version") == 2:
        from guvstudio.tracking.track_gap_lap import resolve as resolve_chain

        return resolve_chain(audit, settings)
    raise ValueError("无法识别此项目的断轨接回证据版本")


def reconcile(frames, plan, tracks, drifts, channel, cancel):
    version = plan.get("relinkVersion", 2)
    if type(version) is not int or version not in (1, 2, 3, 4, 5):
        raise ValueError("无法识别断轨接回版本")
    if version == 1:
        return reconcile_classic(frames, plan, tracks, drifts, channel, cancel)
    from guvstudio.tracking.track_gap_lap import reconcile as global_reconcile

    return global_reconcile(frames, plan, tracks, drifts, channel, cancel)
