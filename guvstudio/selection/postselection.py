"""Filter cached, open-cohort observations and export a separate analysis directory."""

import csv
import json
import math
import uuid
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from statistics import median

from guvstudio.measurement import region_signal
from guvstudio.measurement.size import final_size
from guvstudio.measurement.validity import core_clipped, core_valid
from guvstudio.project.study import read_study
from guvstudio.reporting import fluorescence as fluor
from guvstudio.selection.clear_rules import evaluate
from guvstudio.selection.clear_rules import validate as validate_clarity


@dataclass(frozen=True)
class SelectionSpec:
    mode: str = "per_frame"
    metric: str = "measured"
    minimum: float | None = None
    maximum: float | None = None
    reference_frame: int = 1
    include_provisional: bool = True
    clear_only: bool = False
    clear_strictness: str = "standard"

    def __post_init__(self):
        validate_clarity(self.clear_strictness)
        if self.mode not in ("per_frame", "reference") or self.metric not in ("detected", "measured"):
            raise ValueError("未知的筛选模式或直径定义")
        for key in ("minimum", "maximum"):
            value = getattr(self, key)
            if value is None:
                continue
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("直径范围需为有限的非负数") from exc
            if isinstance(value, bool) or not math.isfinite(number) or number < 0:
                raise ValueError("直径范围需为有限的非负数")
            object.__setattr__(self, key, number if number else None)
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("直径上限必须大于或等于下限")
        if type(self.reference_frame) is not int or self.reference_frame < 1:
            raise ValueError("原始对照帧需为从 1 开始的整数")
        if not isinstance(self.clear_only, bool):
            raise ValueError("清晰单球开关需为布尔值")
        if not isinstance(self.include_provisional, bool):
            raise ValueError("身份待定开关需为布尔值")

    @property
    def bounded(self):
        return self.minimum is not None or self.maximum is not None


@dataclass(frozen=True)
class Project:
    root: Path
    study: dict
    fields: list
    warnings: tuple
    parameters: dict
    update_plan: dict | None = None


def load_project(path):
    """Accept the project directory, index.html, or offline data/study.js. Never execute script."""
    from guvstudio.project.manifest import STUDY, project_location

    folder, _ = project_location(Path(path).expanduser().resolve())
    source = folder / STUDY
    if not source.is_file():
        raise ValueError("该目录缺少 data/study.js")
    from guvstudio.records.submission import project_id

    project_id(folder)
    study = read_study(source)
    fields = study.get("fields", [])
    if not fields or any(f.get("cohortMode") != "all_frames" for f in fields):
        raise ValueError("此功能需要逐帧全场识别项目。固定队列项目只保存入组编号。")
    if len({f["key"] for f in fields}) != len(fields):
        raise ValueError("项目包含重复视野编号")
    parameters = {}
    notes = []
    params_path = folder / "分析参数.json"
    if params_path.is_file():
        with params_path.open(encoding="utf-8-sig") as handle:
            parameters = json.load(handle).get("parameters", {})
    if not study.get("fullProject"):
        notes.append("历史逐帧项目仅能筛选已保存的观测。有大小限制时，未获得可靠实测尺寸的观测不会入选。")
    used_size_range = (parameters.get("diameter_min", 0) or 0) > 0 or (
        parameters.get("diameter_max", 0) or 0
    ) > 0
    if parameters.get("size_filter") and used_size_range:
        notes.append("母项目已按大小筛选，重新筛选的范围限于当时保存的观测。")
    if parameters.get("frame_limit") or parameters.get("scene_limit"):
        notes.append("母项目设置了帧数或视野数限制，本次使用项目内已保存的帧与视野。")
    return Project(folder, study, fields, tuple(notes), parameters)


def _number(value):
    return (
        value
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        else None
    )


def _size(obj, index):
    if obj is None or len(obj) <= index:
        return None
    value = _number(obj[index])
    return value if value is not None and value > 0 else None


