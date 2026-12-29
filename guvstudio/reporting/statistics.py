"""Publish the automatic per-frame counts, measured sizes and stable identities."""

import csv
import json
from collections import Counter, defaultdict
from contextlib import ExitStack
from html import escape
from pathlib import Path
from statistics import median

import numpy as np

from guvstudio.measurement import region_signal
from guvstudio.measurement.size import SIZE_SELECTION, final_size, in_range
from guvstudio.reporting import fluorescence as fluor
from guvstudio.reporting import size_events, track_summary
from guvstudio.reporting.confirmed_stats import (
    _canonical,
    _distribution,
    _figures,
    _in_range,
    _signal,
    _yn,
)
from guvstudio.reporting.region_audit import method as region_method
from guvstudio.selection import quality as quality_rules
from guvstudio.selection import ranking_rule
from guvstudio.selection.best_tracks import (
    AUDIT_HEADERS,
    AUDIT_NAME,
    METHOD,
    audit_rows,
    rank,
    validate_limit,
)
from guvstudio.selection.clear_rules import LABELS as CLARITY
from guvstudio.selection.clear_rules import evaluate as assess_shape
from guvstudio.selection.clear_rules import saved as saved_clarity
from guvstudio.selection.cohort import analysis_window, eligible_manual_ids, membership_frame
from guvstudio.selection.cohort import normalize as normalize_cohort
from guvstudio.selection.observation_filter import key as observation_key
from guvstudio.selection.observation_filter import normalize as normalize_frames
from guvstudio.selection.postselection import SelectionSpec, load_project
from guvstudio.selection.shape_quality import REASONS
from guvstudio.selection.track_control import STABILITY_LABELS, name_for, relink_level, saved_stability
from guvstudio.selection.track_stability import METHOD as STABILITY_METHOD
from guvstudio.selection.track_stability import REASONS as STABILITY_REASONS
from guvstudio.selection.track_stability import evaluate as evaluate_stability
from guvstudio.selection.track_stability import unowned_recovery

FILES = {
    "counts": "逐帧计数与尺寸.csv",
    "observations": "入选逐球观测.csv",
    "tracks": "按编号轨迹.csv",
    "signals": "入选多通道荧光.csv",
    "sizes": "尺寸分布.csv",
}
BASE = ["视野编号", "源文件", "视野"]
FRAME = [*BASE, "原始帧", "时间(min)"]
HEADERS = {
    "counts": [
        *FRAME,
        "原始检出数",
        "大小入围数",
        "形态筛除数",
        "入选数",
        "其中形态清晰数",
        "其中身份明确数",
        "其中身份待定数",
        "其中稳定数",
        "稳定性可判定",
        "尺寸实测数",
        "实测直径P25",
        "实测直径中位数",
        "实测直径P75",
        "尺寸单位",
        "统计对象",
        "入组方式",
        "对照原始帧",
        "对照帧入组编号数",
        "本帧对照组实测数",
        "本帧对照组缺测数",
    ],
    "observations": [
        *FRAME,
        "GUV编号",
        "中心X(px)",
        "中心Y(px)",
        "检测直径",
        "实测等效直径",
        "实测截面积",
        "尺寸单位",
        "实测边界",
        "形态清晰",
        "形态判定原因",
        "身份明确",
        "稳定",
        "主通道",
        "主通道" + fluor.CORE_RAW,
        "强度单位",
        "尺寸测量口径",
        "独立闭合轮廓实测直径",
        "独立闭合轮廓实测截面积",
    ],
    "tracks": [
        *BASE,
        "GUV编号",
        "首次入选原始帧",
        "末次入选原始帧",
        "入选身份明确帧数",
        "其中稳定帧数",
        "入选尺寸实测帧数",
        "入选实测直径中位数",
        "入选实测截面积中位数",
        "尺寸单位",
        *track_summary.SIZE_COLUMNS,
    ],
    "signals": [
        *FRAME,
        "GUV编号",
        "身份明确",
        "稳定",
        "通道编号",
        "通道名",
        *fluor.CORE_HEADERS,
        *fluor.CORE_STATUS,
        "强度单位",
        "固定核心半径",
        "尺寸单位",
    ],
    "sizes": [
        *BASE,
        "统计范围",
        "原始帧",
        "样本口径",
        "尺寸指标",
        "单位",
        "组下界",
        "组上界",
        "包含上界",
        "本组数量",
        "有效数值总数",
    ],
}


def _normalize_manual(mapping, fields, action):
    """Canonical field-local IDs, validated against the immutable source observations."""
    if not isinstance(mapping, dict):
        raise ValueError(f"需要按视野保存{action}的 GUV 编号。")
    by_key = {f["key"]: f for f in fields}
    if mapping.keys() - by_key.keys():
        raise ValueError(f"{action}名单中的视野不属于此项目。")
    result = {}
    for key, ids in mapping.items():
        if not isinstance(ids, list) or any(
            not isinstance(x, str) or not x.startswith(key + "_G") for x in ids
        ):
            raise ValueError(f"{action}名单需要本视野的完整 GUV 编号。")
        wanted = set(ids)
        if len(wanted) != len(ids):
            raise ValueError(f"{action}名单包含重复编号。")
        if not wanted:
            continue
        field = by_key[key]
        pending = {e["id"] for e in field.get("openIdentity", []) if e.get("provisional")}
        found = set()
        for frame in field["frames"]:
            seen = set()
            for obj in frame["objects"]:
                if obj[0] in wanted:
                    if obj[0] in seen:
                        raise ValueError("同一帧出现重复 GUV 编号，无法确认唯一身份。")
                    seen.add(obj[0])
                    found.add(obj[0])
                    if obj[8] == "身份待定":
                        pending.add(obj[0])
        if wanted != found or wanted & pending:
            raise ValueError(f"只能{action}本视野中有实际观测且身份明确的编号。")
        result[key] = sorted(wanted)
    return result


def normalize_exclusions(mapping, fields):
    return _normalize_manual(mapping, fields, "移除")


