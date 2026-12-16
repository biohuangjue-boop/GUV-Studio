"""Field-level association settings estimated independently of assigned tracking IDs."""

from dataclasses import asdict, dataclass

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.tracking import assignment as tracking
from guvstudio.tracking.smart_tracking import _appearance

TRACKING_PROFILES = {
    "recommended": "按视野自动推荐",
    "legacy": "传统基线（1.20）",
    "conservative": "保守匹配（优先避免串号）",
    "adaptive": "自适应运动与尺寸变化",
}


@dataclass(frozen=True)
class MatchParameters:
    search_scale: float
    long_gap_search_scale: float
    log_radius_gate: float
    long_gap_log_radius_gate: float
    radius_cost: float
    adjacent_score: float
    short_gap_score: float
    long_gap_score: float
    short_margin: float
    long_margin: float
    crossing_veto: bool


PARAMETERS = {
    "legacy": MatchParameters(1.0, 1.0, 0.52, 0.35, 1.0, 0.93, 0.84, 0.67, 0.14, 0.20, False),
    "conservative": MatchParameters(0.85, 0.82, 0.40, 0.28, 1.12, 0.91, 0.74, 0.56, 0.24, 0.30, True),
    "adaptive": MatchParameters(1.36, 1.0, 0.64, 0.35, 0.86, 0.95, 0.84, 0.64, 0.18, 0.24, True),
}


def _sample_pairs(times):
    adjacent = [t for t in range(len(times) - 1) if abs(times[t + 1] - times[t]) == 1]
    centers = [t for t in adjacent if t > 0 and times[t] - times[t - 1] == times[t + 1] - times[t]]
    if not centers:
        return [adjacent[i] for i in np.linspace(0, len(adjacent) - 1, min(8, len(adjacent)), dtype=int)]
    chosen = [centers[i] for i in np.linspace(0, len(centers) - 1, min(4, len(centers)), dtype=int)]
    return sorted({pair for middle in chosen for pair in (middle - 1, middle)})


def _image_shift(left, right):
    if left is None or right is None or left.shape != (488, 488) or right.shape != left.shape:
        return np.zeros(2), False

    def highpass(im):
        a = im.astype("float32")
        return a - cv2.GaussianBlur(a, (0, 0), 8)

    shift, strength = cv2.phaseCorrelate(highpass(left), highpass(right), tracking.WIN)
    trusted = strength > 0.22 and np.linalg.norm(shift) <= 55
    return (2 * np.array(shift) if trusted else np.zeros(2)), bool(trusted)


def _quantile(values, p):
    return round(float(np.quantile(values, p)), 4) if len(values) else None