def shape_available(field):
    schema = field.get("shapeQuality") or {}
    if schema.get("version") != 1:
        return False
    # Versioned empty fields have zero observations. A legacy or incomplete
    # field with no valid decisions cannot claim its observations were assessed.
    saw_objects = False
    for frame in field["frames"]:
        for obj in frame["objects"]:
            saw_objects = True
            if len(obj) > 24 and isinstance(obj[24], dict) and type(obj[24].get("keep")) is bool:
                return True
    return not saw_objects


def _shape_reasons(obj, level="standard"):
    if len(obj) <= 24 or not isinstance(obj[24], dict) or type(obj[24].get("keep")) is not bool:
        return ("missing_evidence",)
    decision = evaluate(obj[24], level)
    if decision["keep"]:
        return ()
    codes = decision["reasons"]
    if not isinstance(codes, (list, tuple)):
        return ("shape_rejected",)
    return tuple(dict.fromkeys(str(k) for k in codes if k)) or ("shape_rejected",)


def shape_labels(field, codes):
    labels = {
        "missing_evidence": "该观测未保存形态证据",
        "shape_rejected": "未通过单球形态判定",
        **(field.get("shapeQuality") or {}).get("reasons", {}),
    }
    return [labels.get(k, k) for k in codes]


class FieldSelection:
    def __init__(self, field, spec):
        self.field = field
        self.spec = spec
        if spec.clear_only and not shape_available(field):
            raise ValueError(f"{field['key']} 未保存单球形态证据，请重新分析原始数据。")
        self.frames = {f["sourceFrame"]: f for f in field["frames"]}
        if len(self.frames) != len(field["frames"]):
            raise ValueError(f"{field['key']} 含重复原始帧号")
        self.provisional_ids = {p["id"] for p in field.get("openIdentity", []) if p.get("provisional")}
        self.reference = {}
        self.reference_status = {}
        self.reference_failures = {}
        if spec.mode == "reference":
            if spec.reference_frame not in self.frames:
                raise ValueError(f"{field['key']} · {field['label']} 没有原始第 {spec.reference_frame} 帧")
            for obj in self.frames[spec.reference_frame]["objects"]:
                decision = self.disposition(obj)
                self.reference_status[obj[0]] = decision
                if decision == "shape_excluded":
                    self.reference_failures[obj[0]] = _shape_reasons(obj, self.spec.clear_strictness)
                if decision == "selected":
                    self.reference[obj[0]] = obj

    def diameter(self, obj):
        if self.spec.metric == "detected":  # Explicit legacy exports only.
            return _size(obj, 23)
        return final_size(obj, self.field.get("circleSize") is True)[0]

    def provisional(self, obj):
        return obj[0] in self.provisional_ids or obj[8] == "身份待定"

    def disposition(self, obj):
        if not self.spec.clear_only and not self.spec.include_provisional and self.provisional(obj):
            return "uncertain"
        if self.spec.bounded:
            size = self.diameter(obj)
            if size is None:
                return "unmeasured"
            if self.spec.minimum is not None and size < self.spec.minimum:
                return "out_of_range"
            if self.spec.maximum is not None and size > self.spec.maximum:
                return "out_of_range"
        if self.spec.clear_only:
            if not self.spec.include_provisional and self.provisional(obj):
                return "uncertain"
            if _shape_reasons(obj, self.spec.clear_strictness):
                return "shape_excluded"
        return "selected"

    def preview(self, source_frame):
        """Return current objects plus missing fixed members, with one mutually exclusive status per row."""
        frame = self.frames.get(source_frame)
        if frame is None:
            raise ValueError(f"{self.field['key']} 没有原始第 {source_frame} 帧")
        counts = dict(
            observed=len(frame["objects"]),
            selected=0,
            selected_present=0,
            missing=0,
            unmeasured=0,
            out_of_range=0,
            uncertain=0,
            not_reference=0,
            missing_diameter=0,
        )
        counts.update(
            shape_excluded=0, shape_blocked=0, reference_shape=0, strict_accepted=0, size_eligible=0
        )
        rows = []
        seen = set()

        def add(id_, obj, status, tentative):
            diameter = self.diameter(obj)
            selected = status in ("selected", "missing", "shape_blocked")
            present = obj is not None
            anchor = self.reference.get(id_)
            codes = ()
            if self.spec.clear_only:
                codes = (
                    self.reference_failures.get(id_, ())
                    if status == "reference_shape"
                    else (_shape_reasons(obj, self.spec.clear_strictness) if present else ())
                )
            rows.append(
                dict(
                    id=id_,
                    object=obj,
                    diameter=diameter,
                    reference_diameter=self.diameter(anchor),
                    provisional=tentative,
                    selected=selected,
                    present=present,
                    status=status,
                    shape_reasons=codes,
                )
            )
            counts["missing_diameter"] += int(present and diameter is None)
            counts["selected"] += int(selected)
            counts["selected_present"] += int(selected and present)
            if status == "selected":
                counts["strict_accepted"] += 1
            else:
                counts[status] += 1
            if status == "shape_blocked":
                counts["shape_excluded"] += 1
            counts["size_eligible"] += int(status in ("selected", "shape_excluded", "shape_blocked"))

        for obj in frame["objects"]:
            id_ = obj[0]
            if id_ in seen:
                raise ValueError(f"{self.field['key']} 第 {source_frame} 帧有重复编号 {id_}")
            seen.add(id_)
            decision = (
                self.reference_status.get(id_, "not_reference")
                if self.spec.mode == "reference"
                else self.disposition(obj)
            )
            if self.spec.clear_only and self.spec.mode == "reference":
                if decision == "selected" and _shape_reasons(obj, self.spec.clear_strictness):
                    decision = "shape_blocked"
                elif decision == "shape_excluded" and source_frame != self.spec.reference_frame:
                    decision = "reference_shape"
            add(id_, obj, decision, self.provisional(obj))
        for id_, anchor in self.reference.items():
            if id_ not in seen:
                add(id_, None, "missing", self.provisional(anchor))
        return dict(source_frame=source_frame, rows=rows, counts=counts)


