"""Rank fixed GUV identities by the number and continuity of credible native observations."""

import csv
import math
from pathlib import Path
from statistics import median

from guvstudio.measurement.size import final_size, in_range
from guvstudio.selection import quality as quality_rules
from guvstudio.selection import ranking_rule
from guvstudio.selection.clear_rules import LABELS as CLARITY
from guvstudio.selection.clear_rules import evaluate, saved
from guvstudio.selection.clear_rules import validate as validate_clarity
from guvstudio.selection.track_control import STABILITY_LABELS, saved_stability, validate_stability
from guvstudio.selection.track_stability import evaluate as evaluate_stability
from guvstudio.selection.track_stability import signed_numbers

AUDIT_NAME = "固定数量选球排名.csv"
RANKING_VERSION = quality_rules.RANKING_VERSION
METHOD = {
    "version": RANKING_VERSION,
    "scale": 1000,
    "compositeWeights": {"identity": 60, "boundary": 40},
    "identityWeights": {"eligibleFrameCoverage": 50, "adjacentRawFramePairs": 30, "continuityRun": 20},
    "continuityRun": "只跨单帧未检出，前后均至少两帧合格。两端须为直接合格实测，直径小值/大值至少0.8，"
    "扣漂移后相距至多2 px与较小检测直径的0.25倍中较大者。只计实有帧，不补缺测、不增加相邻对。",
    "boundaryWeights": {"meanEdgeCoverage": 60, "oneMinusMeanLargestEdgeGap": 20, "measuredSizeFraction": 20},
    "minimumFrames": "每个编号至少有一帧符合当前筛选。默认不设最低分、帧比例或相邻要求。",
    "singleFrame": "仅一帧时追踪分不适用，使用边界分排序。边界权重均为零时，使用默认边界比例。",
    "motion": "相邻原始帧至少有5个可信共同编号才估计全场平移（原生像素，两分量中位数）。"
    "连续三帧中，两次扣漂移后位移均超过3 px与三帧最小检测直径的0.8倍两者中较大者，"
    "且总位移不超过较短一步的一半时，记一次折返并保留中间观测。"
    "优选 v4 对每步位移除以较小检测直径，3 px以内记零，转千分取整。"
    "有至少3对合格相邻帧时，超过550且超过本轨迹中位数3倍的步数为位置跳变数。"
    "每次跳变降低追踪基分16%，每次折返降低8%，累计最多50%。权重为零时仅同分比较。"
    "全窗无漂移估计时使用原位移。有估计时只对可校正的相邻步判断跳变。"
    "缺口两步的校正不齐时用原位置核对。位置变化只提示风险，不能据此确认换号。",
    "observation": "只在身份明确且通过当前筛选的观测中排名。边缘覆盖与缺口完整度缺测时对应分项得零。"
    "估计漂移和折返时使用边缘覆盖率至少 65%、最大缺口不超过 25% 的可信定位作为参考，不以此剔除编号。",
    "sizeRange": "大小范围取正式实测等效直径，按视野单位包含上下限。固定对照帧时只在入组帧检查。",
    "rounding": "各比例转千分取最近整数，恰半向上。相邻对数分母为视野采集帧数减一。",
    "tieBreak": "综合分相同依次比较追踪分、边界分、合格帧数、最长连续帧、相邻帧对数、尺寸实测帧数、边缘覆盖率，最后取较小球号。",
}
REASONS = {
    "no_reference": "对照帧没有该编号",
    "reference_unresolved": "入组帧身份待定",
    "reference_shape": "入组帧未通过清晰单球筛选",
    "reference_size": "入组帧实测等效直径超出范围或缺测",
    "reference_stability": "入组帧不满足连续帧要求",
    "reference_support": "入组帧仅有前后帧支持的弱边缘观测",
    "provisional": "全部观测身份待定",
    "shape": "未通过清晰单球筛选",
    "stability": "不满足连续帧要求或缺少稳定性证据",
    "outside_size": "实测等效直径超出范围或缺测",
    "measurement": "尺寸实测帧占合格帧比例不足",
    "short": "可用帧占比不足",
}


def validate_limit(value):
    return ranking_rule.normalize(value)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _positive(value):
    return _finite(value) and value > 0


def _round_ratio(numerator, denominator):
    return (2 * numerator + denominator) // (2 * denominator) if denominator else 0


