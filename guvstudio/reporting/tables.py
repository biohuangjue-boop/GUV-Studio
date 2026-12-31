"""Schema and writers for detection, trajectory and channel tables."""

import csv
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import numpy as np
import xlsxwriter

from guvstudio.core.geometry import fixed_guv_id
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.brightfield import measurement_name
from guvstudio.imaging.sources import signal_unit, spatial_unit
from guvstudio.measurement import region_signal
from guvstudio.measurement.validity import core_clipped, core_valid
from guvstudio.reporting import fluorescence as fluor
from guvstudio.segmentation.boundary import STRATEGIES
from guvstudio.segmentation.segment import CANDIDATE_MODES

DETAIL_HEADERS = [
    "文件编号",
    "源文件",
    "视野",
    "分析帧",
    "CZI 帧",
    "时间(min)",
    "GUV 编号",
    "样本",
    "定位",
    "中心 X(px)",
    "中心 Y(px)",
    "等效直径(µm)",
    "面积(µm²)",
    "固定核心半径(µm)",
    "固定核心像素数",
    "EGFP " + fluor.CORE_RAW,
    "EGFP " + fluor.CORE_MEDIAN,
    "背景P20",
    fluor.CORE_NET,
    fluor.CORE_RATIO,
    "固定核心达到编码上限(%)",
    "固定核心定量状态",
    "尺寸单位",
    "强度单位",
    "边缘状态",
    "边缘支持比例",
    "待复核估计直径(µm)",
    "圆心方法",
    "所选圆心 X(px)",
    "所选圆心 Y(px)",
    "圆心状态",
    "面积质心 X(px)",
    "面积质心 Y(px)",
    "质心状态",
    "拟合圆心 X(px)",
    "拟合圆心 Y(px)",
    "拟合圆半径(px)",
    "圆拟合残差(px)",
    "圆拟合状态",
    "实测轮廓面积(µm²)",
    "轮廓等效直径(µm)",
    "实测轮廓边界定义",
    "所选面积边界",
]
SUMMARY_HEADERS = [
    "文件编号",
    "源文件",
    "视野",
    "分析帧",
    "CZI 帧",
    "时间(min)",
    "目标个数",
    "实际测量数",
    "固定或单帧样本数",
    "补样数",
    "少于目标数",
    "全样本 EGFP " + fluor.CORE_RAW + "的中位数",
    "固定样本 EGFP " + fluor.CORE_RAW + "的中位数",
    "全样本直径中位数(µm)",
    "固定样本 " + fluor.CORE_RATIO + "中位数",
    "入组数",
    "主通道固定核心有效数",
    "尺寸单位",
    "强度单位",
    "尺寸实测数",
    "所选圆心实测数",
    *("主通道" + col for col in fluor.REGION_MEDIAN_HEADERS),
]
CHANNEL_HEADERS = [
    *DETAIL_HEADERS[:7],
    "通道编号",
    "通道名",
    *fluor.CORE_HEADERS,
    fluor.CORE_RATIO,
    *fluor.CORE_STATUS,
    "强度单位",
    *region_signal.HEADERS,
]
CHANNEL_SUMMARY_HEADERS = [
    *DETAIL_HEADERS[:6],
    "通道编号",
    "通道名",
    "入组数",
    "固定核心有效数",
    "固定核心达到编码上限的 GUV 数",
    fluor.CORE_RAW + "的中位数",
    fluor.CORE_NET + "的中位数",
    fluor.CORE_RATIO + "中位数",
    "强度单位",
    *fluor.REGION_MEDIAN_HEADERS,
]


def median(seq):
    seq = [x for x in seq if x is not None]
    return float(np.median(seq)) if seq else None