def prepare_field(field, spec):
    return FieldSelection(field, spec)


_DETAIL = [
    "视野编号",
    "源文件",
    "视野",
    "原始帧",
    "时间(min)",
    "GUV编号",
    "身份待定",
    "当帧定位",
    "中心X(px)",
    "中心Y(px)",
    "筛选口径的当帧直径",
    "对照帧筛选直径",
    "原始检测直径",
    "实测等效直径",
    "实测截面积",
    "主尺寸直径",
    "主尺寸面积",
    "独立闭合轮廓实测直径",
    "独立闭合轮廓实测截面积",
    "尺寸单位",
    "所选面积边界",
    "边缘状态",
    "定位来源",
    "固定核心半径",
    "主通道",
    *fluor.CORE_HEADERS,
    fluor.CORE_RATIO,
    "固定核心F₀",
    "固定核心F₀原始帧",
    *fluor.CORE_STATUS,
    "强度单位",
    *region_signal.HEADERS,
]
_SIGNALS = [
    "视野编号",
    "源文件",
    "视野",
    "原始帧",
    "时间(min)",
    "GUV编号",
    "通道编号",
    "通道名",
    "身份待定",
    "当帧定位",
    *fluor.CORE_HEADERS,
    fluor.CORE_RATIO,
    "固定核心F₀",
    "固定核心F₀原始帧",
    *fluor.CORE_STATUS,
    "强度单位",
    "固定核心半径",
    "尺寸单位",
    *region_signal.HEADERS,
]
_TOTALS = [
    "视野编号",
    "源文件",
    "视野",
    "原始帧",
    "时间(min)",
    "原始实测数",
    "本帧入选数",
    "入选有定位数",
    "入选缺测数",
    "当帧缺直径数",
    "因缺少筛选直径排除数",
    "范围外排除数",
    "身份待定排除数",
    "对照帧未观测数",
    "入选身份待定实测数",
    "入选主通道固定核心有效数",
    fluor.CORE_MAIN_MEDIAN,
    "主通道" + fluor.CORE_RATIO + "中位数",
    "正式直径中位数",
    "正式面积中位数",
    "尺寸单位",
    "强度单位",
    *("主通道" + col for col in fluor.REGION_MEDIAN_HEADERS),
]
_CHANNEL_TOTALS = [
    "视野编号",
    "源文件",
    "视野",
    "原始帧",
    "时间(min)",
    "通道编号",
    "通道名",
    "本帧入选数",
    "入选有定位数",
    "固定核心有效数",
    "固定核心达到编码上限数",
    fluor.CORE_RAW + "的中位数",
    fluor.CORE_NET + "的中位数",
    "有固定核心F/F₀数",
    fluor.CORE_RATIO + "中位数",
    "强度单位",
    *fluor.REGION_MEDIAN_HEADERS,
]
_MEMBERS = [
    "视野编号",
    "源文件",
    "视野",
    "GUV编号",
    "身份待定",
    "母项目首次观测帧",
    "首次入选帧",
    "末次入选帧",
    "入选有定位帧数",
    "入选缺测帧数",
    "对照帧",
    "对照帧筛选直径",
    "尺寸单位",
]