def _drift_reference(o):
    """Only for robust drift estimation, never for admission to the ranked roster."""
    if len(o) <= 24 or not _finite(o[1]) or not _finite(o[2]) or not _positive(o[23]):
        return False
    evidence = o[24]
    if not isinstance(evidence, dict) or type(evidence.get("keep")) is not bool:
        return False
    coverage = evidence.get("edgeCoverage")
    gap = evidence.get("gapFraction")
    reasons = evidence.get("reasons")
    if (
        not _finite(coverage)
        or not 0.65 <= coverage <= 1
        or not _finite(gap)
        or not 0 <= gap <= 0.25
        or not isinstance(reasons, list)
    ):
        return False
    if evidence["keep"]:
        return not reasons
    return bool(reasons) and all(r in ("nonround", "irregular_outline") for r in reasons)


def _geometry(o):
    return len(o) > 23 and _finite(o[1]) and _finite(o[2]) and _positive(o[23])


def _fraction(v):
    return _finite(v) and 0 <= v <= 1


def _motion(frames, signed_frames, scale, check):
    suspect = set()
    shifts = {}
    if len(frames) < 3 or not _positive(scale):
        return suspect, shifts
    previous = {}
    older = {}
    prior_t = None
    prev_drift = None
    for frame, signed in zip(frames, signed_frames, strict=True):
        check()
        t = frame["sourceFrame"]
        current = {
            n: o for n, o in zip(signed, frame["objects"], strict=True) if n > 0 and _drift_reference(o)
        }
        common = current.keys() & previous.keys()
        drift = None
        if prior_t == t - 1 and len(common) >= 5:
            drift = tuple(median(current[n][axis] - previous[n][axis] for n in common) for axis in (1, 2))
            shifts[t] = drift
        if drift is not None and prev_drift is not None:
            for n in common & older.keys():
                a, b, c = older[n], previous[n], current[n]
                vx = b[1] - a[1] - prev_drift[0]
                vy = b[2] - a[2] - prev_drift[1]
                wx = c[1] - b[1] - drift[0]
                wy = c[2] - b[2] - drift[1]
                shortest = min(math.hypot(vx, vy), math.hypot(wx, wy))
                if (
                    shortest > max(3, 0.8 * min(a[23], b[23], c[23]) / scale)
                    and math.hypot(vx + wx, vy + wy) <= 0.5 * shortest
                ):
                    suspect.add((prior_t, n))
        older, previous = previous, current
        prior_t = t
        prev_drift = drift
    return suspect, shifts


def _continuity(r, t, o, size, previous_seen, previous_t, shifts, scale):
    """Track a supported run separately from literal detections and adjacent pairs."""
    previous = r["point"]
    adjacent = r["lastGood"] == t - 1
    bridge = False
    if (previous is not None and _positive(scale) and t - r["lastGood"] <= 2
            and _geometry(previous[0]) and _geometry(o)):
        a, old_size = previous
        dx, dy = shifts.get(t, (0, 0))
        if not adjacent:
            if t in shifts and t - 1 in shifts:
                px, py = shifts[t - 1]
                dx += px
                dy += py
            else:
                dx = dy = 0
        step = math.hypot(o[1] - a[1] - dx, o[2] - a[2] - dy)
        width = min(a[23], o[23]) / scale
        if adjacent:
            # Never compare uncorrected steps to the corrected speed baseline.
            if not shifts or t in shifts:
                r["rates"].append(math.floor(1000 * step / width + 0.5) if step > 3 else 0)
        elif (
            previous_t == t - 1
            and previous_seen == t - 2
            and r["run"] >= 2
            and size
            and old_size
            and min(size, old_size) >= 0.8 * max(size, old_size)
            and step <= max(2, 0.25 * width)
        ):
            bridge = True
    r["point"] = o, size
    r["span"] = r["span"] + 1 if adjacent or bridge else 1
    # A tentative bridge is counted only after another adjacent good frame.
    if adjacent and r["pendingBridge"]:
        r["bridgedGaps"] += 1
    r["pendingBridge"] = bridge
    if not bridge:
        r["continuityRun"] = max(r["continuityRun"], r["span"])