def count_row(plan, t, objects, target, enrolled):
    fixed = [o for o in objects if o[8] != "补样"]
    primary = str(plan["source"].egfp)
    valid = [(o[8], o[13][primary]) for o in objects if core_valid((o[13] or {}).get(primary), o[3])]
    valid_fixed = [v for kind, v in valid if kind != "补样"]
    is_open = target is None
    return [
        plan["file"],
        Path(plan["source"].path).name,
        plan["label"],
        t + 1,
        plan["times"][t] + 1,
        plan["minutes"][t],
        target,
        len(objects),
        None if is_open else len(fixed),
        None if is_open else len(objects) - len(fixed),
        None if is_open else target - len(objects),
        median([v[0] for _, v in valid]),
        None if is_open else median([v[0] for v in valid_fixed]),
        median([o[4] for o in objects]),
        None if is_open else median([v[4] for v in valid_fixed]),
        enrolled,
        len(valid),
        spatial_unit(plan["source"]),
        signal_unit(source_io.source_data(plan["source"]), plan["source"]),
        sum(o[4] is not None for o in objects),
        sum(o[17]["x"] is not None for o in objects),
        *fluor.region_medians([region_signal.from_observation(o, plan["source"].egfp) for o in objects]),
    ]


def channel_count_rows(plan, t, rows, enrolled):
    data = source_io.source_data(plan["source"])
    groups = defaultdict(list)
    for r in rows:
        groups[r[7]].append(r)
    for c in plan["channels"]:
        readings = groups[c + 1]
        cores = [r[9:17] for r in readings]
        valid = [values for values in cores if core_valid(values)]
        yield [
            plan["file"],
            data.path.name,
            plan["label"],
            t + 1,
            plan["times"][t] + 1,
            plan["minutes"][t],
            c + 1,
            measurement_name(data, plan["source"], c),
            enrolled,
            len(valid),
            sum(core_clipped(values) for values in cores),
            median([v[0] for v in valid]),
            median([v[3] for v in valid]),
            median([v[4] for v in valid]),
            signal_unit(data, plan["source"]),
            *fluor.region_medians([r[18:] for r in readings]),
        ]


def write_open_tables(root, fields, *, include_counts=True):
    from contextlib import ExitStack

    base = root / "results"
    labels = {
        "first": "起始观测",
        "new": "首次观测",
        "reappear": "缺帧后重现",
        "ambiguous": "身份待定",
        "duplicate": "重复候选",
        "smart_bridge": "双侧证据确认原编号",
        "smart_continuity": "双侧确认后连续观测",
        "relink": "断轨接回原编号",
        "relink_continuity": "接回片段连续观测",
        "local_recovery": "原图局部补找",
        "local_continuity": "原图补找后连续观测",
    }
    with ExitStack() as stack:

        def writer(name):
            return csv.writer(stack.enter_context((base / name).open("w", encoding="utf-8-sig", newline="")))

        from guvstudio.tracking.gap_diagnostics import export_missing

        export_missing(fields, writer)
        events_out = writer("逐帧身份事件.csv")
        counts_out = writer("逐帧全场计数.csv") if include_counts else None
        if counts_out:
            counts_out.writerow(
                [
                    "视野编号",
                    "原始帧",
                    "范围内候选数",
                    "去重实测球数",
                    "首次观测编号数",
                    "重现数",
                    "身份待定实测数",
                    "合并重复候选数",
                    "实际检测方法",
                    "实际轮廓策略",
                    "多尺度基准方法",
                ]
            )
        smart = any("smartTracking" in f for f in fields)
        event_headers = [
            "视野编号",
            "原始帧",
            "GUV编号",
            "事件",
            "当帧候选序号",
            "中心X(px)",
            "中心Y(px)",
            "检测直径",
            "尺寸单位",
            "可能关联的原编号",
            "间隔缺测帧数",
        ]
        # Keep legacy columns in place. Append evidence only to projects that
        # used this pass. An observation is never evidence of final selection.
        arc_headers = [
            "同号补找证据", "补找左端原始帧", "补找右端原始帧", "两端之间帧数",
            "同号延长搜索", "补找时邻球接触", "当帧边缘支持比例", "最大连续无支持圆弧(度)",
            "与两端各自匹配的分区数下限(共12区)", "与两端的最低圆弧相似度",
            "亮膜双侧定位", "膜边有小亮点", "邻球分界支持线数下限(共7条)", "与邻球的最大投影重叠比例(定位圆)",
            "长缺口近静止核验", "长缺口内连续支持的实测总帧数",
        ] if any(
            (e.get("recoveryEvidence") or {}).get("arcVersion")
            for field in fields for e in field["openEvents"]
        ) else []
        events_out.writerow(event_headers + (["回连前暂定号"] if smart else []) + arc_headers)
        for f in fields:
            key = f["key"]
            if counts_out:
                for row, method in zip(f["openFrameCounts"], f["frameMethods"], strict=True):
                    counts_out.writerow(
                        [
                            key,
                            *[
                                row[k]
                                for k in (
                                    "sourceFrame",
                                    "candidates",
                                    "observed",
                                    "new",
                                    "reappeared",
                                    "provisional",
                                    "duplicates",
                                )
                            ],
                            method["candidate"],
                            method["outline"],
                            method.get("base"),
                        ]
                    )
            for e in f["openEvents"]:
                event_label = labels.get(e["event"], e["event"])
                if e.get("motionJoin") and e["event"] == "relink":
                    event_label = "漂移追踪接回原编号"
                if (e.get("recoveryEvidence") or {}).get("method") == "bracketed_native_edges":
                    event_label += "（双端实测）"
                row = [
                    key,
                    e["sourceFrame"],
                    fixed_guv_id(key, e["number"]) if e["number"] is not None else "",
                    event_label,
                    e["candidate"],
                    round(e["x"], 4),
                    round(e["y"], 4),
                    round(e["diameter"], 5),
                    f["spatialUnit"],
                    ", ".join(fixed_guv_id(key, n) for n in e["possibleNumbers"]),
                    e["gap"],
                ]
                if smart:
                    original = e.get("originalNumber")
                    row.append(fixed_guv_id(key, original) if original is not None else "")
                if arc_headers:
                    evidence = e.get("recoveryEvidence") or {}
                    if evidence.get("arcVersion"):
                        a, b = evidence["anchorFrame"], evidence["rightAnchorFrame"]
                        row.extend([
                            "分区圆弧双端实测", a, b, b - a - 1,
                            int(evidence.get("extendedSameId", False)), int(evidence["peripheralContact"]),
                            round(evidence["edgeSupport"], 5), evidence["largestBlindArcDeg"],
                            evidence["agreeingSectors"],
                            round(min(evidence["leftRimSimilarity"], evidence["rightRimSimilarity"]), 5),
                            int(evidence.get("arcRidge", False)), int(evidence.get("rimPunctum", False)),
                            evidence.get("separatorLines", ""),
                            round(evidence["separatorOverlap"], 5) if "separatorOverlap" in evidence else "",
                            int(evidence.get("longStationary", False)), evidence.get("longSupportedFrames", ""),
                        ])
                    else:
                        row.extend([""] * len(arc_headers))
                events_out.writerow(row)