def normalize_inclusions(mapping, fields, cohort, excluded):
    result = _normalize_manual(mapping, fields, "加入")
    for field in fields:
        key = field["key"]
        ids = set(result.get(key, ()))
        if not ids:
            continue
        if ids.intersection(excluded.get(key, ())):
            raise ValueError("同一个 GUV 不能同时手动加入和移除。")
        allowed = eligible_manual_ids(field, cohort)
        if allowed is not None and ids - allowed:
            start = cohort["frames"][key]
            scope = f"第 {start} 帧起的统计窗口" if cohort.get("mode") == "since" else f"对照帧 {start}"
            raise ValueError(f"{min(ids - allowed)} 未出现在{scope}，不能手动加入该组。")
    return result


def inclusions_in_window(mapping, fields, cohort, excluded):
    result = normalize_inclusions(mapping, fields, {"frames": {}}, excluded)
    for field in fields:
        key = field["key"]
        if key in result:
            allowed = eligible_manual_ids(field, cohort)
            if allowed is not None:
                result[key] = [item for item in result[key] if item in allowed]
                if not result[key]:
                    del result[key]
    return result


def validate_rescreen_inclusions(study, mapping, check):
    """An explicit inclusion can extend a partially selected track without reranking."""
    check()
    fields = study["fields"]
    options = study["simpleAnalysis"]
    cohort = normalize_cohort(options.get("cohort"), fields)
    return normalize_inclusions(mapping, fields, cohort, {})


def validate_rescreen_exclusions(study, mapping, check):
    """Check new removals against the old selection before any filters change."""
    fields = study["fields"]
    options = study["simpleAnalysis"]
    saved = normalize_exclusions(options.get("excludedIds", {}), fields)
    requested = normalize_exclusions(mapping, fields)
    cohort = normalize_cohort(options.get("cohort"), fields)
    top_n = validate_limit(options.get("topN"))
    for field in fields:
        key = field["key"]
        new = set(requested.get(key, ())) - set(saved.get(key, ()))
        if new:
            _write_field(
                analysis_window(field, cohort),
                study["smartAnalysis"]["clearOnly"],
                None,
                None,
                check,
                membership_frame(cohort, key),
                top_n,
                saved_clarity(study),
                saved_stability(study),
                new,
                quality=options.get("quality"),
            )
    return requested


