"""Audit cohorts at the recorded anchor, keeping the formal selection unchanged."""

import json
import math
from contextlib import ExitStack
from hashlib import sha256
from html import escape
from statistics import fmean

from guvstudio.measurement import validity
from guvstudio.measurement.morphology import NAMES
from guvstudio.measurement.size import final_size
from guvstudio.project.templates import VIEWER
from guvstudio.reporting.shape_report import BASE, ambiguous, metrics, table

ZONES = ("固定核心", "膜区", "内部", "全轮廓内")
LIGHT = [zone + kind for zone in ZONES for kind in ("原始平均荧光", "扣背景平均荧光")]
SHAPE = ["实测等效直径", "实测轮廓面积", *NAMES]
CONDITIONS = {
    "exposure_ms": "曝光",
    "gain": "增益",
    "digital_gain": "数字增益",
    "laser_power": "激光功率",
    "light_intensity": "光源强度",
    "binning": "像素合并",
    "averaging": "平均次数",
    "voltage": "电压",
    "dwell_us": "像素驻留时间",
}
HEAD = [*BASE, "原始帧", "时间(min)", "基准原始帧"]


def diff(x, y):
    return round(x - y, 7) if x is not None and y is not None else None


def signals(o, c):
    key = str(c)
    a = (o[13] or {}).get(key) if len(o) > 13 else None
    zones = (o[25] or {}).get(key) if len(o) > 25 else None
    result = [a[0], a[3]] if a and validity.core_valid(a, o[3]) else [None, None]
    saturated = int(bool(a and len(a) >= 8 and validity.core_clipped(a)))
    for j in (0, 5, 10):
        ok = zones and len(zones) >= j + 5 and validity.region_valid(zones, j)
        if (
            zones
            and len(zones) >= j + 5
            and (zones[j + 4] == "达到编码上限" or (zones[j + 3] and zones[j + 3] > 0))
        ):
            saturated += 1
        result.extend(zones[j : j + 2] if ok else [None, None])
    return result, saturated, (a[2] if a and len(a) > 2 else None)


def changed(base, now):
    return [
        title
        for key, title in CONDITIONS.items()
        if base.get(key) is not None and now.get(key) is not None and base[key] != now[key]
    ]


def metadata(fr, c):
    return (fr.get("acquisition") or {}).get(str(c), {})


def pair_values(a, b, ratios=False):
    for x, y in zip(a, b, strict=True):
        yield x
        yield y
        yield diff(y, x)
        if ratios:
            yield round(y / x, 8) if x is not None and x > 0 and y is not None else None


def headings(names, ratios=False):
    return [
        name + tag
        for name in names
        for tag in (("·基准", "·本帧", "·差值", "·本帧/基准") if ratios else ("·基准", "·本帧", "·差值"))
    ]