def rank(
    field,
    *,
    top_n,
    clear_only,
    clear_strictness="standard",
    size_range=None,
    reference_frame=None,
    id_frames=None,
    stability="off",
    stability_result=None,
    quality=None,
    check=lambda: None,
):
    """Return fixed numeric IDs, ranking evidence and kept zero-based row indices for each frame.

    id_frames optionally contains currently projected signed IDs (negative means provisional).
    In reference mode size applies only at entry. In full-field mode it applies to each observation.
    """
    validate_clarity(clear_strictness)
    validate_stability(stability)
    limit = validate_limit(top_n)
    if limit is None:
        raise ValueError("请先选择优选方式")
    frames = field["frames"]
    total = len(frames)
    profile = quality_rules.normalize(quality)
    required = quality_rules.minimum_frames(profile, total)
    low, high = size_range if size_range is not None else field["smartSizeRange"]
    if id_frames is None:
        id_frames = signed_numbers(field)
    if stability != "off":
        if stability_result is None:
            stability_result = evaluate_stability(
                field,
                stability,
                clear_only=clear_only,
                clear_strictness=clear_strictness,
                id_frames=id_frames,
                check=check,
            )
        allowed = [set(row) for row in stability_result["kept"]]
    if len(id_frames) != total:
        raise ValueError("追踪编号和采集帧数不一致")
    scale = field.get("pixelScale") or (1 if field.get("spatialUnit") == "px" else None)
    suspect, shifts = _motion(frames, id_frames, scale, check)
    circle = field.get("circleSize") is True
    records = {}
    approved = []
    ref_failures = {}
    valid_ref = set()
    prev_time = None
    for j, frame in enumerate(frames):
        check()
        t = frame["sourceFrame"]
        objects = frame["objects"]
        good_rows = []
        if prev_time is not None and t <= prev_time:
            raise ValueError("视野原始帧号必须严格递增")
        previous_t, prev_time = prev_time, t
        if len(id_frames[j]) != len(objects):
            raise ValueError("追踪编号和观测行数不一致")
        seen = set()
        for index, o in enumerate(objects):
            signed = id_frames[j][index]
            if type(signed) is not int or signed == 0 or abs(signed) in seen:
                raise ValueError("观测中含无效或同帧重复的追踪编号")
            number = abs(signed)
            seen.add(number)
            r = records.get(number)
            if r is None:
                r = dict(
                    id=number,
                    seenFrames=0,
                    positiveFrames=0,
                    shapeFrames=0,
                    supportedFrames=0,
                    goodFrames=0,
                    adjacentPairs=0,
                    longestRun=0,
                    measuredFrames=0,
                    motionOutliers=0,
                    edgeFrames=0,
                    gapFrames=0,
                    edgeSum=0,
                    gapSum=0,
                    lastGood=None,
                    run=0,
                    lastSeen=None,
                    point=None,
                    rates=[],
                    span=0,
                    pendingBridge=False,
                    continuityRun=0,
                    bridgedGaps=0,
                )
                records[number] = r
            r["seenFrames"] += 1
            previous_seen, r["lastSeen"] = r["lastSeen"], t
            if t == reference_frame:
                ref_failures[number] = "reference_unresolved"
            if signed < 0:
                continue
            r["positiveFrames"] += 1
            if (t, number) in suspect:
                r["motionOutliers"] += 1
            supported = stability == "trajectory" and stability_result["reasons"][j][index] == "track_support"
            evidence = o[24] if len(o) > 24 and isinstance(o[24], dict) else {}
            if clear_only and not supported and not evaluate(evidence, clear_strictness)["keep"]:
                if t == reference_frame:
                    ref_failures[number] = "reference_shape"
                continue
            r["shapeFrames"] += 1
            if stability != "off" and index not in allowed[j]:
                if t == reference_frame:
                    ref_failures[number] = "reference_stability"
                continue
            r["supportedFrames"] += 1
            diameter, _ = final_size(o, circle)
            inside = in_range(diameter, low, high)
            if t == reference_frame:
                if inside and not supported:
                    valid_ref.add(number)
                else:
                    ref_failures[number] = "reference_support" if supported else "reference_size"
            if reference_frame is None and not inside:
                continue
            consecutive = r["lastGood"] == t - 1
            _continuity(r, t, o, None if supported else diameter, previous_seen, previous_t, shifts, scale)
            r["adjacentPairs"] += int(consecutive)
            r["run"] = r["run"] + 1 if consecutive else 1
            r["longestRun"] = max(r["longestRun"], r["run"])
            r["lastGood"] = t
            r["goodFrames"] += 1
            r["measuredFrames"] += int(diameter is not None)
            # A missing component contributes zero points, not a perfect edge.
            if _fraction(evidence.get("edgeCoverage")):
                r["edgeSum"] += math.floor(evidence["edgeCoverage"] * 1000 + 0.5)
                r["edgeFrames"] += 1
            if _fraction(evidence.get("gapFraction")):
                r["gapSum"] += math.floor(evidence["gapFraction"] * 1000 + 0.5)
                r["gapFrames"] += 1
            else:
                r["gapSum"] += 1000
            good_rows.append((index, number))
        approved.append(good_rows)
    for number, r in records.items():
        if reference_frame is not None and number not in valid_ref:
            reason = ref_failures.get(number, "no_reference")
        elif not r["positiveFrames"]:
            reason = "provisional"
        elif not r["shapeFrames"]:
            reason = "shape"
        elif not r["supportedFrames"]:
            reason = "stability"
        elif not r["goodFrames"]:
            reason = "outside_size"
        elif r["goodFrames"] < required:
            reason = "short"
        elif r["measuredFrames"] * 100 < profile["minimumMeasured"] * r["goodFrames"]:
            reason = "measurement"
        else:
            reason = ""
        good = r["goodFrames"]
        edge = _round_ratio(r.pop("edgeSum"), good)
        gap = _round_ratio(r.pop("gapSum"), good)
        r.pop("lastGood")
        r.pop("run")
        for k in ("lastSeen", "point", "span", "pendingBridge"):
            r.pop(k)
        jumps, risk = quality_rules.identity_risk(r.pop("rates"), r["motionOutliers"])
        legacy = quality_rules.tracking_score(good, r["adjacentPairs"], r["longestRun"], total)
        base = quality_rules.tracking_score(good, r["adjacentPairs"], r["continuityRun"], total)
        identity = _round_ratio(base * (1000 - risk), 1000)
        _, legacy_score = quality_rules.scores(profile, legacy, edge, gap, r["measuredFrames"], good)
        boundary, composite = quality_rules.scores(profile, identity, edge, gap, r["measuredFrames"], good)
        if total == 1:
            base = identity = legacy = 0
            composite = legacy_score = boundary
        r.update(
            reason=reason,
            eligible=not reason,
            rank=None,
            selected=False,
            edgePermille=edge,
            gapPermille=gap,
            identityScore=identity,
            jumpCount=jumps,
            riskPermille=risk,
            baseIdentityScore=base,
            legacyIdentityScore=legacy,
            legacyScore=legacy_score,
            boundaryScore=boundary,
            score=composite,
        )
    eligible = sorted(
        (r for r in records.values() if r["eligible"]),
        key=lambda r: (
            -r["score"],
            -r["identityScore"],
            -r["boundaryScore"],
            -r["goodFrames"],
            -r["longestRun"],
            -r["adjacentPairs"],
            -r["measuredFrames"],
            -r["edgePermille"],
            r["id"],
        ),
    )
    decision = ranking_rule.decide(limit, eligible)
    cutoff = decision["automatic"]
    for pos, r in enumerate(eligible, 1):
        r.update(rank=pos, selected=pos <= cutoff)
    selected = [r["id"] for r in eligible[:cutoff]]
    members = set(selected)
    rejected = sorted((r for r in records.values() if not r["eligible"]), key=lambda r: r["id"])
    return dict(
        version=RANKING_VERSION,
        quality=profile,
        requested=decision["target"],
        selectionRule=decision,
        selected=selected,
        eligible=len(eligible),
        totalFrames=total,
        minimumFrames=required,
        referenceCandidateCount=len(valid_ref) if reference_frame is not None else None,
        rows=eligible + rejected,
        kept=[[i for i, n in row if n in members] for row in approved],
    )