def _write_field(
    field,
    clear_only,
    writers,
    advance,
    check,
    reference_frame=None,
    top_n=None,
    clear_strictness="standard",
    stability="off",
    excluded=frozenset(),
    prior_excluded=(),
    included=frozenset(),
    quality=None,
):
    # With no output writers, reuse the exact membership rules for a draft's
    # new removals, stopping as soon as every requested ID has been observed.
    validating = writers is None
    summary = None if validating else writers.get("track_summary")
    if summary:
        summary.start(field)
    frames = _canonical(
        field, {"baseline": {}}, "baseline", check, clear_strictness if clear_only else "standard"
    )
    meta = {f["sourceFrame"]: f for f in field["frames"]}
    size_range = field["smartSizeRange"]
    spec = SelectionSpec(minimum=size_range[0], maximum=size_range[1], clear_only=clear_only)
    screening = None
    if stability != "off":
        screening = evaluate_stability(
            field, stability, clear_only=clear_only, clear_strictness=clear_strictness, check=check
        )
    reasons_by_frame = {} if screening is None else dict(zip(meta, screening["reasons"], strict=True))
    before_stability = (
        None
        if reference_frame is None
        else {
            o.id
            for i, o in enumerate(frames[reference_frame])
            if _in_range(o, spec)
            and (not clear_only or o.clear)
            and (not field.get("anchorFrame") or not o.provisional)
            and not unowned_recovery(meta[reference_frame]["objects"][i], o.provisional)
        }
    )
    members = before_stability
    if screening is not None and reference_frame is not None:
        members = {
            o.id
            for i, o in enumerate(frames[reference_frame])
            if o.id in before_stability and reasons_by_frame[reference_frame][i] in ("stable", "single_frame")
        }
    mode_label = "逐帧全场" if members is None else "按对照帧固定编号"
    fixed = None
    kept = None
    ranking = None
    if top_n is not None:
        ranking = rank(
            field,
            top_n=top_n,
            quality=quality,
            clear_only=clear_only,
            clear_strictness=clear_strictness,
            size_range=size_range,
            reference_frame=reference_frame,
            stability=stability,
            stability_result=screening,
            check=check,
        )
        if not validating:
            writers["ranking"].writerows(
                audit_rows(
                    field,
                    ranking,
                    clear_only,
                    size_range,
                    reference_frame,
                    clear_strictness,
                    stability,
                    excluded,
                    included,
                )
            )
        fixed = [f"{field['key']}_G{n:02d}" for n in ranking["selected"]]
        members = set(fixed)
        kept = {
            fr["sourceFrame"]: set(indices)
            for fr, indices in zip(field["frames"], ranking["kept"], strict=True)
        }
        mode_label = ("对照帧" if reference_frame is not None else "逐帧全场") + "优选固定编号"
    if field.get("statisticsStartFrame"):
        mode_label = f"从第 {field['statisticsStartFrame']} 帧起" + mode_label
    if field.get("anchorFrame"):
        mode_label = mode_label.replace("对照帧", "关键帧向后")
    if field.get("trackingStartFrame"):
        mode_label = mode_label.replace("对照帧", "起始关键帧")
    # Apply removals after ranking. Count membership against the retained cohort
    # while validating new exclusions against the original automatic selection.
    retained = None if members is None else (members - excluded) | included
    if fixed is not None:
        fixed = [id_ for id_ in fixed if id_ in retained] + sorted(included - members)
    unseen = excluded.difference(prior_excluded)
    unit = field["spatialUnit"]
    common = [field["key"], field.get("source", ""), field["label"]]
    channels = field["channels"]
    signal_unit = field["signalUnit"]
    primary = field["primary"]
    label = next(ch["name"] for ch in channels if ch["id"] == primary)
    reason_names = {**REASONS, **(field.get("shapeQuality") or {}).get("reasons", {})}
    cohort = "清晰单球" if clear_only else "全部候选"
    if clear_only and stability == "trajectory":
        cohort = "清晰单球与同号支持实测"
    if included:
        cohort += "及手动加入"
    clarity_label = CLARITY[clear_strictness] if clear_only else "关闭"
    use_circle = field.get("circleSize") is True
    size_method = "最佳拟合圆" if use_circle else "实测闭合轮廓"
    # Adjacent observations establish identity even if growth moved the neighbor outside the size range.
    certain_ids = (
        {}
        if screening is not None
        else {
            t: {
                o.id
                for i, o in enumerate(obs)
                if not o.provisional and (i in kept[t] if kept is not None else (not clear_only or o.clear))
            }
            for t, obs in frames.items()
        }
    )
    totals = Counter()
    points = []
    sizes = {}
    tracks = {}
    stable_sizes = defaultdict(lambda: ([], []))
    for t, observations in frames.items():
        check()
        row_base = [*common, t, meta[t].get("minute")]
        neighbors = certain_ids.get(t - 1, set()) | certain_ids.get(t + 1, set())
        assessable = (
            screening["assessable"] if screening is not None else (t - 1 in frames or t + 1 in frames)
        )
        counts = Counter()
        sizes[t] = {"selected": [], "stable": []}
        for i, o in enumerate(observations):
            if validating and o.id not in unseen:
                continue
            in_size = _in_range(o, spec)
            counts["sizeEligible"] += int(in_size)
            stability_reason = "off" if screening is None else reasons_by_frame[t][i]
            if screening is None and unowned_recovery(meta[t]["objects"][i], o.provisional):
                stability_reason = "provisional"
            supported = stability_reason == "track_support"
            deferred = stability_reason not in ("off", "stable", "single_frame", "track_support")
            manual = o.id in included
            in_scope = in_size if members is None else o.id in members
            automatic = (
                in_scope
                and not (field.get("anchorFrame") and o.provisional)
                and not deferred
                and (i in kept[t] if kept is not None else (not clear_only or o.clear or supported))
            )
            if not validating and "selected" in writers:
                key = field["key"]
                masked = observation_key(meta[t], i) in writers["masks"].get(key, ())
                if (
                    t == (reference_frame or next(iter(meta)))
                    and not o.provisional
                    and not masked
                    and o.id not in excluded
                    and (manual or (in_size and (not clear_only or o.clear)))
                ):
                    writers["locked"].setdefault(key, set()).add(o.id)
                why = (
                    "手动移除"
                    if o.id in excluded
                    else "排除本帧"
                    if masked
                    else "身份待定"
                    if o.provisional
                    else "手动加入"
                    if manual
                    else "尺寸"
                    if not in_size and members is None
                    else "形态"
                    if clear_only and not o.clear and not supported
                    else "连续性"
                    if deferred
                    else "优选或入组范围"
                    if not automatic
                    else "入选"
                )
                writers["reasons"].setdefault(key, {}).setdefault(t, []).append(why)
            if (
                not manual
                and deferred
                and (in_size if before_stability is None else o.id in before_stability)
                and (not clear_only or o.clear)
            ):
                counts["stabilityDeferred"] += 1
            if not (in_scope or manual):
                continue
            if o.id not in excluded:
                counts["inScope"] += 1
            if not manual and clear_only and not o.clear and not supported:
                counts["shapeExcluded"] += 1
            # A track can pass automatic screening in only some frames. Combine
            # both decisions once per observation, then honor frame exclusions.
            if not (automatic or manual):
                continue
            if o.id in excluded:
                unseen.discard(o.id)
                if validating and not unseen:
                    return
                counts["manuallyExcluded"] += 1
                continue
            if validating:
                continue
            if writers.get("masks", {}).get(field["key"]):
                if observation_key(meta[t], i) in writers["masks"][field["key"]]:
                    continue
            if manual:
                counts["manuallyIncluded"] += 1
                if not automatic:
                    counts["addedObservations"] += 1
            if "selected" in writers:
                writers["selected"].setdefault(field["key"], {}).setdefault(t, set()).add(i)
            certain = not o.provisional
            entry = summary.record(o, t, meta[t]["objects"][i]) if summary else None
            stable = (
                stability_reason in ("stable", "track_support")
                if screening is not None
                else (certain and o.id in neighbors)
            )
            diameter, area, landmark = o.diameter, o.area, o.landmark
            measured = diameter is not None and area is not None
            counts.update(
                selected=1,
                clear=int(o.clear),
                certain=int(certain),
                provisional=int(o.provisional),
                stable=int(stable),
            )
            if measured:
                sizes[t]["selected"].append((diameter, area))
            if certain:
                tr = tracks.setdefault(o.id, dict(first=t, last=t, count=0, stable=0, sizes=[]))
                tr.update(last=t, count=tr["count"] + 1, stable=tr["stable"] + int(stable))
                if measured:
                    tr["sizes"].append((diameter, area))
            if stable and measured:
                sizes[t]["stable"].append((diameter, area))
                stable_sizes[o.id][0].append(diameter)
                stable_sizes[o.id][1].append(area)
            reason = "、".join(reason_names.get(k, k) for k in o.quality.get("reasons", []))
            stable_text = _yn(stable) if assessable else ""
            main = None
            main_regions = []
            source_label = []
            if writers.get("contour_source"):
                from guvstudio.review.contour_preview import METHODS

                edit = meta[t].get("manualContours", {}).get(o.id)
                source_label = [METHODS.get(edit.get("method"), "人工修正") if edit else "自动识别"]
            for ch in channels:
                values = _signal(o, ch["id"])
                if ch["id"] == primary:
                    main = values[0]
                regions = (
                    region_signal.from_observation(meta[t]["objects"][i], ch["id"])
                    if writers.get("has_regions")
                    else []
                )
                if entry is not None:
                    entry.signal(ch["id"], values, regions)
                if regions:
                    if ch["id"] == primary:
                        main_regions = [regions[j] for j in fluor.ZONE_OFFSETS]
                    regions = [
                        *regions,
                        region_signal.paired_difference(regions),
                        *region_signal.saved_widths(field, meta[t], o.id),
                    ]
                writers["signals"].writerow(
                    [
                        *row_base,
                        o.id,
                        _yn(certain),
                        stable_text,
                        ch["id"] + 1,
                        ch["name"],
                        *values,
                        signal_unit,
                        o.roi_radius,
                        unit,
                        *regions,
                        *source_label,
                    ]
                )
            # This index must be written from the exact branch that emits the
            # official observation. Never re-rank or infer the roster later.
            if (roster := writers.get("roster")) is not None:
                if meta[t]["objects"][i][0] != o.id:
                    raise ValueError("正式观测与原始编号不一致，请检查项目。")
                roster.setdefault(field["key"], {}).setdefault(t, []).append(i)
            writers["observations"].writerow(
                [
                    *row_base,
                    o.id,
                    o.x,
                    o.y,
                    o.detected,
                    diameter,
                    area,
                    unit,
                    landmark,
                    _yn(o.clear),
                    reason,
                    _yn(certain),
                    stable_text,
                    label,
                    main,
                    signal_unit,
                    "人工轮廓等效直径" if o.id in meta[t].get("manualContours", {}) else size_method,
                    *final_size(meta[t]["objects"][i]),
                    clarity_label,
                    STABILITY_LABELS[stability],
                    STABILITY_REASONS[stability_reason],
                    *main_regions,
                    *source_label,
                ]
            )
        if validating:
            continue
        measured_d = [d for d, _ in sizes[t]["selected"]]
        quartiles = np.percentile(measured_d, [25, 50, 75]).tolist() if measured_d else [None] * 3
        n_used = len(measured_d)
        n_stable = counts["stable"] if assessable else None
        extra = [ranking["requested"], len(fixed), len(fixed) - counts["selected"]] if fixed is not None else []
        writers["counts"].writerow(
            [
                *row_base,
                len(observations),
                counts["sizeEligible"],
                counts["shapeExcluded"],
                counts["selected"],
                counts["clear"],
                counts["certain"],
                counts["provisional"],
                n_stable,
                _yn(assessable),
                n_used,
                *quartiles,
                unit,
                cohort,
                mode_label,
                reference_frame,
                len(retained) if reference_frame is not None else None,
                counts["inScope"] if reference_frame is not None else None,
                len(retained) - counts["inScope"] if reference_frame is not None else None,
                *extra,
                clarity_label,
                STABILITY_LABELS[stability],
                counts["stabilityDeferred"],
                len(observations) - counts["selected"] - counts["stabilityDeferred"],
                *([ranking_rule.label(top_n), ranking["eligible"], len(ranking["selected"])]
                  if ranking is not None else []),
            ]
        )
        other = len(observations) - counts["selected"] - counts["stabilityDeferred"]
        series = (
            (counts["stabilityDeferred"], other) if screening is not None else (counts["certain"], n_stable)
        )
        points.append([t, counts["selected"], *series, n_used, *quartiles])
        totals.update(counts)
        totals["measured"] += n_used
        advance(field["key"], t)
    if unseen:
        raise ValueError("移除名单包含本版未入选的 GUV，请刷新名单再确认。")
    if validating:
        return
    for id_, tr in tracks.items():
        values = tr["sizes"]
        stable_count = None if screening is not None and not screening["assessable"] else tr["stable"]
        writers["tracks"].writerow(
            [
                *common,
                id_,
                tr["first"],
                tr["last"],
                tr["count"],
                stable_count,
                len(values),
                median(v[0] for v in values) if values else None,
                median(v[1] for v in values) if values else None,
                unit,
                *(summary.sizes(id_) if summary else (None,) * 4),
            ]
        )
    if summary:
        summary.finish(check)
    _distribution(
        writers["sizes"],
        common,
        unit,
        sizes,
        stable_sizes,
        check,
        primary="selected",
        labels={
            "selected": "本帧入选" + cohort,
            "stable": "稳定" + ("单球" if clear_only else "候选") + "观测",
            "ids": "每个稳定编号的中位数",
        },
    )
    profile = field.get("trackingProfile") or {}
    report = dict(
        selection=dict(
            fieldKey=field["key"],
            unit=unit,
            clearOnly=clear_only,
            clearStrictness=clear_strictness,
            stability=stability,
            diameterRange=size_range,
            statisticsStartFrame=field.get("statisticsStartFrame"),
            mode="since"
            if field.get("statisticsStartFrame")
            else "anchor"
            if field.get("anchorFrame")
            else "forward"
            if field.get("trackingStartFrame")
            else "reference"
            if reference_frame is not None
            else "all",
            referenceFrame=reference_frame,
            referenceCount=len(retained) if reference_frame is not None else None,
            excludedIds=sorted(excluded),
            includedIds=sorted(included),
        ),
        referenceMembers=sorted(retained) if reference_frame is not None else None,
        detection=field.get("candidateMode"),
        outline=field.get("outlineMethod"),
        areaBoundary=field.get("areaBoundary"),
        sizeMethod=size_method,
        matchLabel={
            "recommended": "智能推荐",
            "conservative": "严格匹配",
            "adaptive": "允许更大变化",
            "legacy": "原有匹配",
        }.get(profile.get("requested"), "智能推荐"),
        source=field.get("source", ""),
        label=field["label"],
        trackingProfile=profile,
        frames=len(frames),
        totals=dict(totals),
    )
    if ranking is not None:
        report["selection"].update(
            targetCount=ranking["requested"],
            selectionRule=ranking["selectionRule"],
            eligibleTrackCount=ranking["eligible"],
            selectedTrackCount=len(fixed),
            fixedTrackIds=fixed,
            rankingMinimumFrames=ranking["minimumFrames"],
            referenceCandidateCount=ranking["referenceCandidateCount"],
        )
    return report, points