def write_changes(stage, fields, writers, cohort, check, options):
    mode = options.get("shapeMode", "basic")
    shape_count = 1 if mode == "off" else len(SHAPE)
    sections = []
    params = json.dumps(
        [
            options,
            cohort,
            [
                (f["key"], f["smartSizeRange"] if "smartSizeRange" in f else [], f.get("regionFluorescence"))
                for f in fields
            ],
        ],
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    version = sha256(params.encode()).hexdigest()[:10]
    with ExitStack() as stack:

        def csv(name, cols):
            return table(stack, stage, name + ".csv", HEAD + cols)

        retention = csv(
            "编号留存",
            [
                "基准合格锁定数",
                "同号可见数",
                "身份待定数",
                "本帧未见数",
                "同号可见率",
                "锁定中入选数",
                "手动排除本帧数",
                "本帧入选数",
                "本帧明确且两端入选数",
                "相对基准新增入选明确数",
            ],
        )
        follow = csv(
            "锁定编号明细", ["GUV编号", "同号观测状态", "本帧入选", "筛选说明", "长度单位", *headings(SHAPE[:shape_count])]
        )
        paired = csv(
            "同号荧光配对",
            [
                "GUV编号",
                "两端均入选",
                "通道编号",
                "通道名",
                "荧光单位",
                "与基准相比变化的已知条件",
                "基准曝光(ms)",
                "本帧曝光(ms)",
                *headings(LIGHT, True),
            ],
        )
        qc = csv(
            "采集与读数检查",
            [
                "通道编号",
                "通道名",
                "本帧曝光(ms)",
                "本帧增益",
                "与基准相比变化的已知条件",
                "本帧通道最大相对时差(s)",
                "入选饱和区域数",
                "入选有效固定核心数",
                "全视野背景P20",
                "采用标定(µm/px)",
            ],
        )
        with (stage / "形状与变化.html").open("w", encoding="utf8") as out:
            out.write(
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>形状与变化 · GUV Studio</title><style>'
            )
            out.write((VIEWER / "shape.css").read_text("utf8"))
            out.write(
                '</style><body class="morph-page"><main id="shape-report"></main><script type="application/json" id="shape-data">['
            )
            for index, f in enumerate(fields):
                key = f["key"]
                frames = f["frames"]
                anchor = cohort["frames"].get(key, frames[0]["sourceFrame"])
                source = next(fr for fr in frames if fr["sourceFrame"] == anchor)
                locked = writers["locked"].get(key, set())
                chosen = writers["selected"].get(key, {})
                reasons = writers["reasons"].get(key, {})
                uncertain = ambiguous(f)
                names = f["channels"]
                info = dict(
                    label=f["label"],
                    key=key,
                    unit=f["spatialUnit"],
                    signalUnit=f.get("signalUnit", ""),
                    brightfieldOnly=f.get("brightfield") is not None and f.get("brightfield") == f.get("primary"),
                    channels=names,
                    anchor=anchor,
                    locked=sorted(locked),
                    frames=[],
                    version=version,
                    shapeMode=mode,
                    pixelUm=f.get("pixelUm"),
                )
                if index:
                    out.write(",")
                selected_ids = set()
                warnings = set()
                valid_n = observed = 0
                if not f.get("pixelUm"):
                    warnings.add("未标定")

                def rows(fr):
                    t = fr["sourceFrame"]
                    result = {}
                    for i, o in enumerate(fr["objects"]):
                        keep = i in chosen.get(t, ())
                        if not keep and o[0] not in locked:
                            continue
                        why = reasons[t][i]
                        certain = o[8] != "身份待定" and o[0] not in uncertain
                        measured = metrics(o) if mode != "off" else [None] * 7
                        d, _ = final_size(o, f.get("circleSize") is True)
                        light = [signals(o, ch["id"]) for ch in names]
                        result[o[0]] = (
                            [
                                o[0],
                                keep,
                                certain,
                                why,
                                d,
                                *measured,
                                *[v for vals, _, _ in light for v in vals],
                            ],
                            light,
                        )
                    return result

                initial = rows(source)
                first = {id_ for id_, (row, _) in initial.items() if row[1] and row[2]}
                for fr in frames:
                    check()
                    t = fr["sourceFrame"]
                    base = [key, f["label"], t, fr.get("minute"), anchor]
                    current = initial if fr is source else rows(fr)
                    records = [v for v in current.values() if v[0][1]]
                    ids = {row[0] for row, _ in records if row[2]}
                    selected_ids.update(ids)
                    observed += len(records)
                    valid_n += sum(row[4 if mode == "off" else 5] is not None for row, _ in records)
                    stamps = [metadata(fr, ch["id"]).get("delta_s") for ch in names]
                    lag = (
                        round(max(stamps) - min(stamps), 5)
                        if len(stamps) > 1
                        and all(isinstance(v, (int, float)) and math.isfinite(v) for v in stamps)
                        else None
                    )
                    if lag:
                        warnings.add("通道采集有时差")
                    flags = []
                    for j, ch in enumerate(names):
                        c = ch["id"]
                        now = metadata(fr, c)
                        delta = changed(metadata(source, c), now)
                        if delta:
                            warnings.add("、".join(delta) + "变化")
                        if now.get("exposure_ms") is None:
                            warnings.add("曝光未记录或不完整")
                        clipped = sum(light[j][1] for _, light in records)
                        if clipped:
                            warnings.add("存在饱和读数")
                        bg = [light[j][2] for _, light in records if light[j][2] is not None]
                        valid = sum(light[j][0][0] is not None for _, light in records)
                        flags.append(
                            [
                                now.get("exposure_ms"),
                                now.get("gain"),
                                "、".join(delta),
                                lag,
                                clipped,
                                valid,
                                round(fmean(bg), 5) if bg else None,
                            ]
                        )
                        qc([*base, c + 1, ch["name"], *flags[-1], f.get("pixelUm")])
                    n = tentative = masked = 0
                    for id_ in sorted(locked):
                        row, light = current.get(id_, (None, None))
                        found = row is not None and row[2]
                        pending = row is not None and not found
                        n += int(found)
                        tentative += int(pending)
                        excluded = row is not None and row[3] == "排除本帧"
                        masked += int(excluded)
                        good = found and not excluded
                        before, reference = initial[id_]
                        follow(
                            [
                                *base,
                                id_,
                                "明确" if found else "待定" if pending else "未见",
                                "是" if row and row[1] else "否",
                                row[3] if row else "无同号记录",
                                f["spatialUnit"],
                                *pair_values(before[4:4 + shape_count], row[4:4 + shape_count] if good else [None] * shape_count),
                            ]
                        )
                        if not good:
                            continue
                        for j, ch in enumerate(names):
                            c = ch["id"]
                            paired(
                                [
                                    *base,
                                    id_,
                                    "是" if row[1] and before[1] else "否",
                                    c + 1,
                                    ch["name"],
                                    f.get("signalUnit", ""),
                                    flags[j][2],
                                    metadata(source, c).get("exposure_ms"),
                                    flags[j][0],
                                    *pair_values(reference[j][0], light[j][0], True),
                                ]
                            )
                    keep = len(locked)
                    retention(
                        [
                            *base,
                            keep,
                            n,
                            tentative,
                            keep - n - tentative,
                            round(n / keep, 7) if keep else None,
                            len(locked & ids),
                            masked,
                            len(records),
                            len(first & ids),
                            len(ids - first),
                        ]
                    )
                    info["frames"].append(
                        dict(
                            n=t,
                            minute=fr.get("minute"),
                            rows=[x for x, _ in records],
                            qc=flags,
                            retention=[n, tentative, keep - n - tentative, masked],
                        )
                    )
                info["warnings"] = sorted(warnings)
                out.write(
                    json.dumps(info, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace(
                        "<", "\\u003c"
                    )
                )
                sections.append(
                    f"<tr><td>{escape(str(key))} · {escape(f['label'])}</td><td>{anchor}</td><td>{len(locked)}</td><td>{len(selected_ids)}</td><td>{valid_n} / {observed}</td><td>{escape('，'.join(sorted(warnings)) or '未发现已知变化')}</td></tr>"
                )
            out.write("]</script><script>")
            out.write((VIEWER / "shape.js").read_text("utf8"))
            out.write("</script></body></html>")
    links = "" if mode == "off" else (
        '<a href="入选逐帧形状汇总.csv">逐帧形状</a><a href="入选按编号形状.csv">按编号汇总</a>'
        '<a href="入选逐球形状.csv">单球明细</a>'
    )
    title = "尺寸与信号变化" if mode == "off" else "形状与变化"
    return f"""<section><h2>{title}</h2><nav><strong><a href="形状与变化.html">查看整体、单球、配对与重复分组 →</a></strong>
    {links}</nav>
    <table><tr><th>视野</th><th>基准帧</th><th>基准锁定</th><th>入选明确编号</th><th>有效{"直径" if mode == "off" else "形状"} / 入选观测</th><th>采集提醒</th></tr>{"".join(sections)}</table>
    <p>基准锁定只看基准帧的大小、清晰度、明确身份与手动决定。入选名单另计连续性与优选。未见同号不能判为破裂。设置标识 {version}。</p>
    <nav><a href="编号留存.csv">编号留存</a><a href="锁定编号明细.csv">锁定编号明细与变化</a><a href="同号荧光配对.csv">同号荧光配对</a><a href="采集与读数检查.csv">采集与读数检查</a><a href="统计设置.json">统计设置</a></nav></section>"""
