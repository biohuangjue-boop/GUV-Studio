"""Opt-in, post-selection reporting. The classifier never decides which observations survive."""

import json
import math
from collections import Counter, defaultdict
from contextlib import ExitStack
from statistics import fmean

from guvstudio.measurement import morphology, shape_clusters, shape_geometry
from guvstudio.project.templates import VIEWER
from guvstudio.reporting.shape_report import BASE, ambiguous, table

VERSION = 4
FILES = ("形态分类.html", "形态逐球明细.csv", "形态逐帧汇总.csv", "形态按编号汇总.csv", "形态聚类方法.json")
NAMES = ("实测轮廓面积", "轮廓等效直径", *morphology.NAMES, *shape_geometry.NAMES)
UNITS = ("area", "length", "length", "length", "length", "ratio", "ratio", "ratio", *shape_geometry.UNITS)
NOTES = (
    "二维实测轮廓围成的面积。",
    "与该轮廓等面积的圆的直径，不能替代杆长。",
    "各轮廓线段长度之和，受边缘噪声影响。",
    "最小面积旋转外接矩形的长边。",
    "同一个外接矩形的短边。",
    "最小面积外接矩形长边除以短边。",
    "4π 乘面积再除以周长的平方。轮廓越接近圆，数值越接近 1。",
    "面积除以凸包面积，凹陷会使比值变小。",
    *shape_geometry.NOTES,
)
AVERAGED = [j for j, unit in enumerate(UNITS) if unit != "degree"]
LABELS = shape_clusters.LABELS


def _values(o, shape, guides):
    if not shape:
        return [None] * len(NAMES)
    outline = o[21] if o[21] is not None else o[10]
    area = o[19]
    return [
        area,
        round(math.sqrt(4 * area / math.pi), 6),
        *shape,
        *shape_geometry.measure(outline, area, guides=guides),
    ]


def _shape(o):
    if len(o) <= 22 or not o[19] or not math.isfinite(o[19]) or o[19] <= 0:
        return None
    v = morphology.values(o)
    return v if v and all(x is not None and math.isfinite(x) for x in v) else None


def _summary(rows):
    # Row layout is also the schema of the offline page. No linear mean of axial angles.
    data = [r[4 : 4 + len(NAMES)] for r in rows if r[4] is not None]
    yield len(data)
    for j in AVERAGED:
        valid = [v[j] for v in data if v[j] is not None]
        yield len(valid)
        yield round(fmean(valid), 6) if valid else None


def _json(v):
    return json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")