def _field_evidence(frames, times, cancel):
    pairs = _sample_pairs(times)
    motion, radius_change, appearance, shifts, interval_size = [], [], [], [], []
    ambiguous = candidates = close = total = trusted_shifts = double = 0
    links, geometry = {}, {}
    for t in sorted({u for p in pairs for u in (p, p + 1)}):
        cancel()
        xy, r = tracking.values(frames[t]["objects"])
        tree = cKDTree(xy)
        geometry[t] = xy, r, tree
        total += len(r)
        if len(r) > 1:
            distance, neighbor = tree.query(xy, k=2)
            close += int(np.sum(distance[:, 1] < 1.04 * (r + r[neighbor[:, 1]])))
    for t in pairs:
        cancel()
        a, ra, left = geometry[t]
        b, rb, right = geometry[t + 1]
        if not len(a) or not len(b):
            continue
        im_a, im_b = frames[t].get("reg"), frames[t + 1].get("reg")
        shift, trusted = _image_shift(im_a, im_b)
        trusted_shifts += int(trusted)
        if trusted:
            shifts.append(float(np.linalg.norm(shift)))
        da, ia = right.query(a + shift, k=2)
        db, ib = left.query(b - shift, k=2)
        j = ia[:, 0]
        radius = np.sqrt(ra * rb[j]).clip(0.1)
        # Mutual nearest centers with a margin on both images. Remaining pairs
        # measure competition and never provide displacement/size calibration.
        plausible = (da[:, 0] <= 1.6 * radius + 1.0) & (np.abs(np.log(rb[j] / ra)) <= 0.7)
        unique = (
            (ib[j, 0] == np.arange(len(a)))
            & (da[:, 1] - da[:, 0] > 0.42 * radius)
            & (db[j, 1] - db[j, 0] > 0.42 * radius)
        )
        candidates += int(plausible.sum())
        ambiguous += int(np.sum(plausible & ~unique))
        ids = np.flatnonzero(plausible & unique)
        links[t] = dict(zip(ids.tolist(), j[ids].tolist()))
        motion.extend((da[ids, 0] / radius[ids]).tolist())
        changes = np.abs(np.log(rb[j[ids]] / ra[ids]))
        radius_change.extend(changes.tolist())
        if len(ids) >= 6:
            interval_size.append(np.quantile(changes, 0.75))
        if im_a is not None and im_b is not None and len(ids):
            im_a, im_b = im_a.astype("float32", copy=False), im_b.astype("float32", copy=False)
            for i in ids[np.linspace(0, len(ids) - 1, min(18, len(ids)), dtype=int)]:
                p = _appearance(im_a, a[i], ra[i])
                q = _appearance(im_b, b[j[i]], rb[j[i]])
                if p is not None and q is not None:
                    appearance.append(float(np.clip(p @ q, -1.0, 1.0)))
    for t in links:
        if t + 1 in links:
            double += len(set(links[t].values()).intersection(links[t + 1]))
    return dict(
        sourcePairs=[[int(times[t]) + 1, int(times[t + 1]) + 1] for t in pairs],
        mutualPairs=len(motion),
        twoSidedAnchors=double,
        plausiblePairs=candidates,
        competitionFraction=round(ambiguous / max(1, candidates), 4),
        closeNeighborFraction=round(close / max(1, total), 4),
        displacementP90R=_quantile(motion, 0.90),
        logRadiusChangeP90=_quantile(radius_change, 0.90),
        intervalLogRadiusChangeP75Max=round(float(max(interval_size)), 4) if interval_size else None,
        registeredPairs=trusted_shifts,
        driftP90WorkingPx=_quantile(shifts, 0.90),
        imageComparisons=len(appearance),
        localImageCorrelationMedian=_quantile(appearance, 0.5),
    )


def recommend_profile(frames, plan, requested="recommended", cancel=lambda: None, *, evaluate=True):
    """Return measured diagnostics and the resolved field preset; no candidate is changed."""
    if requested not in TRACKING_PROFILES:
        raise ValueError("未知的跨帧追踪档位")
    evidence = (
        _field_evidence(frames, plan["times"], cancel) if evaluate or requested == "recommended" else {}
    )
    suggested = "legacy"
    explanation = "沿用 1.20 的匹配范围。"
    if evidence:
        movement = evidence["displacementP90R"] or 0.0
        growth = evidence["logRadiusChangeP90"] or 0.0
        matches = evidence["mutualPairs"]
        correlation = evidence["localImageCorrelationMedian"]
        crowded = evidence["competitionFraction"] >= 0.13 or (
            evidence["closeNeighborFraction"] >= 0.40 and evidence["competitionFraction"] >= 0.055
        )
        if evidence["plausiblePairs"] >= 12 and crowded:
            suggested = "conservative"
            explanation = "相邻原图中有较多候选争用同一位置，收紧匹配并扩大竞争判定余量。"
        elif matches < 10 or evidence["twoSidedAnchors"] < 4:
            explanation = "可供校准的独立双向位置对应不足，沿用 1.20 基线。"
        elif (
            (movement >= 0.31 or growth >= 0.16 or (evidence["intervalLogRadiusChangeP75Max"] or 0.0) >= 0.27)
            and evidence["imageComparisons"] >= 4
            and correlation >= 0.52
        ):
            suggested = "adaptive"
            explanation = "有双侧位置对应及原图局部相似性支持，候选运动或尺寸变化较大。"
        else:
            explanation = "可用位置、尺寸变化及图像证据没有同时达到更换基线的条件。"
    selected = suggested if requested == "recommended" else requested
    reason = explanation if requested == "recommended" else "使用所选追踪档位。"
    parameters = asdict(PARAMETERS[selected])
    parameters.update(
        merge_veto=selected != "legacy",
        local_image_fallback=selected == "adaptive",
        local_image_ncc_min=0.93 if selected == "adaptive" else None,
    )
    return dict(
        requested=requested,
        selected=selected,
        recommended=suggested,
        reason=reason,
        recommendationReason=explanation,
        parameters=parameters,
        evidence=evidence,
    )