AUDIT_HEADERS = [
    "视野编号",
    "来源",
    "视野",
    "原始对照帧",
    "大小下限",
    "大小上限",
    "尺寸单位",
    "仅清晰单球",
    "每视野目标数",
    "实际入选编号数",
    "可用采集帧数",
    "最低合格帧数",
    "名次",
    "GUV编号",
    "入选",
    "判定",
    "综合分(千分)",
    "追踪连续性分(千分)",
    "边界证据分(千分)",
    "有观测帧数",
    "身份明确帧数",
    "瞬时折返疑点帧数",
    "身份明确且通过形态和稳定性筛选的帧数",
    "合格帧数",
    "最长连续原始帧数",
    "合格相邻帧对数",
    "正式边界实测帧数",
    "边缘覆盖得分(千分比，缺测计0)",
    "最大边缘缺口扣分比例(千分比，缺测计1000)",
    "清晰筛选档位",
    "稳定性筛选档位",
    "追踪权重",
    "边缘权重",
    "尺寸实测权重",
    "最低合格帧占比(%)",
    "合格帧中最低尺寸实测占比(%)",
    "优选版本",
    "可信连续段合格帧数",
    "跨过的单帧缺口数",
    "位置跳变数",
    "追踪分降权(千分比)",
    "追踪基分(千分)",
    "旧算法追踪分(千分)",
    "旧算法综合分(千分)",
    "本视野可排名编号数",
    "自动入选编号数",
    "自动入选",
    "边缘覆盖有效帧数",
    "最大缺口有效帧数",
    "追踪可评价",
    "优选方式",
    "排名比例(%)",
    "最低综合分(千分，含等于)",
    "自动入选最低分(千分)",
    "名额处同分",
]