def analyze(stage, fields, selected, check, progress, *, acquisition=None):
    """Fit once on all in-window outlines, then summarize all and selected by original indices."""
    # Image files are numbered in acquisition order, even in a shorter anchor window.
    image_indices = {
        f["key"]: {fr["sourceFrame"]: j for j, fr in enumerate(f["frames"], 1)}
        for f in (acquisition if acquisition is not None else fields)
    }
    features = []
    total = sum(len(f["frames"]) for f in fields)
    progress(0, total, "按所有视野的实测轮廓拟合形态分类")
    for f in fields:
        for fr in f["frames"]:
            check()
            for o in fr["objects"]:
                if o:
                    shape = _shape(o)
                    features.append(shape[3:] if shape else None)
    labels, model, evidence = shape_clusters.classify_with_evidence(features)
    del features
    check()
    model.update(
        report_version=VERSION,
        assignment_notes=shape_clusters.ASSIGNMENT_NOTES,
        scope="本项目统计时间窗内全部视野。先聚类，后按已保存名单分别汇总，不以是否入选训练。",
        missing="未分类包括缺少实测轮廓和有效样本不足。身份待定计入当帧，按编号汇总排除待定。",
        averages="各指标只统计非空值。长轴方向按 180° 周期，仅提供逐球观测值。",
        measurements=[
            dict(name=k, unit=u, description=v) for k, u, v in zip(NAMES, UNITS, NOTES, strict=True)
        ],
    )
    (stage / FILES[4]).write_text(json.dumps(model, ensure_ascii=False, allow_nan=False, indent=2), "utf8")
    template = (VIEWER / "morphometry.html").read_text("utf8")
    start, end = template.split("@@MORPHOMETRY@@")
    summary = ["形状有效数", *(NAMES[i] + suffix for i in AVERAGED for suffix in ("有效数", "均值"))]
    done = pos = 0
    with ExitStack() as stack:
        each = table(
            stack,
            stage,
            FILES[1],
            [
                *BASE,
                "原始帧",
                "时间(min)",
                "GUV编号",
                "入选",
                "身份明确",
                "形态类型",
                "长度单位",
                "面积单位",
                "角度单位",
                "轮廓依据",
                *NAMES,
                "形态簇编号",
                "分类依据",
            ],
        )
        group = table(
            stack,
            stage,
            FILES[2],
            [
                *BASE,
                "原始帧",
                "时间(min)",
                "长度单位",
                "名单",
                "形态类型",
                "观测数",
                "占名单比例",
                *summary,
            ],
        )
        by_id = table(
            stack,
            stage,
            FILES[3],
            [
                *BASE,
                "GUV编号",
                "长度单位",
                "名单",
                "明确观测数",
                "最常见已分类形态",
                "该形态占已分类比例",
                *[s + "帧数" for s in LABELS],
                *summary,
            ],
        )
        page = stack.enter_context((stage / FILES[0]).open("w", encoding="utf8"))
        header = dict(names=NAMES, units=UNITS, notes=NOTES, labels=LABELS, model=model)
        page.write(start + _json(header)[:-1] + ',"fields":[')
        for index, f in enumerate(fields):
            key = f["key"]
            base = [key, f.get("label", "")]
            unit = f.get("spatialUnit", "px")
            unc = ambiguous(f)
            field = dict(key=key, label=base[1], unit=unit, frames=[])
            tracks = defaultdict(list)
            for fr in f["frames"]:
                check()
                t = fr["sourceFrame"]
                when = [*base, t, fr.get("minute")]
                keep = selected.get(key, {}).get(t, set())
                rows = []
                decisions = []
                for i, o in enumerate(fr["objects"]):
                    if not o:
                        continue
                    if i % 256 == 0:
                        check()
                    certain = o[0] not in unc and o[8] != "身份待定"
                    label = labels[pos]
                    cluster_id, reason = evidence[pos]
                    pos += 1
                    guides = []
                    vals = _values(o, _shape(o), guides)
                    row = [o[0], i in keep, certain, label, *vals, guides or None]
                    rows.append(row)
                    decisions.append((cluster_id, reason))
                    each(
                        [
                            *when,
                            o[0],
                            "是" if row[1] else "否",
                            "是" if certain else "否",
                            label,
                            unit,
                            unit + "²",
                            "°",
                            o[22] if len(o) > 22 else None,
                            *vals,
                            cluster_id,
                            shape_clusters.ASSIGNMENT_NOTES[reason],
                        ]
                    )
                    if certain:
                        tracks[o[0]].append(row)
                channel = f.get("locator")
                images = fr.get("images") or []
                if channel not in images:
                    channel = f.get("primary")
                image_no = image_indices[key][t]
                pic = f"../frames/{key}/{image_no:02}_c{channel}.webp" if channel in images else ""
                field["frames"].append(
                    dict(n=t, minute=fr.get("minute"), rows=rows, pic=pic, classification=decisions)
                )
                for scope, subset in (("全部", rows), ("入选", [r for r in rows if r[1]])):
                    for label in ("整体", *LABELS):
                        part = subset if label == "整体" else [r for r in subset if r[3] == label]
                        group(
                            [
                                *when,
                                unit,
                                scope,
                                label,
                                len(part),
                                round(len(part) / len(subset), 8) if subset else None,
                                *_summary(part),
                            ]
                        )
                done += 1
                progress(done, total, f"测量形态 · {key} · 原始第 {t} 帧")
            for i, (id_, history) in enumerate(sorted(tracks.items())):
                if i % 256 == 0:
                    check()
                for scope, subset in (("全部", history), ("入选", [r for r in history if r[1]])):
                    if not subset:
                        continue
                    counts = Counter(row[3] for row in subset)
                    n = len(subset) - counts[LABELS[-1]]
                    peak = max(counts[cl] for cl in LABELS[:-1])
                    modes = [cl for cl in LABELS[:-1] if counts[cl] == peak]
                    name = (modes[0] if len(modes) == 1 else "并列") if n else LABELS[-1]
                    by_id(
                        [
                            *base,
                            id_,
                            unit,
                            scope,
                            len(subset),
                            name,
                            round(peak / n, 6) if n else None,
                            *(counts[cl] for cl in LABELS),
                            *_summary(subset),
                        ]
                    )
            if index:
                page.write(",")
            page.write(_json(field))
        page.write("]}" + end)
    return (
        '<section><h2>形态分类与详细测量</h2><nav><strong><a href="形态分类.html">按类型查看整体和单球 →</a></strong>'
        '<a href="形态逐球明细.csv">逐球测量</a><a href="形态逐帧汇总.csv">逐帧分类</a>'
        '<a href="形态按编号汇总.csv">按编号汇总</a><a href="形态聚类方法.json">方法与参数</a></nav>'
        "<p>探索性二维分型。过渡型和未分类单独列出，分类不会改变入选名单和编号。</p></section>"
    )