_SHAPE_STATUS = {
    "selected": "入选",
    "missing": "追踪缺测",
    "shape_excluded": "形态排除",
    "shape_blocked": "入组编号当帧形态排除",
    "reference_shape": "对照帧形态排除",
}
_SHAPE_EXTRA = ["严格统计状态", "形态原因代码", "形态原因"]
_SHAPE_COUNTS = [
    "大小入围数",
    "严格合格数",
    "形态排除数",
    "入组当帧形态排除数",
    "对照帧形态未入组当帧有定位数",
]
_REJECTIONS = [
    "视野编号",
    "源文件",
    "视野",
    "原始帧",
    "时间(min)",
    "GUV编号",
    "判定依据原始帧",
    "严格统计状态",
    "形态原因代码",
    "形态原因",
    "当帧筛选口径直径",
    "尺寸单位",
]


def _median(seq):
    return median(seq) if seq else None


def _stats(obj, cid):
    channels = obj[13] if obj is not None else {}
    return channels.get(str(cid)) if channels else None


def _valid_baseline(obj, cid):
    stats = _stats(obj, cid)
    return obj is not None and core_valid(stats, obj[3]) and stats[0] > 0


def _channel_values(obj, cid, baseline, anchor_frame, reference_mode, relative, clear_only=False):
    anchor = _stats(baseline, cid)
    f0 = anchor[0] if relative and _valid_baseline(baseline, cid) else None
    stats = _stats(obj, cid)
    if stats is None:
        status = "当帧未检出" if obj is None else "通道未保存"
        return [None, None, None, None, None, f0, anchor_frame, None, None, status]
    ratio = None
    good = core_valid(stats, obj[3])
    if relative and good and not reference_mode:
        ratio = _number(stats[4])
    elif relative and good and f0 is not None:
        if (
            _number(obj[3]) is not None
            and _number(baseline[3]) is not None
            and abs(obj[3] - baseline[3]) <= 1e-4
        ):
            value = stats[0] / f0
            ratio = math.floor(value * 1e6 + 0.5) / 1e6 if clear_only else round(value, 6)
    return [stats[0], stats[1], stats[2], stats[3], ratio, f0, anchor_frame, stats[5], stats[6], stats[7]]


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise InterruptedError("导出已取消")