FRAME_COUNTS = "当帧清晰与轨迹入选.csv"


def _frame_counts(stage, fields, strictness, check, roster=None):
    with (stage / FILES["counts"]).open(encoding="utf-8-sig", newline="") as handle:
        selected = {
            (row["视野编号"], int(row["原始帧"])): int(row["入选数"]) for row in csv.DictReader(handle)
        }
    with (stage / FRAME_COUNTS).open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                *FRAME,
                "当帧已编号实测数",
                "大小范围内清晰单球数",
                "入选组当帧实测数",
                "在统计时间窗内",
                "清晰筛选档位",
            ]
        )
        for field in fields:
            low, high = field["smartSizeRange"]
            by_frame = roster.get(field["key"], {}) if roster is not None else None
            frozen = {}
            for frame in field["frames"]:
                check()
                t = frame["sourceFrame"]
                key = (field["key"], t)
                clear = 0
                for obj in frame["objects"]:
                    d, _ = final_size(obj, field.get("circleSize") is True)
                    if in_range(d, low, high) and assess_shape(obj[24] if len(obj) > 24 else None, strictness)["keep"]:
                        clear += 1
                if by_frame is not None:
                    indices = by_frame.get(t, [])
                    if len(indices) != selected.get(key, 0):
                        raise ValueError("正式统计与入选观测行数不一致，请检查项目。")
                    # [original frame, number observed, number clear, positions
                    # of selected objects]. Null excludes the entire frame.
                    if key in selected:
                        frozen[t] = [t, len(frame["objects"]), clear, indices]
                writer.writerow(
                    [
                        field["key"],
                        field.get("source", ""),
                        field["label"],
                        t,
                        frame.get("minute"),
                        len(frame["objects"]),
                        clear,
                        selected.get(key, 0),
                        "是" if key in selected else "否",
                        CLARITY[strictness],
                    ]
                )
            if roster is not None:
                roster[field["key"]] = frozen