def merged_observations(previous, objects, kept, shift):
    """A current center between two formerly resolved centers is a countable, ambiguous observation."""
    if len(previous) < 2 or not kept:
        return {}
    before = np.array([xy for xy, _, _ in previous]) + shift
    radii = np.array([r for _, r, _ in previous])
    xy, r = tracking.values([objects[j] for j in kept])
    left, right = cKDTree(before), cKDTree(xy)
    previous_near = left.query_ball_point(xy, 1.22 * r + 1.0)
    conflicts = {}
    for k, near in enumerate(previous_near):
        if len(near) < 2:
            continue
        compatible = sorted(
            (i for i in near if 0.60 * r[k] <= radii[i] <= 1.65 * r[k]),
            key=lambda i: np.linalg.norm(before[i] - xy[k]),
        )
        if len(compatible) < 2:
            continue
        a, b = compatible[:2]
        axis = before[b] - before[a]
        squared = axis @ axis
        if squared <= (0.62 * r[k]) ** 2:
            continue
        part = (xy[k] - before[a]) @ axis / squared
        if not 0.25 <= part <= 0.75 or np.linalg.norm(before[a] + part * axis - xy[k]) > 0.32 * r[k]:
            continue
        # Two retained particles still individually visible in this local
        # neighborhood do not constitute a two-to-one observation.
        cluster = right.query_ball_point(xy[k], max(1.55 * r[k], np.sqrt(squared)))
        if any(q != k and 0.60 * r[k] <= r[q] <= 1.65 * r[k] for q in cluster):
            continue
        claims = previous[a][2] | previous[b][2]
        if len(claims) >= 2:
            conflicts[kept[k]] = claims
    return conflicts


def local_image_matches(previous, frames, t, objects, kept, shift, matched, ambiguous):
    """Check local low-displacement alternatives when a large global shift conflicts with the image."""
    if not len(previous) or not kept or t < 1 or np.linalg.norm(shift) < 2.0:
        return {}
    first, second = frames[t - 1].get("reg"), frames[t].get("reg")
    if first is None or second is None:
        return {}
    first, second = first.astype("float32", copy=False), second.astype("float32", copy=False)
    before = np.array([tr.pos for tr in previous])
    xy, r = tracking.values([objects[j] for j in kept])
    left, right = cKDTree(before), cKDTree(xy)
    dl, il = right.query(before, k=2)
    dr, ir = left.query(xy, k=2)
    used = {tr.number for tr in matched.values()}
    recovered = {}
    for i, tr in enumerate(previous):
        k = il[i, 0]
        col = kept[k]
        if col in matched or tr.number in used or ir[k, 0] != i:
            continue
        if ambiguous.get(col, set()) - {tr.number}:
            continue
        radius = np.sqrt(r[k] * tr.radius)
        diff = xy[k] - before[i]
        if (
            dl[i, 0] > 1.09 * radius + 1.0
            or min(dl[i, 1], dr[k, 1]) < 2.85 * radius
            or abs(np.log(r[k] / tr.radius)) > 0.19
            or np.linalg.norm(shift) < 0.36 * radius
            or np.linalg.norm(diff - shift) < np.linalg.norm(diff) + 0.36 * radius
        ):
            continue
        a = _appearance(first, before[i], tr.radius)
        b = _appearance(second, xy[k], r[k])
        if a is not None and b is not None and float(a @ b) >= 0.93:
            recovered[col] = tr
    return recovered