def write_seed_mapping(root, fields):
    with (root / "results/入组编号对应.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "视野编号",
                "原始入组帧",
                "候选序号",
                "候选来源",
                "同参数基准入组编号",
                "本次入组编号",
                "入组状态",
                "候选中心X(px)",
                "候选中心Y(px)",
                "候选直径",
                "尺寸单位",
            ]
        )
        for field in fields:
            key = field["key"]
            for obj in field["seedMembership"]:
                old, new = obj["baseline"], obj["selected"]
                status = ("基准保留" if old else "新增入组") if new else ("本次未抽中" if old else "未入组")
                writer.writerow(
                    [
                        key,
                        field["seedFrame"],
                        obj["candidate"],
                        {"base": "基准", "fine": "细尺度", "coarse": "粗尺度", "size_low": "低直径补充"}.get(
                            obj["origin"], obj["origin"]
                        ),
                        fixed_guv_id(key, old) if old else "",
                        fixed_guv_id(key, new) if new else "",
                        status,
                        round(obj["x"], 4),
                        round(obj["y"], 4),
                        round(obj["diameter"], 5),
                        field["spatialUnit"],
                    ]
                )


def write_strategy_comparison(root, fields):
    rows = []
    for field in fields:
        for kind, decision in field["selectionReport"].items():
            if not decision:
                continue
            for key, m in decision["modes"].items():
                rows.append(
                    [
                        field["key"],
                        field["source"],
                        field["seedFrame"],
                        field["locator"] + 1,
                        "找球" if kind == "candidate" else "测轮廓",
                        m["label"],
                        decision["selected_label"],
                        m["candidates"],
                        m["checked"],
                        m["supported"],
                        m.get("suspect"),
                        m.get("rim_supported"),
                        m.get("agreement"),
                        m.get("stable"),
                        m["score"],
                        m["seconds"],
                        decision["total_seconds"],
                        decision["reason"],
                    ]
                )
    if rows:
        with (root / "results/入组帧策略比较.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(
                [
                    "视野编号",
                    "输入",
                    "原始入组帧",
                    "定位通道编号",
                    "选择项目",
                    "被比较方法",
                    "实际采用方法",
                    "候选或入组数",
                    "核查数",
                    "原图边缘合格数",
                    "疑似干扰数",
                    "膜峰支持数",
                    "不同方法一致数",
                    "扰动后边缘稳定数",
                    "比较分数",
                    "本方法秒数",
                    "此项目总秒数",
                    "选择说明",
                ]
            )
            out.writerows(rows)