def audit_rows(
    field,
    result,
    clear_only,
    size_range,
    reference_frame,
    clear_strictness="standard",
    stability="off",
    excluded=(),
    included=(),
):
    # Preserve automatic ranks and never promote a runner-up after a manual removal.
    excluded_numbers = {int(x.rsplit("_G", 1)[1]) for x in excluded}
    included_numbers = {int(x.rsplit("_G", 1)[1]) for x in included}
    final = (set(result["selected"]) - excluded_numbers) | included_numbers
    count = len(final)
    rule = result["selectionRule"]
    mode = rule["mode"]
    outside = {"score": "低于最低分", "percent": "超出排名比例", "count": "名次超过目标数"}[mode]
    base = [
        field["key"],
        field.get("source", ""),
        field["label"],
        reference_frame,
        *size_range,
        field["spatialUnit"],
        "是" if clear_only else "否",
        result["requested"],
        count,
        result["totalFrames"],
        result["minimumFrames"],
    ]
    for r in result["rows"]:
        note = REASONS.get(r["reason"]) or ("入选" if r["selected"] else outside)
        if r["id"] in excluded_numbers:
            note = "复核时手动移除"
        elif r["id"] in included_numbers:
            note = f"复核时手动加入（自动判定为{note}）"
        yield [
            *base,
            r["rank"],
            f"{field['key']}_G{r['id']:02d}",
            "是" if r["id"] in final else "否",
            note,
            r["score"],
            r["identityScore"],
            r["boundaryScore"],
            r["seenFrames"],
            r["positiveFrames"],
            r["motionOutliers"],
            r["supportedFrames"],
            r["goodFrames"],
            r["longestRun"],
            r["adjacentPairs"],
            r["measuredFrames"],
            r["edgePermille"],
            r["gapPermille"],
            CLARITY[clear_strictness] if clear_only else "关闭",
            STABILITY_LABELS[stability],
            *quality_rules.normalize(result.get("quality")).values(),
            result["version"],
            r["continuityRun"],
            r["bridgedGaps"],
            r["jumpCount"],
            r["riskPermille"],
            r["baseIdentityScore"],
            r["legacyIdentityScore"],
            r["legacyScore"],
            result["eligible"],
            len(result["selected"]),
            "是" if r["selected"] else "否",
            r["edgeFrames"],
            r["gapFrames"],
            "是" if result["totalFrames"] > 1 else "否",
            ranking_rule.LABELS[mode],
            rule["value"] if mode == "percent" else None,
            rule["value"] if mode == "score" else None,
            rule["lowestSelectedScore"],
            "是" if rule["boundaryTie"] else "否",
        ]


def write_audit(stage, study, check=lambda: None):
    options = study.get("simpleAnalysis") or {}
    limit = validate_limit(options.get("topN"))
    path = Path(stage) / "results" / AUDIT_NAME
    if limit is None:
        path.unlink(missing_ok=True)
        return None
    from guvstudio.selection.cohort import analysis_window, membership_frame, normalize

    fields = study["fields"]
    cohort = normalize(options.get("cohort"), fields, allow_extra=bool(study.get("previewOnly")))
    clear = study["smartAnalysis"]["clearOnly"]
    strictness = saved(study)
    stability = saved_stability(study)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(AUDIT_HEADERS)
        for f in fields:
            f = analysis_window(f, cohort)
            ref = membership_frame(cohort, f["key"])
            bounds = f["smartSizeRange"]
            result = rank(
                f,
                top_n=limit,
                quality=options.get("quality"),
                clear_only=clear,
                clear_strictness=strictness,
                stability=stability,
                size_range=bounds,
                reference_frame=ref,
                check=check,
            )
            excluded = options.get("excludedIds", {}).get(f["key"], [])
            included = options.get("includedIds", {}).get(f["key"], [])
            writer.writerows(
                audit_rows(f, result, clear, bounds, ref, strictness, stability, excluded, included)
            )
    return path