def _write_index(
    stage,
    reports,
    figures,
    clear_only,
    top_n=None,
    clear_strictness="standard",
    stability="off",
    events=None,
    counts=None,
    regions=None,
    references=(),
    has_sheet=False,
    quality=None,
    has_acquisition=False,
    overview="",
):
    name = f"清晰单球（{CLARITY[clear_strictness]}）" if clear_only else "全部候选"
    if clear_only and stability == "trajectory":
        name += "与同号支持实测"
    picture = "".join(f'<a href="{p}"><img src="{p}" alt="逐帧数量和尺寸分布"></a>' for p in figures)
    rows = []
    for r in reports:
        s = r["selection"]
        low, high = s["diameterRange"]
        limits = (f"{low or 0:g}–{high:g}" if high else (f"≥ {low:g}" if low else "不限")) + " " + s["unit"]
        scope = (
            f"对照第 {s['referenceFrame']} 帧 · {s['referenceCount']} 个编号"
            if s["mode"] == "reference"
            else "逐帧全场"
        )
        if s["mode"] == "since":
            scope = f"从第 {s['statisticsStartFrame']} 帧起逐帧统计"
        if s["mode"] == "anchor":
            scope = f"第 {s['referenceFrame']} 帧固定编号，向后统计"
        if s["mode"] == "forward":
            scope = f"从第 {s['referenceFrame']} 帧向后 · 固定 {s['referenceCount']} 个编号"
        if top_n is not None:
            scope += (
                f" · {ranking_rule.label(top_n)} · 可排名 {s['eligibleTrackCount']} 条"
                f" · 自动入选 {s['selectionRule']['automatic']} 条 · 最终名单 {s['selectedTrackCount']} 条"
            )
        if s["excludedIds"]:
            scope += f" · 手动移除 {len(s['excludedIds'])} 个编号"
        if s["includedIds"]:
            scope += f" · 手动加入 {len(s['includedIds'])} 个编号"
        cells = [
            s["fieldKey"],
            r["source"],
            r["label"],
            scope,
            limits,
            r["sizeMethod"],
            r["matchLabel"],
            r["frames"],
            r["totals"].get("selected", 0),
            r["totals"].get("certain", 0),
            r["totals"].get("measured", 0),
        ]
        rows.append("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in cells) + "</tr>")
    link = lambda path, title: f'<a href="{path}">{title}</a>'
    sheet_link = f"<strong>{link('../数据简表.html', '自定义简表 · 选择指标')}</strong>" if has_sheet else ""
    tables = "".join("<li>" + link(n, n.removesuffix(".csv")) + "</li>" for n in FILES.values())
    if has_acquisition:
        tables += "<li>" + link("../results/成像参数.csv", "成像参数（所有原始帧与定量通道）") + "</li>"
    tables += "<li>" + link(FRAME_COUNTS, "当帧清晰单球与入选轨迹对照") + "</li>"
    if top_n is not None:
        tables += "<li>" + link(AUDIT_NAME, "轨迹评分、排名与入选原因") + "</li>"
    tables += "<li>" + link("统计设置.json", "统计设置与口径") + "</li>"
    reference_section = ""
    if references:
        links = "".join(link(name, "视野 " + Path(name).stem) for name in references)
        reference_section = f"<section><h2>入选组 · g1-1 格式 CSV</h2><nav>{links}</nav><p>Area 和 Diameter 描述固定圆形取样区。GUV 的实测尺寸见「入选逐球观测」。不能完整取样的通道留空。</p></section>"
    event_section = ""
    if events:
        pending = sum(n for k, n in counts.items() if k.endswith("（待核）"))
        paired = sum(n for k, n in counts.items() if k not in ("变大", "变小")) - pending
        event_section = f"""<section><h2>Event · 大小变化</h2>
<p>变大 {counts.get("变大", 0)} 次　变小 {counts.get("变小", 0)} 次　邻球协同候选 {paired} 次　单间隔等证据不足待核 {pending} 次</p>
<nav>{link(size_events.FILE, "下载事件 CSV")}{link("../单球原图与轨迹.html#event-panel", "对照事件原图")}</nav>
<details><summary>判定规则</summary><p>直径变化 ≥ {events["change"]}%，邻近间距 ≤ 较小球直径的 {events["gap"]}%，至少连续 {events["minFrames"]} 帧，协同变化重合 ≥ {events["overlap"]}%。{size_events.RULE}</p></details></section>"""
    membership_note = (
        "每帧入选数包含当帧有实测位置、跨帧身份待定的候选。稳定数只含本帧身份明确、在相邻原始帧也有合格同号观测的对象。形态开关同样作用于相邻帧。"
        if top_n is None
        else "每个视野独立排名。仅统计名单内各帧的有效观测，缺测留空。相邻两帧都有同号合格观测时计为稳定。"
    )
    if stability != "off":
        membership_note = (
            f"稳定性筛选为{STABILITY_LABELS[stability]}。{STABILITY_METHOD[stability]} "
            "先检查连续性、直径和入组帧，再应用所选的优选规则。"
            "单帧视野保留其余证据合格的实测，稳定性标为无法判断。单帧优选只比较边界分。"
        )
    ranking_note = (
        ""
        if top_n is None
        else f"<p>{ranking_rule.label(top_n)}。{ranking_rule.note(top_n)}</p><details><summary>评分与同分规则</summary>"
        "<p>追踪连续性评分包括合格帧覆盖率（50%）、相邻原始帧对占比（30%）和可信连续段中的合格帧占比（20%）。异常位置跳变会降低追踪分。"
        "边缘由平均边缘覆盖率（75%）和一减平均最大缺口比例（25%）组成。"
        f"{quality_rules.describe(quality)}"
        "荧光强度不参与评分。分数不代表身份正确的概率。</p><p>"
        + escape(METHOD["tieBreak"]) + "</p><p>" + escape(METHOD["motion"]) + "</p></details>"
    )
    (stage / "index.html").write_text(
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>GUV 分析结果</title>
<style>*{{box-sizing:border-box}}body{{background:#f4f7f6;color:#17342e;font:16px/1.55 "Microsoft YaHei",sans-serif;margin:0}}
main{{max-width:1160px;margin:auto;padding:20px}}h1{{margin:.25em 0;font-size:30px}}h2{{font-size:19px}}section{{background:white;padding:14px 18px;
border:1px solid #d6e1dc;border-radius:8px;margin-top:14px;overflow:auto}}nav,ul{{display:flex;gap:6px 22px;flex-wrap:wrap}}ul{{padding:0;list-style:none}}
img{{max-width:100%;height:auto;display:block}}table{{border-collapse:collapse;font-size:14px}}th,td{{text-align:left;border-bottom:1px solid #d8e3df;padding:5px 9px}}a{{color:#07685d}}</style>
<link rel="stylesheet" href="../workspace_ui.css"><script defer src="../ui_words.js"></script><script defer src="../review_words.js"></script><script defer src="../ui_locale.js"></script>
<main><div style="display:flex;align-items:center;justify-content:space-between"><h1>GUV 正式统计</h1><button id="ui-language" type="button" lang="en" translate="no">English</button></div><p>{name} · 按视野和原始帧分别统计</p>
<nav>{link("../单球原图与轨迹.html", "返回复核")}{link("../单球原图与轨迹.html#review-expert", "高级设置")}</nav>
<section style="border-left:5px solid #276087"><h2>单球跨帧统计</h2>
<p>每个编号单独汇总入选且身份明确的帧。查看各项的均值、样本标准差（SD）和有效帧数。</p>
<nav><strong>{link(track_summary.PAGE, "按球号查看均值与 SD")}</strong>{link(FILES["tracks"], "单球尺寸 CSV")}{link(track_summary.CHANNELS, "单球通道 CSV")}</nav></section>
<section style="border-left:5px solid #087a69"><h2 title="按视野、帧和通道汇总入选数、直径、截面积与荧光。均值和样本标准差仅使用有效实测值。">入选组汇总 ⓘ</h2>
<p>每帧分别汇总这一帧的入选球，SD 表示球与球之间的差异。</p>
<nav>{sheet_link}<strong>{link("入选组趋势.html", "查看入选组趋势")}</strong><strong>{link("入选组逐帧汇总.csv", "下载逐帧汇总 CSV")}</strong></nav>
</section>
{overview}
{event_section}<section>{picture}</section><section><h2>明细与设置</h2><ul>{tables}</ul></section>{reference_section}
<section><h2>各视野统计与参数</h2><table><tr><th>视野编号</th><th>来源</th><th>视野</th><th>入组方式</th><th>实测等效直径范围</th><th>尺寸测量</th><th>追踪匹配</th><th>帧数</th>
<th title="同一编号在不同帧的入选记录分别计数。">入选记录数</th><th>身份明确观测数</th><th>尺寸实测数</th></tr>{"".join(rows)}</table>
<details><summary>统计规则与测量方法</summary><p>手动加入的编号保留所有实际观测，不再按大小、形态、稳定性或固定名额筛除。缺测帧留空，原有形态和稳定性判定保留。手动移除的编号不递补。具体名单见统计设置。</p>
<p>大小筛选使用正式实测等效直径，上下限均包含端点。任一限值启用时，缺少有效尺寸的观测不通过大小筛选。{membership_note}一颗对象可在多帧各计一次。</p>{ranking_note}
<p>固定对照帧仅在该帧按大小和形态选定编号，其他帧即使尺寸变化仍跟随入组编号。启用清晰筛选时，每帧均须通过形态判定。各视野采用的原始对照帧见上表，未单独指定的视野默认使用首个实际帧。</p>
<p>确认副本保留首次确认时的复核意见和收藏。若之后补充了记录，可从桌面重新生成分享 ZIP，带上最新意见与收藏。</p>
<p>尺寸图按各视野所选口径显示直径中位数和四分位区间。最佳拟合圆并跟随定位边界时，使用原图支持的圆直径和圆面积。逐球表另列独立闭合轮廓的实测值。缺少有效尺寸时直径和面积留空。未限定大小、固定入组后的跟踪帧或手动加入时，仍可保留该次观测。下方柱子给出尺寸实测数量。荧光表保留各通道单位、饱和及缺测状态。固定核心平均荧光只取随球心移动、半径由首次观测确定的中心圆。{escape(regions["description"]) + " 膜区减内部平均荧光差（原始）取同球同帧同通道的膜区原始值减去内部原始值，任一区无效时留空。旧项目未测的全轮廓内平均荧光留空。" if regions else "本项目未保存分区读数。"}</p></details>
</section></main></html>""",
        "utf8",
    )


def write_results(
    project_root,
    output_dir,
    *,
    clear_only,
    study=None,
    progress=lambda n, total, msg: None,
    cancel=lambda: None,
    prior_exclusions=None,
    sheet_roster=None,
):
    """Write the current smart run's automatic report to a new, atomic directory."""
    if type(clear_only) is not bool:
        raise ValueError("请选择是否只统计清晰单球")

    def check():
        if cancel():
            from guvstudio.core.models import Cancelled

            raise Cancelled("已取消统计")

    check()
    if study is None:
        study = load_project(project_root).study
    if study.get("previewOnly"):
        raise ValueError("请先完成全段分析")
    fields = study.get("fields") or []
    if not fields or any(f.get("cohortMode") != "all_frames" for f in fields):
        raise ValueError("需要完整逐帧识别的数据才能生成智能统计")
    if len({f["key"] for f in fields}) != len(fields):
        raise ValueError("项目包含重复视野编号")
    options = study.get("simpleAnalysis") or {}
    excluded = normalize_exclusions(options.get("excludedIds", {}), fields)
    if prior_exclusions is None:
        prior_exclusions = excluded
    clear_strictness = saved_clarity(study)
    stability = saved_stability(study)
    top_n = validate_limit(options.get("topN"))
    cohort = normalize_cohort(options.get("cohort"), fields)
    included = normalize_inclusions(options.get("includedIds", {}), fields, cohort, excluded)
    fields = [analysis_window(field, cohort) for field in fields]
    final = Path(output_dir).resolve()
    if final.exists():
        raise FileExistsError("统计目录已存在，请选择新目录")
    final.parent.mkdir(parents=True, exist_ok=True)
    total = sum(len(f["frames"]) for f in fields)
    done = 0

    def advance(key, t):
        nonlocal done
        done += 1
        progress(done, total, f"{key} · 第 {t} 帧统计")

    reports = []
    plots = []
    masks = normalize_frames(options.get("excludedObservations", {}), study["fields"])
    from guvstudio.project.staging import staged_directory

    with staged_directory(final, check) as stage:
        with ExitStack() as stack:
            writers = {
                "roster": sheet_roster,
                "selected": {},
                "locked": {},
                "reasons": {},
                "masks": {k: set(v) for k, v in masks.items()},
                "has_regions": any(f.get("regionFluorescence") for f in fields),
            }
            summary = writers["track_summary"] = track_summary.TrackReport(
                stage, stack, regions=writers["has_regions"], shapes=options.get("shapeMode", "basic") != "off"
            )
            for key, name in FILES.items():
                writer = csv.writer(
                    stack.enter_context((stage / name).open("x", encoding="utf-8-sig", newline=""))
                )
                extra = (
                    ["目标固定编号数", "实际固定编号数", "本帧固定组缺少合格观测数"]
                    if key == "counts" and top_n is not None
                    else []
                )
                if key in ("counts", "observations"):
                    extra.extend(["清晰筛选档位", "稳定性筛选档位"])
                if key == "observations":
                    extra.append("稳定筛选依据")
                    if writers["has_regions"]:
                        extra.extend("主通道" + region_signal.HEADERS[j] for j in fluor.ZONE_OFFSETS)
                if key == "counts":
                    extra.extend(["稳定暂缓数", "其他未入选数"])
                    if top_n is not None:
                        extra.extend(["优选规则", "本视野可排名编号数", "自动入选编号数"])
                if key == "signals" and writers["has_regions"]:
                    extra.extend(
                        [
                            *region_signal.HEADERS,
                            region_signal.DELTA,
                            *region_signal.WIDTH_HEADERS,
                        ]
                    )
                if key in ("observations", "signals") and any(
                    fr.get("manualContours") for f in fields for fr in f["frames"]
                ):
                    writers["contour_source"] = True
                    extra.append("轮廓来源")
                writer.writerow([*HEADERS[key], *extra])
                writers[key] = writer
            if top_n is not None:
                writers["ranking"] = csv.writer(
                    stack.enter_context((stage / AUDIT_NAME).open("x", encoding="utf-8-sig", newline=""))
                )
                writers["ranking"].writerow(AUDIT_HEADERS)
            for field in fields:
                check()
                key = field["key"]
                r, points = _write_field(
                    field,
                    clear_only,
                    writers,
                    advance,
                    check,
                    membership_frame(cohort, key),
                    top_n,
                    clear_strictness,
                    stability,
                    set(excluded.get(key, ())),
                    prior_exclusions.get(key, ()),
                    set(included.get(key, ())),
                    quality=options.get("quality"),
                )
                reports.append(r)
                plots.append(points)
        check()
        summary.publish(stage)
        from guvstudio.reporting.selected_group import write_group

        progress(total, total, "汇总入选组的逐帧尺寸和荧光")
        write_group(stage, check, fields)
        _frame_counts(stage, fields, clear_strictness, check, sheet_roster)
        if sheet_roster is not None:
            # An anchor may remove early frames from the report but never from
            # the saved acquisition. Preserve alignment on the original timeline.
            for field in study["fields"]:
                frames = sheet_roster[field["key"]]
                sheet_roster[field["key"]] = [frames.get(fr["sourceFrame"]) for fr in field["frames"]]
        from guvstudio.reporting.reference_export import selected_references

        references = selected_references(project_root, stage, FILES["observations"], fields, check)
        events = size_events.settings(options.get("eventDetection"))
        event_counts = None
        if events:
            progress(total, total, "检测连续尺寸变化与邻球协同候选")
            event_counts = size_events.write_events(stage, fields, events, check)
        progress(total, total, "生成逐帧数量与尺寸分布图")
        label = "固定编号入选" if top_n is not None else ("清晰单球" if clear_only else "入选候选")
        if included or (stability == "trajectory" and clear_only):
            label = "最终入选"
        chart_reports = []
        for r in reports:
            title = r["label"]
            sel = r["selection"]
            if sel["mode"] == "since":
                title += f" · 从第 {sel['statisticsStartFrame']} 帧起逐帧统计"
            if sel["mode"] == "forward":
                title += f" · 起始第 {sel['referenceFrame']} 帧（{sel['referenceCount']} 个编号）"
            if sel["mode"] == "reference":
                title += f" · 对照第 {sel['referenceFrame']} 帧（{sel['referenceCount']} 个编号）"
            if top_n is not None:
                title += f" · {ranking_rule.label(top_n)} · 入选 {sel['selectedTrackCount']} 条"
            if r["sizeMethod"] == "最佳拟合圆":
                title += " · 最佳拟合圆"
            if stability != "off":
                title += f" · 稳定性{STABILITY_LABELS[stability]}"
            chart_reports.append(dict(r, label=title, stabilityCounts=stability != "off"))
        figures = _figures(stage, chart_reports, plots, check, selection_label=label)
        from guvstudio.reporting.longitudinal import write_changes
        from guvstudio.reporting.shape_report import write_shapes

        shape_mode = options.get("shapeMode", "basic")
        if shape_mode not in ("off", "basic", "cluster"):
            raise ValueError("形状分析选项无效")
        shape_section = ""
        if shape_mode != "off":
            progress(total, total, "汇总入选轮廓")
            write_shapes(stage, fields, check, writers["selected"])
        if shape_mode == "cluster":
            from guvstudio.reporting.shape_analysis import VERSION, analyze

            shape_section = analyze(stage, fields, writers["selected"], check, progress, acquisition=study["fields"])
        progress(total, total, "汇总同号配对与采集条件")
        overview = shape_section + write_changes(stage, fields, writers, cohort, check, options)
        if any(f.get("brightfield") is not None and f.get("brightfield") == f.get("primary") for f in fields):
            overview = (
                "<p><strong>仅明场的视野</strong>　强度列记录明场灰度，反映透射图像的明暗。"
                "为兼容旧表保留通用列名，请勿将这些数值当作染料荧光或与荧光混合比较。</p>"
                + overview
            )
        _write_index(
            stage,
            reports,
            figures,
            clear_only,
            top_n,
            clear_strictness,
            stability,
            events,
            event_counts,
            region_method(fields),
            references,
            overview=overview,
            has_sheet=sheet_roster is not None,
            has_acquisition=(final.parent / "results" / "成像参数.csv").is_file()
            and final.parent == Path(project_root).resolve(),
            quality=options.get("quality"),
        )
        with (stage / "统计设置.json").open("x", encoding="utf8") as handle:
            json.dump(
                dict(
                    version=3,
                    observationCountVersion=1,
                    morphologyVersion=1,
                    shapeMode=shape_mode,
                    **(dict(clusterVersion=VERSION) if shape_mode == "cluster" else {}),
                    groupSummaryVersion=2 if writers["has_regions"] else 1,
                    trackSummaryVersion=track_summary.VERSION,
                    trackSummary=track_summary.RULE,
                    study=study.get("study"),
                    stage=options.get("stage"),
                    confirmedFrom=options.get("confirmedFrom"),
                    excludedIds=excluded,
                    includedIds=included,
                    excludedObservations=masks,
                    **(
                        dict(eventDetection=events, eventCounts=event_counts, eventMethod=size_events.RULE)
                        if events
                        else {}
                    ),
                    manualSelection=(
                        "手动加入保留统计窗口内该编号的已有观测，单帧排除仍生效。"
                        "已入选的观测不重复计数，缺测不补。手动加入可超过自动名额，"
                        "手动移除按整个编号排除，不递补。两项均不改变自动排名。"
                    ),
                    clearOnly=clear_only,
                    clearStrictness=clear_strictness,
                    stability=stability,
                    topN=top_n,
                    cohort=cohort,
                    strategy=options.get("strategy") or {},
                    relink=options.get("relink", {"enabled": False}),
                    relinkPreset=name_for(options.get("relink", {"enabled": False})),
                    trackingStrength=relink_level(options.get("relink", {"enabled": False})),
                    fields=reports,
                    figures=figures,
                    selectedReferenceCsv=references,
                    **(
                        {
                            "trackRanking": quality_rules.method(METHOD, options.get("quality")),
                            "selectionRule": dict(zip(("mode", "value"), ranking_rule.parts(top_n), strict=True)),
                            "selectionMethod": ranking_rule.note(top_n),
                            "quality": quality_rules.normalize(options.get("quality")),
                        }
                        if top_n is not None
                        else {}
                    ),
                    counts=(
                        "先按统计时间窗内的同号实测判断稳定段。逐帧按当帧大小，固定对照群仅在对照帧定大小与成员。启用时稳定暂缓与其他未入选分别计数。"
                        if stability != "off"
                        else "优选名单只计合格观测，缺帧不补位。全场按当帧直径筛选，固定入组只检查入组帧的直径。"
                        if top_n is not None
                        else "逐帧模式按当帧实测等效直径闭区间筛选；对照帧固定编号模式按对照帧大小和形态确定成员。各帧继续应用清晰开关。待定身份计入当帧总数。"
                    ),
                    sizeSelection=SIZE_SELECTION,
                    sizes="按各视野记录的尺寸口径，圆拟合或闭合轮廓的实测直径与截面积均有效才计入分布。面积为二维截面积。",
                    stable=(
                        STABILITY_METHOD[stability] + " 单帧保留合格实测，稳定性无法判断。"
                        if stability != "off"
                        else "本帧及至少一侧相邻原始帧均为该固定编号的合格观测。"
                        if top_n is not None
                        else "本帧入选且身份明确，至少一侧相邻原始帧同号、身份亦明确，邻帧适用相同形态条件、允许大小变化。"
                    ),
                    regionFluorescence=region_method(fields),
                    **({"regionPolicy": options["regionPolicy"]} if options.get("regionPolicy") else {}),
                    **(
                        {"regionCalibration": options["regionCalibration"]}
                        if options.get("regionCalibration")
                        else {}
                    ),
                    signals="固定核心平均荧光取母项目首次观测确定的中心圆。分区取各自掩膜内的像素均值。扣背景值为原始值减同帧同通道的外部背景P20。饱和、缺测或未保存时留空。",
                ),
                handle,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
    return final