def _write_field(selection, writers, cancel, progress):
    field, spec = selection.field, selection.spec
    key = field["key"]
    source = field.get("source", field.get("file", ""))
    name = field["label"]
    unit = field["spatialUnit"]
    signal_unit = field["signalUnit"]
    relative = field.get("relative", True)
    primary = field["primary"]
    reference_mode = spec.mode == "reference"
    members = {}
    first = {}
    first_valid = {}
    for frame in field["frames"]:
        for o in frame["objects"]:
            if o[0] not in first:
                first[o[0]] = (frame["sourceFrame"], o)
    for frame in field["frames"]:
        _check_cancel(cancel)
        t = frame["sourceFrame"]
        preview = selection.preview(t)
        counts = preview["counts"]
        stamp = [key, source, name, t, frame.get("minute")]
        stats_by_channel = {
            c["id"]: {"raw": [], "net": [], "ratio": [], "saturated": 0, "regions": []}
            for c in field["channels"]
        }
        sizes, areas = [], []
        uncertain = 0
        for row in preview["rows"]:
            status = row["status"]
            shape_blocked = status == "shape_blocked"
            codes = row["shape_reasons"]
            code_text = "|".join(codes)
            reason_text = "、".join(shape_labels(field, codes)) if codes else ""
            if spec.clear_only and status in ("shape_excluded", "shape_blocked", "reference_shape"):
                decision_frame = spec.reference_frame if status == "reference_shape" else t
                writers["shape"].writerow(
                    [
                        *stamp,
                        row["id"],
                        decision_frame,
                        _SHAPE_STATUS[status],
                        code_text,
                        reason_text,
                        row["diameter"],
                        unit,
                    ]
                )
            if not row["selected"]:
                continue
            obj, id_ = row["object"], row["id"]
            present = obj is not None
            first_frame, original = first[id_]
            anchor_frame, anchor = (
                (spec.reference_frame, selection.reference[id_])
                if reference_mode
                else (first_frame, original)
            )
            member = members.setdefault(
                id_, dict(first=t, last=t, hits=0, missing=0, blocked=0, provisional=row["provisional"])
            )
            member["last"] = t
            member["hits"] += int(present)
            member["missing"] += int(not present)
            member["blocked"] += int(shape_blocked)
            uncertain += int(present and row["provisional"])
            measured_obj = None if shape_blocked else obj
            formal_d, formal_a = final_size(measured_obj, field.get("circleSize") is True)
            if formal_d is not None:
                sizes.append(formal_d)
            if formal_a is not None:
                areas.append(formal_a)
            pos = "实测" if present else "未检出"
            label = "是" if row["provisional"] else "否"
            roi = measured_obj[3] if measured_obj is not None else None
            extra = [_SHAPE_STATUS[status], code_text, reason_text] if spec.clear_only else []
            for c in field["channels"]:
                cid = c["id"]
                if spec.clear_only and (not present or shape_blocked):
                    measured = [None] * 9 + ["形态排除" if shape_blocked else "当帧未检出"]
                else:
                    channel_anchor, channel_frame = anchor, anchor_frame
                    if spec.clear_only:
                        if not reference_mode:
                            if _valid_baseline(obj, cid):
                                first_valid.setdefault((id_, cid), (obj, t))
                            channel_anchor, channel_frame = first_valid.get((id_, cid), (None, None))
                        elif not _valid_baseline(anchor, cid):
                            channel_anchor, channel_frame = None, None
                        if not relative:
                            channel_anchor, channel_frame = None, None
                    measured = _channel_values(
                        obj,
                        cid,
                        channel_anchor,
                        channel_frame,
                        reference_mode or spec.clear_only,
                        relative,
                        spec.clear_only,
                    )
                raw, _, _, net, ratio, *_ = measured
                agg = stats_by_channel[cid]
                core = _stats(measured_obj, cid)
                if core_valid(core, roi):
                    agg["raw"].append(raw)
                    if _number(net) is not None:
                        agg["net"].append(net)
                    if ratio is not None:
                        agg["ratio"].append(ratio)
                if core:
                    agg["saturated"] += int(core_clipped(core))
                regions = (
                    region_signal.from_observation(measured_obj, cid)
                    if measured_obj is not None
                    else [None, None, None, None, measured[-1]] * 3
                )
                agg["regions"].append(regions)
                writers["signals"].writerow(
                    [
                        *stamp,
                        id_,
                        cid + 1,
                        c["name"],
                        label,
                        pos,
                        *measured,
                        signal_unit,
                        roi,
                        unit,
                        *regions,
                        *extra,
                    ]
                )
                if cid == primary:
                    primary_name, main_values, main_regions = c["name"], measured, regions
            geometry = (
                [
                    obj[1],
                    obj[2],
                    row["diameter"],
                    row["reference_diameter"],
                    _size(obj, 23),
                    formal_d,
                    formal_a,
                    obj[4],
                    obj[11],
                    *final_size(obj),
                ]
                if present
                else [None, None, None, row["reference_diameter"], *([None] * 7)]
            )
            if shape_blocked:
                geometry = [obj[1], obj[2], None, row["reference_diameter"], *([None] * 7)]
            writers["detail"].writerow(
                [
                    *stamp,
                    id_,
                    label,
                    pos,
                    *geometry,
                    unit,
                    field.get("areaBoundaryLabel"),
                    obj[14] if present else None,
                    obj[9] if present else None,
                    roi,
                    primary_name,
                    *main_values,
                    signal_unit,
                    *main_regions,
                    *extra,
                ]
            )
        for agg in stats_by_channel.values():
            agg["region_medians"] = fluor.region_medians(agg["regions"])
        agg = stats_by_channel[primary]
        audit_counts = (
            [
                counts["size_eligible"],
                counts["strict_accepted"],
                counts["shape_excluded"],
                counts["shape_blocked"],
                counts["reference_shape"],
            ]
            if spec.clear_only
            else []
        )
        writers["summary"].writerow(
            [
                *stamp,
                counts["observed"],
                counts["selected"],
                counts["selected_present"],
                counts["missing"],
                counts["missing_diameter"],
                counts["unmeasured"],
                counts["out_of_range"],
                counts["uncertain"],
                counts["not_reference"],
                uncertain,
                len(agg["raw"]),
                _median(agg["raw"]),
                _median(agg["ratio"]),
                _median(sizes),
                _median(areas),
                unit,
                signal_unit,
                *agg["region_medians"],
                *audit_counts,
            ]
        )
        for c in field["channels"]:
            agg = stats_by_channel[c["id"]]
            writers["channel_summary"].writerow(
                [
                    *stamp,
                    c["id"] + 1,
                    c["name"],
                    counts["selected"],
                    counts["selected_present"],
                    len(agg["raw"]),
                    agg["saturated"],
                    _median(agg["raw"]),
                    _median(agg["net"]),
                    len(agg["ratio"]),
                    _median(agg["ratio"]),
                    signal_unit,
                    *agg["region_medians"],
                    *audit_counts,
                ]
            )
        progress()
    for id_, item in members.items():
        anchor = selection.reference.get(id_)
        writers["members"].writerow(
            [
                key,
                source,
                name,
                id_,
                "是" if item["provisional"] else "否",
                first[id_][0],
                item["first"],
                item["last"],
                item["hits"],
                item["missing"],
                spec.reference_frame if reference_mode else None,
                selection.diameter(anchor),
                unit,
                *([item["blocked"]] if spec.clear_only else []),
            ]
        )