def write_summary(
    root, summaries, channel_summaries, project, options, summary_headers, channel_headers, original_egfp
):
    for name, headers, rows in [
        ("逐帧汇总.csv", summary_headers, summaries),
        ("多通道逐帧汇总.csv", channel_headers, channel_summaries),
    ]:
        with (root / "results" / name).open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(headers)
            writer.writerows(rows)
    with xlsxwriter.Workbook(
        root / "results/GUV结果汇总.xlsx", {"strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        title = book.add_format({"bold": True, "bg_color": "#173D43", "font_color": "white"})
        number = book.add_format({"num_format": "0.000"})
        summary = book.add_worksheet("逐帧汇总")
        summary.set_column(0, len(summary_headers) - 1, 21)
        summary.set_column(1, 1, 43)
        summary.write_row(0, 0, summary_headers, title)
        for j, r in enumerate(summaries, 1):
            summary.write_row(j, 0, r)
        summary.freeze_panes(1, 3)
        summary.autofilter(0, 0, len(summaries), len(summary_headers) - 1)
        multi = book.add_worksheet("多通道逐帧")
        multi.set_column(0, len(channel_headers) - 1, 21)
        multi.write_row(0, 0, channel_headers, title)
        for j, row in enumerate(channel_summaries, 1):
            multi.write_row(j, 0, row)
        multi.freeze_panes(1, 4)
        multi.autofilter(0, 0, len(channel_summaries), len(channel_headers) - 1)
        raw_sheet = ("EGFP " if original_egfp else "主通道 ") + fluor.CORE_RAW
        for name, column in [
            (raw_sheet, 5),
            ("固定队列直径", 4),
            ("固定队列固定核心F_F0", 7),
            ("所选圆心X_px", "x"),
            ("所选圆心Y_px", "y"),
        ]:
            sheet = book.add_worksheet(name)
            sheet.write_row(0, 0, ["文件", "视野", "GUV编号", "实测帧数"], title)
            n = max(len(f["frames"]) for f in project)
            sheet.write_row(0, 4, [f"分析帧 {i}" for i in range(1, n + 1)], title)
            sheet.set_column(0, 3, 18)
            sheet.set_column(4, 4 + n - 1, 13, number)
            sheet.freeze_panes(1, 4)
            r = 1
            for f in project:
                traces = defaultdict(dict)
                for j, t in enumerate(f["frames"]):
                    for o in t["objects"]:
                        value = o[column] if isinstance(column, int) else o[17][column]
                        if value is not None:
                            traces[o[0]][j] = value
                for ident in f["cohort"]:
                    points = traces[ident]
                    sheet.write_row(r, 0, [f["file"], f["label"], ident, len(points)])
                    sheet.write_row(r, 4, [points.get(j) for j in range(len(f["frames"]))])
                    r += 1
        about = book.add_worksheet("分析参数")
        about.set_column(0, 1, 24)
        for i, (key, value) in enumerate(asdict(options).items()):
            about.write_row(i, 0, [key, json.dumps(value) if isinstance(value, tuple) else value])
        if (
            options.candidate_mode in ("auto_select", "multiscale")
            or options.segmentation_strategy == "auto_select"
        ):
            start = len(asdict(options)) + 2
            about.write_row(
                start, 0, ["视野编号", "原始入组帧", "实际找球方法", "实际轮廓方法", "所选面积边界"], title
            )
            about.set_column(2, 3, 30)
            for i, field in enumerate(project, start + 1):
                about.write_row(
                    i,
                    0,
                    [
                        field["key"],
                        field["seedFrame"],
                        CANDIDATE_MODES[field["candidateMode"]],
                        STRATEGIES[field["outlineMethod"]],
                        field["areaBoundaryLabel"],
                    ],
                )
