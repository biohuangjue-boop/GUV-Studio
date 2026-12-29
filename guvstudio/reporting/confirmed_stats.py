"""Publish measurements for explicitly confirmed fields and tracking variants."""

import csv
import json
import math
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime
from html import escape
from pathlib import Path
from statistics import median

import numpy as np

from guvstudio.measurement import region_signal
from guvstudio.measurement.size import final_size, in_range, valid_size
from guvstudio.measurement.validity import core_valid
from guvstudio.reporting import fluorescence as fluor
from guvstudio.reporting import track_summary
from guvstudio.reporting.plot_lock import serialize_plots
from guvstudio.selection.clear_rules import evaluate
from guvstudio.selection.clear_rules import saved as saved_clarity
from guvstudio.selection.postselection import SelectionSpec, load_project
from guvstudio.selection.shape_quality import REASONS

FILES = {
    "counts": "逐帧单球计数.csv",
    "raw": "逐球原始观测.csv",
    "clear": "有效清晰单球观测.csv",
    "tracks": "逐球轨迹简表.csv",
    "signals": "逐观测通道荧光.csv",
    "distributions": "尺寸分布.csv",
    "exclusions": "排除原因.csv",
}
LABELS = {
    **REASONS,
    "missing_shape": "缺少形态证据",
    "shape_rejected": "未通过清晰单球判定",
    "provisional": "身份待定",
    "outside_size": "实测等效直径超出范围",
    "missing_diameter": "缺少用于筛选的实测等效直径",
    "not_reference": "未在对照帧入组",
    "no_neighbor": "没有相邻原始帧的清晰确定同号实测",
    "single_frame": "单帧无法验证稳定性",
    "missing_measured_size": "缺少可用于尺寸分布的实测轮廓直径或面积",
}
ROI_LABELS = {
    "first_observation_core": "母项目首次观测确定的固定核心",
    "observation_core": "当前观测轮廓限定的核心",
}
COMMON = ["视野编号", "源文件", "视野", "确认方案"]
OBS_HEADER = COMMON + [
    "原始帧",
    "时间(min)",
    "GUV编号",
    "中心X(px)",
    "中心Y(px)",
    "原始检测直径",
    "实测等效直径",
    "实测截面积",
    "尺寸单位",
    "实测边界",
    "形态清晰",
    "身份待定",
    "范围或对照组内",
    "符合所选复核筛选",
    "清晰且身份明确",
    "稳定单球",
    "排除或待核原因",
    "核心取样口径",
    "固定核心半径",
    "主通道",
    "主通道" + fluor.CORE_RAW,
    "强度单位",
]
HEADERS = {
    "raw": OBS_HEADER,
    "clear": OBS_HEADER,
    "counts": COMMON
    + [
        "原始帧",
        "时间(min)",
        "全场原始实测数",
        "范围或对照组内实测数",
        "符合所选复核筛选数",
        "形态清晰单球数",
        "其中身份待定数",
        "清晰且身份明确数",
        "其中稳定单球数",
        "稳定性可判定",
        "清晰且身份明确的尺寸实测数",
        "稳定单球尺寸实测数",
        "清晰确定实测直径P25",
        "清晰确定实测直径中位数",
        "清晰确定实测直径P75",
        "对照组编号数",
        "对照编号本帧缺测数",
        "尺寸单位",
    ],
    "tracks": COMMON
    + [
        "GUV编号",
        "首次实测帧",
        "末次实测帧",
        "原始实测帧数",
        "范围或对照组内帧数",
        "清晰且身份明确帧数",
        "稳定单球帧数",
        "原始实测尺寸帧数",
        "原始实测直径中位数",
        "原始实测截面积中位数",
        "清晰实测尺寸帧数",
        "清晰实测直径中位数",
        "清晰实测截面积中位数",
        "稳定实测尺寸帧数",
        "稳定实测直径中位数",
        "稳定实测截面积中位数",
        "尺寸单位",
        *("清晰" + label for label in track_summary.SIZE_COLUMNS),
    ],
    "signals": COMMON
    + [
        "原始帧",
        "GUV编号",
        "清晰且身份明确",
        "稳定单球",
        "通道编号",
        "通道名",
        *fluor.CORE_HEADERS,
        *fluor.CORE_STATUS,
        "强度单位",
        "核心取样口径",
        "固定核心半径",
        "尺寸单位",
        *region_signal.HEADERS,
    ],
    "distributions": COMMON
    + [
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
    "exclusions": COMMON + ["原始帧", "原因代码", "原因", "观测次数"],
}


def _manifest(project):
    path = project.root / "data/review_variants.js"
    if not path.is_file():
        return {}
    text = path.read_text("utf-8-sig").strip()
    prefix = "window.GUV_REVIEW_VARIANTS="
    if not text.startswith(prefix):
        raise ValueError("无法识别复核方案清单")
    result, end = json.JSONDecoder().raw_decode(text, len(prefix))
    if text[end:].strip() not in ("", ";") or not isinstance(result, dict):
        raise ValueError("复核方案清单格式异常")
    return result


def _open(path):
    project = load_project(path)
    manifest = _manifest(project)
    if any(d.get("previewOnly") for d in (project.study, manifest)):
        raise ValueError("试算预览包不能作为正式统计项目，请先运行完整分析")
    project_id = manifest.get("projectId") or next(
        (project.study[k] for k in ("projectId", "id", "studyId", "study") if project.study.get(k)), None
    )
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("项目缺少可匹配的标识")
    return project, manifest, project_id


def default_selections(project_root, field_keys=None):
    """Use the mother variant only for a user's explicitly requested default confirmation."""
    project, _, project_id = _open(project_root)
    lookup = {f["key"]: f for f in project.fields}
    keys = list(lookup) if field_keys is None else list(field_keys)
    if not keys or len(set(keys)) != len(keys) or any(k not in lookup for k in keys):
        raise ValueError("请选择有效且不重复的视野")
    selections = []
    for key in keys:
        f = lookup[key]
        lo, hi = f.get("smartSizeRange") or (0, 0)
        selections.append(
            dict(
                kind="guv-review-selection",
                version=1,
                projectId=project_id,
                fieldKey=key,
                variantKey="baseline",
                diameterMin=lo or None,
                diameterMax=hi or None,
                unit=f["spatialUnit"],
                clearOnly=True,
                clearStrictness=saved_clarity(project.study),
                mode="all",
                referenceFrame=f["frames"][0]["sourceFrame"],
            )
        )
    return selections


def _validate(project, manifest, project_id, selections):
    if not isinstance(selections, (list, tuple)) or not selections:
        raise ValueError("至少需要一份逐视野的确认设置")
    fields = {f["key"]: f for f in project.fields}
    seen = set()
    output = []
    for s in selections:
        if (
            not isinstance(s, dict)
            or s.get("kind") != "guv-review-selection"
            or type(s.get("version")) is not int
            or s["version"] != 1
        ):
            raise ValueError("无法识别所选确认记录")
        if s.get("previewOnly") or s.get("projectId") != project_id:
            raise ValueError("确认记录来自另一个项目或试算预览")
        k = s.get("fieldKey")
        if not isinstance(k, str) or k not in fields or k in seen:
            raise ValueError("所选视野无效或已重复选择")
        seen.add(k)
        f = fields[k]
        if (
            s.get("unit") != f.get("spatialUnit")
            or s["unit"] not in ("µm", "px")
            or s.get("mode") not in ("all", "reference")
            or type(s.get("clearOnly")) is not bool
        ):
            raise ValueError(f"{k} 的单位或筛选模式与项目不匹配")
        if any(
            k not in s or (s[k] is not None and type(s[k]) not in (int, float))
            for k in ("diameterMin", "diameterMax")
        ):
            raise ValueError("确认记录应包含数值直径上下限或空值")
        spec = SelectionSpec(
            mode="reference" if s["mode"] == "reference" else "per_frame",
            minimum=s["diameterMin"],
            maximum=s["diameterMax"],
            reference_frame=s["referenceFrame"],
            clear_only=s["clearOnly"],
            clear_strictness=s.get("clearStrictness", saved_clarity(project.study)),
        )
        numbers = [fr["sourceFrame"] for fr in f["frames"]]
        if (
            not numbers
            or len(set(numbers)) != len(numbers)
            or numbers != sorted(numbers)
            or spec.reference_frame not in numbers
        ):
            raise ValueError(f"{k} 的原始帧序列或对照帧无效")
        variants = {v["key"]: v for v in manifest.get("fields", {}).get(k, {}).get("variants", [])}
        variants.setdefault(
            "baseline",
            dict(
                key="baseline",
                label="母项目原结果",
                settings={
                    k: f.get(k)
                    for k in (
                        "candidateMode",
                        "outlineMethod",
                        "areaBoundary",
                        "areaBoundaryLabel",
                        "trackingProfile",
                        "smartLocator",
                    )
                },
            ),
        )
        if s.get("variantKey") not in variants:
            raise ValueError(f"{k} 没有保存所选复核方案")
        output.append((f, variants, dict(s, clearStrictness=spec.clear_strictness), spec))
    return output


def _num(x, positive=False):
    if (
        isinstance(x, (int, float))
        and not isinstance(x, bool)
        and math.isfinite(x)
        and (not positive or x > 0)
    ):
        return x
    return None


@dataclass(frozen=True, slots=True)
class Observation:
    id: str
    x: float
    y: float
    detected: float | None
    provisional: bool
    quality: dict
    diameter: float | None
    area: float | None
    landmark: str
    signals: dict
    roi_mode: str
    roi_radius: float | None

    @property
    def clear(self):
        return self.quality.get("keep") is True


def _canonical(field, variants, key, check, clear_strictness="standard"):
    sequence = [f["sourceFrame"] for f in field["frames"]]

    def read(k, path=()):
        if k in path or k not in variants:
            raise ValueError("复核方案的轮廓来源缺失或循环引用")
        if k == "baseline":
            provisional = {i["id"] for i in field.get("openIdentity", []) if i.get("provisional")}
            result = {}
            for fr in field["frames"]:
                check()
                if any(len(o) <= 14 for o in fr["objects"]):
                    raise ValueError("母项目缺少逐球观测或形态证据，请从原图重新分析")
                result[fr["sourceFrame"]] = [
                    Observation(
                        o[0],
                        o[1],
                        o[2],
                        _num(o[23], True) if len(o) > 23 else None,
                        o[8] == "身份待定" or o[0] in provisional,
                        o[24] if len(o) > 24 and isinstance(o[24], dict) else {},
                        *final_size(o, field.get("circleSize") is True),
                        (o[14] if field.get("circleSize") or len(o) <= 22 else o[22]) or "",
                        o[13] or {},
                        "first_observation_core",
                        _num(o[3], True),
                    )
                    for o in fr["objects"]
                ]
            return result
        v = variants[k]
        frames = v.get("frames") or []
        if [fr.get("sourceFrame") for fr in frames] != sequence:
            raise ValueError("复核方案的原始帧与母项目不对应")
        result = {}
        reference = v.get("geometryKey")
        if reference == "baseline":
            raise ValueError("此旧复核方案只保存母项目轮廓。请从原图重新生成含精确尺寸与ROI的方案包。")
        parent = read(reference, (*path, k)) if reference else None
        for t, fr in zip(sequence, frames):
            check()
            if "assignments" in fr:
                pairs = fr["assignments"]
                if (
                    parent is None
                    or len(pairs) != len(parent[t])
                    or any(not isinstance(p, list) or len(p) != 2 or type(p[1]) is not bool for p in pairs)
                ):
                    raise ValueError("实际编号与原始候选的顺序或数量不一致")
                result[t] = [replace(o, id=p[0], provisional=p[1]) for o, p in zip(parent[t], pairs)]
            else:
                if not isinstance(fr.get("objects"), list):
                    raise ValueError("方案缺少逐帧实测候选")
                row = []
                for o in fr["objects"]:
                    if (
                        len(o) < 8
                        or not isinstance(o[7], dict)
                        or not {"area", "diameter", "quality", "roiMode"} <= o[7].keys()
                    ):
                        raise ValueError(
                            "此复核方案仅保存显示轮廓，请从原图重新生成含精确尺寸和定量证据的复核包。"
                        )
                    d = o[7]
                    if (
                        not isinstance(d["quality"], dict)
                        or type(o[5]) is not bool
                        or d["quality"].get("keep") is not o[4]
                        or d["roiMode"] != "observation_core"
                    ):
                        raise ValueError("复核方案缺少有效的身份、形态或ROI来源")
                    row.append(
                        Observation(
                            o[0],
                            o[1],
                            o[2],
                            _num(o[3], True),
                            o[5],
                            d["quality"],
                            *valid_size(d["diameter"], d["area"]),
                            d.get("landmark") or "",
                            d.get("signals") or {},
                            d["roiMode"],
                            _num(d.get("roiRadius"), True),
                        )
                    )
                result[t] = row
        return result

    frames = read(key)
    for rows in frames.values():
        ids = [o.id for o in rows]
        if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("同一帧中存在空号或重复编号")
    if any(frames.values()) and not any(
        type(o.quality.get("keep")) is bool for row in frames.values() for o in row
    ):
        raise ValueError("所选方案未保存清晰单球判定，请使用原图生成包含形态证据的项目")
    if clear_strictness != "standard":
        for t, rows in frames.items():
            check()
            frames[t] = [
                replace(o, quality={**o.quality, **evaluate(o.quality, clear_strictness)})
                if type(o.quality.get("keep")) is bool
                else o
                for o in rows
            ]
    return frames


def _in_range(o, spec):
    return in_range(o.diameter, spec.minimum, spec.maximum)


def _signal(o, channel):
    a = o.signals.get(str(channel))
    if not isinstance(a, list) or len(a) < 8:
        return [None] * 6 + ["未保存该观测的通道定量"]
    raw, med, bg, net, _, saturation, pixels, status = a[:8]
    good = core_valid(a, o.roi_radius)
    if not good and status == "实测":
        status = "饱和或缺少可验证的ROI及量化信息"
    return [
        _num(raw) if good else None,
        _num(med) if good else None,
        _num(bg),  # Shared exterior background remains valid when only the core is unavailable.
        _num(net) if good else None,
        _num(saturation),
        _num(pixels),
        status,
    ]


def _yn(v):
    return "是" if v else "否"


def _bins(values):
    arr = np.asarray(values, dtype=float)
    if not len(arr):
        return None
    low, high = np.min(arr), np.max(arr)
    if low == high:
        delta = max(float(low) * 0.025, 1e-8)
        return np.array([max(0.0, low - delta), high + delta])
    q1, q3 = np.percentile(arr, [25, 75])
    width = 2 * (q3 - q1) / np.cbrt(len(arr))
    n = (high - low) / width if width > 0 else np.sqrt(len(arr))
    return np.linspace(low, high, int(np.clip(np.ceil(n), 1, 30)) + 1)


def _distribution(writer, common, unit, by_frame, per_id, check, *, primary="clear", labels=None):
    combined = {
        label: [value for v in by_frame.values() for value in v[label]] for label in (primary, "stable")
    }
    samples = [(t, "按帧", name, val) for t, obs in by_frame.items() for name, val in obs.items()]
    samples += [(None, "汇总", name, val) for name, val in combined.items()]
    id_values = [(median(v[0]), median(v[1])) for v in per_id.values() if v[0]]
    samples.append((None, "汇总", "ids", id_values))
    if labels is None:
        labels = {"clear": "清晰且身份明确的观测", "stable": "稳定单球观测", "ids": "每个稳定编号的中位数"}
    for coord, name, units in ((0, "等效直径", unit), (1, "截面积", unit + "²")):
        edges = _bins([pair[coord] for pair in combined[primary]])
        for t, scope, key, vals in samples:
            check()
            counts = np.histogram([p[coord] for p in vals], bins=edges)[0] if edges is not None else []
            if not len(counts):
                writer.writerow([*common, scope, t, labels[key], name, units, None, None, None, 0, 0])
            else:
                for j, count in enumerate(counts):
                    writer.writerow(
                        [
                            *common,
                            scope,
                            t,
                            labels[key],
                            name,
                            units,
                            edges[j],
                            edges[j + 1],
                            _yn(j == len(counts) - 1),
                            int(count),
                            len(vals),
                        ]
                    )


def _write_field(field, variants, s, spec, writers, check, advance):
    frames = _canonical(
        field, variants, s["variantKey"], check, spec.clear_strictness if spec.clear_only else "standard"
    )
    source = field.get("source", "")
    common = [field["key"], source, field.get("label", ""), s["variantKey"]]
    unit, signal_unit = field["spatialUnit"], field.get("signalUnit", "")
    channels = field.get("channels") or []
    primary = field.get("primary")
    names = {c["id"]: c["name"] for c in channels}
    label = field.get("egfpLabel") or names.get(primary, "")
    if primary is None:
        primary = next((k for k, v in names.items() if v == label), None)
    metadata = {fr["sourceFrame"]: fr for fr in field["frames"]}
    reference = None
    if spec.mode == "reference":
        reference = {
            o.id
            for o in frames[spec.reference_frame]
            if _in_range(o, spec) and (not spec.clear_only or o.clear)
        }
    good_ids = {t: {o.id for o in rows if o.clear and not o.provisional} for t, rows in frames.items()}
    across = writers.get("track_summary")
    if across:
        across.start(field)
    counts, sizes, tracks, stable_sizes = [], {}, {}, defaultdict(lambda: ([], []))
    raw_sizes, clear_sizes = defaultdict(list), defaultdict(list)
    outcome = Counter()
    code_labels = {**LABELS, **(field.get("shapeQuality") or {}).get("reasons", {})}
    for t, objs in frames.items():
        check()
        neighbors = good_ids.get(t - 1, set()) | good_ids.get(t + 1, set())
        can_assess = t - 1 in frames or t + 1 in frames
        fc = Counter()
        reasons = Counter()
        held = set()
        sizes[t] = {"clear": [], "stable": []}
        minute = metadata[t].get("minute")
        for index, o in enumerate(objs):
            if reference is not None and o.id not in reference:
                reasons["not_reference"] += 1
                continue
            held.add(o.id)
            scope = reference is not None or _in_range(o, spec)
            preview = scope and (not spec.clear_only or o.clear)
            clear = scope and o.clear
            eligible = clear and not o.provisional
            stable = eligible and o.id in neighbors
            codes = []
            if not scope:
                codes.append("missing_diameter" if o.diameter is None else "outside_size")
            if not o.clear:
                codes.extend(
                    o.quality.get("reasons")
                    or ["shape_rejected" if type(o.quality.get("keep")) is bool else "missing_shape"]
                )
            if o.provisional:
                codes.append("provisional")
            if eligible and not stable:
                codes.append("no_neighbor" if can_assess else "single_frame")
            measured = o.diameter is not None and o.area is not None
            if eligible and not measured:
                codes.append("missing_measured_size")
            reasons.update(dict.fromkeys(codes, 1))
            fc.update(
                dict(
                    scope=int(scope),
                    preview=int(preview),
                    clear=int(clear),
                    ambiguous=int(clear and o.provisional),
                    eligible=int(eligible),
                    stable=int(stable),
                )
            )
            if o.id not in tracks:
                tracks[o.id] = [t, t, 0, 0, 0, 0]
            rec = tracks[o.id]
            rec[1] = t
            for j, value in enumerate((True, scope, eligible, stable), 2):
                rec[j] += int(value)
            # The exact independent formal contour is required for size distributions.
            # Missing edge measurements leave sizes empty but do not erase a real observation.
            if measured:
                raw_sizes[o.id].append((o.diameter, o.area))
            if eligible and measured:
                sizes[t]["clear"].append((o.diameter, o.area))
                clear_sizes[o.id].append((o.diameter, o.area))
                if stable:
                    sizes[t]["stable"].append((o.diameter, o.area))
                    stable_sizes[o.id][0].append(o.diameter)
                    stable_sizes[o.id][1].append(o.area)
            main_value = _signal(o, primary)[0] if primary is not None else None
            roi = ROI_LABELS[o.roi_mode]
            row = [
                *common,
                t,
                minute,
                o.id,
                o.x,
                o.y,
                o.detected,
                o.diameter,
                o.area,
                unit,
                o.landmark,
                _yn(o.clear),
                _yn(o.provisional),
                _yn(scope),
                _yn(preview),
                _yn(eligible),
                _yn(stable),
                "；".join(code_labels.get(k, k) for k in codes),
                roi,
                o.roi_radius,
                label,
                main_value,
                signal_unit,
            ]
            writers["raw"].writerow(row)
            if eligible:
                writers["clear"].writerow(row)
            entry = across.record(o, t) if across and clear else None
            for c in channels:
                core = _signal(o, c["id"])
                # Never attach a parent's regions to a differently measured variant.
                zones = region_signal.from_observation(
                    metadata[t]["objects"][index] if o.roi_mode == "first_observation_core" else (), c["id"]
                )
                if entry is not None:
                    entry.signal(c["id"], core, zones)
                writers["signals"].writerow(
                    [
                        *common,
                        t,
                        o.id,
                        _yn(eligible),
                        _yn(stable),
                        c["id"] + 1,
                        c["name"],
                        *core,
                        signal_unit,
                        roi,
                        o.roi_radius,
                        unit,
                        *zones,
                    ]
                )
        for code, n in sorted(reasons.items()):
            writers["exclusions"].writerow([*common, t, code, code_labels.get(code, code), n])
        diameters = [d for d, _ in sizes[t]["clear"]]
        quartiles = np.percentile(diameters, [25, 50, 75]).tolist() if diameters else [None] * 3
        writers["counts"].writerow(
            [
                *common,
                t,
                minute,
                len(objs),
                fc["scope"],
                fc["preview"],
                fc["clear"],
                fc["ambiguous"],
                fc["eligible"],
                fc["stable"],
                _yn(can_assess),
                len(sizes[t]["clear"]),
                len(sizes[t]["stable"]),
                *quartiles,
                len(reference) if reference is not None else None,
                len(reference - held) if reference is not None else None,
                unit,
            ]
        )
        counts.append([t, fc["clear"], fc["eligible"], fc["stable"], len(diameters), *quartiles])
        outcome.update(fc)
        advance(t)
    for id_, rec in tracks.items():
        values = stable_sizes.get(id_)
        summary = []
        for subset in (raw_sizes.get(id_, []), clear_sizes.get(id_, [])):
            summary.extend(
                [
                    len(subset),
                    median(p[0] for p in subset) if subset else None,
                    median(p[1] for p in subset) if subset else None,
                ]
            )
        writers["tracks"].writerow(
            [
                *common,
                id_,
                *rec,
                *summary,
                len(values[0]) if values else 0,
                median(values[0]) if values else None,
                median(values[1]) if values else None,
                unit,
                *(across.sizes(id_) if across else (None,) * 4),
            ]
        )
    if across:
        across.finish(check)
    _distribution(writers["distributions"], common, unit, sizes, stable_sizes, check)
    return dict(
        selection=s,
        settings=variants[s["variantKey"]].get("settings", {}),
        variantLabel=variants[s["variantKey"]].get("label", s["variantKey"]),
        source=source,
        frames=len(frames),
        referenceMembers=sorted(reference) if reference is not None else None,
        totals=dict(outcome),
        rawTracks=len(tracks),
        stableTracks=sum(v[5] > 0 for v in tracks.values()),
    ), counts


@serialize_plots
def _figures(stage, reports, plotted, check, *, selection_label=None):
    from matplotlib import rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from guvstudio.reporting.fonts import report_fonts

    family = report_fonts()
    paths = []
    with rc_context({"font.family": family, "axes.unicode_minus": False, "font.size": 9}):
        for offset in range(0, len(reports), 3):
            check()
            batch = reports[offset : offset + 3]
            fig = Figure(figsize=(11.0, 1.1 + 2.9 * len(batch)), layout="constrained", facecolor="white")
            FigureCanvasAgg(fig)
            grid = fig.add_gridspec(len(batch), 2, width_ratios=[1.12, 1.0])
            title = "已确认视野的逐帧单球数与实测直径" if selection_label is None else "逐帧数量与实测直径"
            fig.suptitle(title, fontsize=15, weight="bold", x=0.03, ha="left")
            for j, r in enumerate(batch):
                ax = fig.add_subplot(grid[j, 0])
                rhs = grid[j, 1].subgridspec(2, 1, height_ratios=[3, 1])
                bx = fig.add_subplot(rhs[0, 0])
                nx = fig.add_subplot(rhs[1, 0], sharex=bx)
                sel = r["selection"]
                unit = sel["unit"]
                counts = plotted[offset + j]
                chart = []
                for row in counts:
                    if chart and row[0] > chart[-1][0] + 1:
                        chart.append([chart[-1][0] + 1, *[np.nan] * 7])
                    chart.append(row)
                a = np.asarray(chart, dtype=float)
                if r.get("stabilityCounts"):
                    series = [
                        (1, "#147c80", "入选", "-"),
                        (2, "#a15124", "稳定暂缓", "-"),
                        (3, "#687981", "其他未入选", "--"),
                    ]
                else:
                    series = [
                        (1, "#687981", selection_label or "形态清晰", "--"),
                        (2, "#147c80", "其中身份明确" if selection_label else "清晰且身份明确", "-"),
                        (3, "#a15124", "其中稳定", "-"),
                    ]
                for col, color, lab, style in series:
                    ax.plot(
                        a[:, 0],
                        a[:, col],
                        label=lab,
                        color=color,
                        linestyle=style,
                        linewidth=1.4,
                        marker="o" if len(a) <= 20 else None,
                        markersize=3,
                    )
                field_title = r["label"] if selection_label else r["variantLabel"]
                ax.set_title(sel["fieldKey"] + "  ·  " + field_title, loc="left", fontsize=10)
                ax.set(
                    xlabel="原始帧",
                    ylabel="数量" if selection_label else "单球数",
                    ylim=(0, max(1, np.nanmax(a[:, 1:4]) * 1.16)),
                )
                if len(counts) <= 8:
                    ax.set_xticks([row[0] for row in counts])
                ax.legend(fontsize=8, loc="best", ncol=3)
                if not np.isfinite(a[:, 6]).any():
                    bx.text(
                        0.5, 0.5, "没有可用的实测等效直径", ha="center", va="center", transform=bx.transAxes
                    )
                    bx.set_yticks([])
                else:
                    bx.fill_between(a[:, 0], a[:, 5], a[:, 7], color="#b9ddda")
                    if len(counts) <= 12:
                        good = np.isfinite(a[:, 6])
                        bx.vlines(a[good, 0], a[good, 5], a[good, 7], color="#71aaa9", lw=3)
                    bx.plot(a[:, 0], a[:, 6], "-o", ms=2.5, color="#176b6b")
                size_title = (selection_label or "清晰确定单球") + "的实测直径 · 中位数与四分位区间"
                bx.set_title(size_title, loc="left", fontsize=10)
                bx.set_ylabel("等效直径（" + unit + "）")
                bx.tick_params(labelbottom=False)
                nx.bar([row[0] for row in counts], [row[4] for row in counts], width=0.72, color="#78989a")
                nx.set_ylabel("实测 n")
                nx.set_xlabel("原始帧")
                nx.set_ylim(0, max(1.0, np.nanmax(a[:, 4]) * 1.15))
                if len(counts) <= 8:
                    nx.set_xticks([row[0] for row in counts])
                for axis in (ax, bx, nx):
                    axis.spines[["top", "right"]].set_visible(False)
                    axis.grid(axis="y", alpha=0.18)
                    axis.set_axisbelow(True)
            prefix = "逐帧计数与尺寸分布" if selection_label else "单球计数与尺寸分布"
            name = f"{prefix}_{len(paths) + 1:02d}.png"
            fig.savefig(stage / name, dpi=145)
            fig.clear()
            paths.append(name)
    return paths


def _index(stage, reports, figures):
    items = "".join(
        f'<li><a href="{escape(n, quote=True)}">{escape(n)}</a></li>'
        for n in [*FILES.values(), "确认设置与统计口径.json"]
    )
    summary = []
    for r in reports:
        sel = r["selection"]
        unit = sel["unit"]
        lo = sel["diameterMin"] or 0
        hi = sel["diameterMax"]
        limits = f"{lo:g}–{hi:g} {unit}" if hi else (f"≥ {lo:g} {unit}" if lo else f"不限（{unit}）")
        mode = f"对照第 {sel['referenceFrame']} 帧" if sel["mode"] == "reference" else "逐帧"
        cells = [
            sel["fieldKey"],
            r["source"],
            r["variantLabel"],
            mode,
            limits,
            r["frames"],
            r["totals"].get("eligible", 0),
            r["totals"].get("stable", 0),
            r["stableTracks"],
        ]
        summary.append("<tr>" + "".join("<td>" + escape(str(v)) + "</td>" for v in cells) + "</tr>")
    photos = "".join(f'<a href="{p}"><img src="{p}" alt="逐帧单球数与实测直径分布"></a>' for p in figures)
    (stage / "index.html").write_text(
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport"
 content="width=device-width,initial-scale=1"><title>已确认单球统计</title><style>body{margin:0;background:#f5f8f7;
 font:16px/1.6 system-ui,sans-serif;color:#17342f}main{max-width:1120px;margin:auto;padding:24px}section{padding:18px;
 background:white;border:1px solid #d9e2df;border-radius:7px;margin:14px 0;overflow:auto}h1,h2{line-height:1.25}
 h2{font-size:21px}td,th{border-bottom:1px solid #dde5e2;text-align:left;padding:.35em .65em}table{border-collapse:collapse}
 a{color:#126d68}img{max-width:100%;height:auto}ul{columns:2}</style><main><a href="../使用说明.html#files" target="_blank" rel="noopener noreferrer">使用说明 ↗</a><h1>已确认单球统计</h1>
 <section><a href="单球统计.html">按球号查看均值与 SD</a>　<a href="逐球轨迹简表.csv">尺寸 CSV</a>　<a href="单球通道统计.csv">通道 CSV</a></section>
 <section><table><thead><tr><th>视野</th><th>来源</th><th>确认方案</th><th>入组</th><th>实测等效直径范围</th><th>帧数</th>
 <th>清晰确定球帧数</th><th>稳定球帧数</th><th>稳定编号数</th></tr></thead><tbody>"""
        + "".join(summary)
        + "</tbody></table></section><section>"
        + photos
        + "</section><section><h2>数据文件</h2><ul>"
        + items
        + """</ul></section><section><h2>如何读这些数</h2><p>形态清晰数包括可以单独辨认、身份仍待核的观测。
 清晰且身份明确的观测进入有效简表。稳定单球还须在至少一侧相邻原始帧有同编号、清晰且身份明确的实测。
 支持帧允许尺寸变化。单帧可统计清晰单球，稳定性标为不可判定。球帧数逐帧累计，同一颗可贡献多次。</p>
 <p>对照模式只跟随对照帧入组编号，后续大小变化仍保留，对照编号本帧缺测另列。每个视野使用所选方案实际编号。
 尺寸分布使用实测轮廓；缺少实际尺寸的观测可计数，尺寸统计留空。分布表另给各稳定编号等权的中位数分布。
 通道表逐行注明核心取样口径。母项目采用固定核心，其他方案按当帧轮廓取核心。旧方案没有对应分区实测值时留空。原始平均荧光取区域内像素均值，扣背景值再减去同帧同通道的外部背景 P20。</p></section></main></html>""",
        encoding="utf8",
    )


def finalize(
    project_root, selections, destination, progress=lambda n, total, message: None, cancel=lambda: None
):
    """Publish a separate, atomic directory for the supplied field-specific confirmation records."""

    def check():
        if cancel():
            from guvstudio.core.models import Cancelled

            raise Cancelled("已取消最终单球统计")

    check()
    project, manifest, project_id = _open(project_root)
    chosen = _validate(project, manifest, project_id, selections)
    parent = Path(destination).expanduser().resolve()
    if parent == project.root or project.root in parent.parents:
        raise ValueError("请选择母项目以外的目录存放确认结果")
    check()
    parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    final = parent / f"GUV确认统计_{now:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}"
    total = sum(len(f["frames"]) for f, _, _, _ in chosen)
    done = 0
    from guvstudio.project.staging import staged_directory

    with staged_directory(final, check) as stage:
        reports, graphs = [], []
        # Variant packages may mix fixed circles with per-observation core apertures.
        baseline_only = all(s["variantKey"] == "baseline" for _, _, s, _ in chosen)
        with ExitStack() as stack:
            across = track_summary.TrackReport(stage, stack, regions=True, legacy=True, fixed=baseline_only)
            writers = {"track_summary": across}
            for key, file in FILES.items():
                writer = csv.writer(
                    stack.enter_context((stage / file).open("x", encoding="utf-8-sig", newline=""))
                )
                labels = HEADERS[key]
                if not baseline_only:
                    labels = [h.replace("固定核心", "核心") for h in labels]
                writer.writerow(labels)
                writers[key] = writer
            for f, variants, s, spec in chosen:

                def advance(t):
                    nonlocal done
                    done += 1
                    progress(done, total, f"{f['key']} · 已统计原始第 {t} 帧")

                check()
                report, graph = _write_field(f, variants, s, spec, writers, check, advance)
                reports.append(report)
                graphs.append(graph)
        check()
        across.publish(stage)
        progress(total, total, "生成计数与实测尺寸分布图")
        figures = _figures(stage, reports, graphs, check)
        provenance = dict(
            version=1,
            created=now.isoformat(timespec="seconds"),
            projectId=project_id,
            trackSummaryVersion=track_summary.VERSION,
            trackSummary="仅清晰且身份明确的有效观测。" + track_summary.RULE,
            sourceProject=project.root.name,
            fields=reports,
            figures=figures,
            rules=dict(
                cohort="逐帧模式每帧按实测等效直径闭区间筛选；对照模式只纳入对照帧按确认条件入组的编号。",
                clear="形态通过；身份待定单列。清晰且身份明确的观测单列有效简表。",
                stable="本帧清晰且身份明确，至少一侧相邻原始帧也有同号清晰且身份明确的实测。邻帧仅提供身份依据，尺寸可变化。",
                sizes="汇总使用确认几何的实测截面积和等效直径，两者齐全才进入分布；组区间左闭右开，末组包含上界。",
                signals="可定量绝对值要求实测、有ROI像素和半径且没有饱和；保留实际通道名、单位和ROI口径。",
                raw="对照模式原始简表限对照组编号，逐帧模式保留所选视野全部原始观测。未实测帧不填入逐球表。",
                exclusions="一条观测可有多项排除原因，原因次数不能加总为排除球数。",
            ),
        )
        (stage / "确认设置与统计口径.json").write_text(
            json.dumps(provenance, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
        )
        _index(stage, reports, figures)
    return final