def export_selection(project, spec, destination, field_keys=None, progress=None, cancel=None):
    """Export a complete snapshot, atomically publishing it only after all streams close."""
    from guvstudio.records.submission import link, project_id

    record_id = project_id(project.root)
    requested = None if field_keys is None else set(field_keys)
    fields = [f for f in project.fields if requested is None or f["key"] in requested]
    if not fields or (requested is not None and requested != {f["key"] for f in fields}):
        raise ValueError("请选择项目中的有效视野")
    if spec.bounded and len({f["spatialUnit"] for f in fields}) > 1:
        raise ValueError("有大小范围时，请选择当前视野或选择具有相同尺寸单位的视野。")
    selections = [prepare_field(f, spec) for f in fields]
    parent = Path(destination).expanduser().resolve()
    if parent == project.root or project.root in parent.parents:
        raise ValueError("请选择母项目之外的目录存放筛选结果")
    _check_cancel(cancel)
    parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    mode_label = "逐帧" if spec.mode == "per_frame" else f"对照第{spec.reference_frame}帧"
    target = parent / f"GUV重筛_{mode_label}_{now:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:10]}"
    headers = {
        "detail": ("重筛逐球明细.csv", _DETAIL),
        "signals": ("重筛多通道荧光.csv", _SIGNALS),
        "summary": ("重筛逐帧汇总.csv", _TOTALS),
        "channel_summary": ("重筛逐帧通道汇总.csv", _CHANNEL_TOTALS),
        "members": ("重筛编号清单.csv", _MEMBERS),
    }
    if spec.clear_only:
        extra_headers = {
            "detail": _SHAPE_EXTRA,
            "signals": _SHAPE_EXTRA,
            "summary": _SHAPE_COUNTS,
            "channel_summary": _SHAPE_COUNTS,
            "members": ["入组当帧形态排除帧数"],
        }
        headers = {key: (name, columns + extra_headers[key]) for key, (name, columns) in headers.items()}
        headers["shape"] = ("重筛形态排除明细.csv", _REJECTIONS)
    done = 0
    total = sum(len(f["frames"]) for f in fields)
    from guvstudio.project.staging import staged_directory

    with staged_directory(target, lambda: _check_cancel(cancel)) as stage:
        link(stage, record_id)
        with ExitStack() as stack:
            writers = {}
            for key, (filename, columns) in headers.items():
                file = stack.enter_context((stage / filename).open("x", encoding="utf-8-sig", newline=""))
                writers[key] = csv.writer(file)
                writers[key].writerow(columns)
            for selection in selections:
                label = selection.field["label"]

                def advance():
                    nonlocal done
                    done += 1
                    if progress:
                        progress(done, total, label)

                _write_field(selection, writers, cancel, advance)
        provenance = dict(
            created=now.isoformat(timespec="seconds"),
            sourceProject=project.root.name,
            sourceStudy=project.study.get("study"),
            sourceSchema=project.study.get("fullProject"),
            sourceParameters=project.parameters,
            selection=asdict(spec),
            fields=[
                dict(
                    key=f["key"],
                    source=f.get("source"),
                    label=f["label"],
                    spatialUnit=f["spatialUnit"],
                    areaBoundary=f.get("areaBoundaryLabel"),
                    sourceFrames=list(s.frames),
                )
                for f, s in zip(fields, selections)
            ],
            warnings=project.warnings,
            diameterDefinitions={"detected": "精修前原始检测直径", "measured": "正式实测等效直径，按各视野的测量边界使用闭合轮廓或最佳拟合圆"},
            baseline="各通道以所选原始对照帧的有效固定核心平均荧光（原始）为F₀"
            if spec.mode == "reference"
            else "保留母项目每条轨迹首次观测时的各通道基线与比值",
            roi="沿用母项目已保存的固定核心及各分区读数，筛选时不重测原图。旧项目未保存的分区留空。",
        )
        if spec.clear_only:
            provenance["baseline"] = (
                "各通道使用形态合格的原始对照帧有效固定核心平均荧光（原始）。该通道参考值无效时留空。"
                if spec.mode == "reference"
                else "各编号各通道使用首次入选且形态、通道原始读数均合格的观测作为F₀。"
            )
        (stage / "重筛参数.json").write_text(
            json.dumps(provenance, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
        )
    return target
