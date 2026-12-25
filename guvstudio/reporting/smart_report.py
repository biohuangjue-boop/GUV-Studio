"""Publish the initial size-selected CSVs, decisions and review links with the mother project."""

import csv
import json
from collections import defaultdict
from html import escape
from statistics import median
from urllib.parse import quote, urlencode

from guvstudio.measurement import region_signal
from guvstudio.measurement.size import final_size, in_range
from guvstudio.measurement.validity import core_valid
from guvstudio.reporting import fluorescence as fluor
from guvstudio.selection.clear_rules import LABELS as CLARITY
from guvstudio.selection.clear_rules import evaluate
from guvstudio.selection.clear_rules import saved as saved_clarity
from guvstudio.selection.postselection import Project, SelectionSpec, export_selection
from guvstudio.selection.track_control import STABILITY_LABELS, relink_level, saved_stability
from guvstudio.selection.track_stability import evaluate as evaluate_stability


def link(path, label):
    return f'<a href="{escape(path, quote=True)}">{escape(label)}</a>'


def interval(low, high, unit):
    if low and high:
        return f"{low:g}–{high:g} {unit}"
    if low or high:
        return f"{'≥' if low else '≤'} {low or high:g} {unit}"
    return f"不限（{unit}）"


def review_links(field, low, high, clear_only=False, clear_strictness="standard"):
    identities = {r["id"]: r for r in field["openIdentity"] if r["provisional"]}
    first = {}
    counts = defaultdict(int)
    for fr in field["frames"]:
        for o in fr["objects"]:
            if clear_only and not evaluate(o[24], clear_strictness)["keep"]:
                continue
            if o[0] in identities and in_range(
                final_size(o, field.get("circleSize") is True)[0], low, high
            ):
                first.setdefault(o[0], fr["sourceFrame"])
                counts[o[0]] += 1
    candidates = sorted(
        first, key=lambda k: (-len(identities[k].get("possibleNumbers", [])), -counts[k], first[k], k)
    )
    return [(k, first[k]) for k in candidates[:6]]


def write_track_summary(stage, study, cancel):
    clear = study["smartAnalysis"].get("clearOnly", False)
    level = saved_clarity(study) if clear else "standard"
    stability = saved_stability(study)
    with (stage / "results/逐球初步统计.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(
            [
                "视野编号",
                "视野",
                "GUV编号",
                "首次原始帧",
                "末次原始帧",
                "观测帧数",
                "形态清晰帧数",
                "身份待定帧数",
                "实测截面积中位数",
                "实测等效直径中位数",
                fluor.CORE_MAIN_MEDIAN,
                "主通道",
                "尺寸单位",
                "强度单位",
                "清晰度判定档位",
                "稳定性筛选档位",
                "稳定段内实测帧数",
                "单帧无法判断保留数",
                *("主通道" + col for col in fluor.REGION_MEDIAN_HEADERS),
            ]
        )

        def middle(values):
            measured = [v for v in values if v is not None]
            return median(measured) if measured else None

        for f in study["fields"]:
            cancel()
            by_id = defaultdict(list)
            screening = (
                evaluate_stability(f, stability, clear_only=clear, clear_strictness=level, check=cancel)
                if stability != "off"
                else None
            )
            for j, fr in enumerate(f["frames"]):
                cancel()
                for i, observation in enumerate(fr["objects"]):
                    reason = screening["reasons"][j][i] if screening else "off"
                    by_id[observation[0]].append((fr["sourceFrame"], observation, reason))
            for id_, hits in by_id.items():
                rows = [o for _, o, _ in hits]
                sizes = [final_size(o, f.get("circleSize") is True) for o in rows]
                writer.writerow(
                    [
                        f["key"],
                        f["label"],
                        id_,
                        hits[0][0],
                        hits[-1][0],
                        len(rows),
                        sum(evaluate(o[24] if len(o) > 24 else None, level)["keep"] for o in rows),
                        sum(o[8] == "身份待定" for o in rows),
                        middle(a for _, a in sizes),
                        middle(d for d, _ in sizes),
                        middle(
                            reading[0]
                            for o in rows
                            if core_valid(reading := (o[13] or {}).get(str(f["primary"])), o[3])
                        ),
                        f["egfpLabel"],
                        f["spatialUnit"],
                        f["signalUnit"],
                        CLARITY[level],
                        STABILITY_LABELS[stability],
                        sum(reason in ("stable", "track_support") for _, _, reason in hits) if screening else None,
                        sum(reason == "single_frame" for _, _, reason in hits) if screening else None,
                        *fluor.region_medians(
                            [region_signal.from_observation(o, f["primary"]) for o in rows]
                        ),
                    ]
                )


def write_preliminary(stage, study, cancel):
    from guvstudio.segmentation.boundary import STRATEGIES
    from guvstudio.segmentation.segment import CANDIDATE_MODES
    from guvstudio.tracking.tracking_profiles import TRACKING_PROFILES

    html = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>GUV 智能分析结果</title>
<style>*{box-sizing:border-box}body{margin:0;background:#f4f7f6;color:#18332d;font:16px/1.65 "Microsoft YaHei UI",sans-serif}main{max-width:980px;margin:auto;padding:24px clamp(16px,4vw,42px) 52px}h1{font-size:32px}h2{font-size:20px;margin:0}section{background:white;border:1px solid #cddcd4;border-radius:8px;margin:16px 0;padding:17px 20px}a{color:#006350;margin-right:14px}nav{display:flex;gap:8px;flex-wrap:wrap}summary{cursor:pointer;color:#24574a}.primary{display:inline-block;background:#146454;color:white;text-decoration:none;padding:6px 14px;border-radius:4px}p{margin:8px 0 14px}</style>
<main><h1>智能分析结果</h1><p>单球数据已保存，等待确认统计方案。</p><nav><a class="primary" href="参数与追踪复核.html">对比参数与逐帧追踪</a><a href="index.html">按编号查看原图与曲线</a></nav>
<section><h2>先看单球，再确认整组统计</h2><p>在对比页调整大小与对照帧，或同步播放两套追踪方案。选好后保存该视野的方案，在桌面“复核 / 调参对比”窗口确认导出每帧清晰单球数量、尺寸分布和稳定轨迹统计。</p>
<nav><a href="results/逐球初步统计.csv">单球初步统计</a><a href="results/逐帧GUV实测明细.csv">每次实测的面积与直径</a><a href="results/多通道荧光实测.csv">单球多通道荧光</a><a href="results/逐帧身份事件.csv">逐帧编号变化</a></nav></section>"""
    ]
    audits = []
    write_track_summary(stage, study, cancel)
    for f in study["fields"]:
        report = f["trackingProfile"]
        tune = f["smartTuning"]
        audits.append(
            dict(
                field=f["key"],
                locator=f["smartLocator"],
                tuning=tune,
                tracking=f["smartTracking"],
                trackingProfile=report,
            )
        )
        html.append(
            "<section><h2>"
            + escape(f["file"] + " · " + f["source"] + " · " + f["label"])
            + "</h2><p>"
            + f"{len(f['frames'])} 帧，保存 {sum(len(fr['objects']) for fr in f['frames']):,} 次初步观测。当前大小范围 "
            + escape(interval(*f["smartSizeRange"], f["spatialUnit"]))
            + "。</p><p>定位通道 "
            + escape(f["smartLocator"]["name"])
            + "，找球采用 "
            + escape(CANDIDATE_MODES[f["candidateMode"]])
            + f"，灵敏度 {tune['selected']['sensitivity']:g}，轮廓采用 "
            + escape(STRATEGIES[f["outlineMethod"]])
            + "。追踪采用 "
            + escape(TRACKING_PROFILES[report["selected"]])
            + "。</p>"
            + "<details><summary>查看推荐依据</summary><p>"
            + escape(report.get("recommendationReason") or report.get("reason", ""))
            + "</p><p>"
            + escape(tune.get("reason", ""))
            + "</p></details>"
            + link("参数与追踪复核.html?" + urlencode({"field": f["key"]}), "对比这个视野")
            + "</section>"
        )
    html.append(
        '<nav><a href="使用说明.html" target="_blank" rel="noopener noreferrer">使用说明 ↗</a><a href="智能分析记录.json" download>下载智能分析记录</a><a href="追踪与尺寸测量方法.html">查看分析方法</a></nav></main></html>'
    )
    if not study.get("simpleAnalysis"):
        (stage / "智能分析结果.html").write_text("".join(html), "utf8")
    record = dict(
        version=2,
        study=study["study"],
        clearStrictness=saved_clarity(study),
        awaitingConfirmation=study["smartAnalysis"]["awaitingConfirmation"],
        ranges=study["smartAnalysis"]["ranges"],
        fields=audits,
    )
    if study.get("simpleAnalysis"):
        config = study["simpleAnalysis"]
        record.update(
            stage=config["stage"],
            strategy=config["strategy"],
            cohort=config["cohort"],
            relink=config["relink"],
            topN=config.get("topN"),
            quality=config.get("quality"),
            stability=saved_stability(study),
            clearOnly=study["smartAnalysis"]["clearOnly"],
        )
        record["trackingStrength"] = relink_level(config["relink"])
    (stage / "智能分析记录.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False), "utf8"
    )


def write_results(stage, final, study, parameters, cancel):
    from guvstudio.core.geometry import fixed_guv_id
    from guvstudio.segmentation.boundary import STRATEGIES
    from guvstudio.segmentation.segment import CANDIDATE_MODES

    fields = study["fields"]
    clear_only = study["smartAnalysis"].get("clearOnly", False)
    clear_strictness = saved_clarity(study)
    # The project is published by a single rename after all reports close.
    # Record its final name as the parent in every initial selection export.
    project = Project(final, study, fields, (), parameters)
    exports, counts = {}, defaultdict(list)
    for unit, (low, high) in study["smartAnalysis"]["ranges"].items():
        cancel()
        keys = [f["key"] for f in fields if f["spatialUnit"] == unit]
        spec = SelectionSpec(
            mode="per_frame",
            metric="measured",
            minimum=low,
            maximum=high,
            clear_only=clear_only,
            clear_strictness=clear_strictness,
        )

        def check_stop():
            cancel()
            return False

        group = "按大小和清晰单球导出" if clear_only else "按所选大小导出"
        result = export_selection(project, spec, stage / group / unit, keys, cancel=check_stop)
        exports[unit] = result.relative_to(stage).as_posix()
        with (result / "重筛逐帧汇总.csv").open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                counts[row["视野编号"]].append(row)
    out = [
        """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>GUV 智能分析结果</title>
<style>*{box-sizing:border-box}body{margin:0;background:#f4f7f6;color:#18332d;font:16px/1.65 "Microsoft YaHei UI",sans-serif}main{max-width:1000px;margin:auto;padding:25px clamp(16px,4vw,40px) 55px}h1{font-size:clamp(28px,4vw,39px);line-height:1.3}h2{font-size:20px;margin:0}p{margin:7px 0 12px}section{background:#fff;border:1px solid #cddcd4;border-radius:7px;margin:15px 0;padding:17px 21px}a{color:#006350;text-underline-offset:3px}nav{display:flex;gap:7px 19px;flex-wrap:wrap}details{margin:12px 0}summary{cursor:pointer;color:#24574a}.flag{color:#834a11}small{color:#506860}table{border-collapse:collapse;font-size:14px}td,th{padding:4px 11px;border-bottom:1px solid #dce6df;text-align:left}</style>
</head><body><main><h1>智能分析结果</h1><p>每个视野分别选择定位通道、找球方法、灵敏度和轮廓策略。全场先追踪全部检出的候选，再按每一帧的实测等效直径导出所选大小。区间内的观测次数按帧累计，同一编号可以出现多次。</p>
<nav><a href="参数与追踪复核.html">对比参数与逐帧追踪</a><a href="index.html">按编号复核全场轨迹</a><a href="results/逐帧身份事件.csv">逐帧编号变化</a><a href="智能分析记录.json" download>下载完整决策记录</a></nav>"""
    ]
    files = [
        ("重筛逐帧汇总.csv", "逐帧计数"),
        ("重筛逐球明细.csv", "逐球面积与直径"),
        ("重筛多通道荧光.csv", "逐球多通道荧光"),
        ("重筛逐帧通道汇总.csv", "逐帧通道汇总"),
        ("重筛编号清单.csv", "入选编号"),
        ("重筛参数.json", "筛选条件"),
    ]
    if clear_only:
        out.append(
            '<p><b>本次只统计清晰近圆的单球。</b> 某帧形态不合格时，该次观测退出计数、大小和荧光统计。全场轨迹和母项目的原始表格保留这些观测，便于核对。后续帧可按原编号重新入选。 <a href="追踪与尺寸测量方法.html#shape-plan">分析口径与对照帧选择</a></p>'
        )
        files.append(("重筛形态排除明细.csv", "按编号查看形态排除原因"))
    for unit, path in exports.items():
        low, high = study["smartAnalysis"]["ranges"][unit]
        title = "清晰单球统计" if clear_only else "按大小导出的数据"
        out.append("<section><h2>" + title + " · " + interval(low, high, unit) + "</h2><nav>")
        for file, label in files:
            out.append(link(quote(path + "/" + file), label))
        out.append("</nav></section>")
    audits = []
    for f in fields:
        cancel()
        rows = counts[f["key"]]
        count = sum(int(r["本帧入选数"]) for r in rows)
        uncertain = sum(int(r["入选身份待定实测数"]) for r in rows)
        tune, loc, tracking = f["smartTuning"], f["smartLocator"], f["smartTracking"]
        low, high = f["smartSizeRange"]
        stats = dict(frames=len(rows), selectedObservations=count, provisionalObservations=uncertain)
        audits.append(
            dict(
                field=f["key"],
                source=f["source"],
                label=f["label"],
                unit=f["spatialUnit"],
                selection=f["smartSizeRange"],
                counts=stats,
                locator=loc,
                tuning=tune,
                tracking=tracking,
            )
        )
        out.append("<section><h2>" + escape(f["file"] + " · " + f["source"] + " · " + f["label"]) + "</h2>")
        if clear_only:
            from guvstudio.reporting.plots import plot_clear_selection

            size_eligible = sum(int(r["大小入围数"]) for r in rows)
            rejected = sum(int(r["形态排除数"]) for r in rows)
            stats.update(sizeEligible=size_eligible, shapeExcluded=rejected)
            label = f"大小入围 {size_eligible:,} 次，形态排除 {rejected:,} 次，清晰单球入选"
            figure = plot_clear_selection(stage / "figures", f, rows)
            out.append(
                link("figures/" + quote(figure), "查看清晰单球逐帧计数、面积及主通道固定核心平均荧光图")
            )
        else:
            label = "范围内有"
        out.append(
            f"<p>{len(rows)} 帧，{label} <b>{count:,}</b> 次观测，其中 {uncertain:,} 次身份待定。"
            f"前后两侧证据确认原编号 {int(tracking['accepted'])} 次（全场）。</p>"
        )
        out.append(
            "<p>定位通道 "
            + escape(loc["name"])
            + "，主定量通道 "
            + escape(f["egfpLabel"])
            + "。找球采用 "
            + escape(CANDIDATE_MODES[f["candidateMode"]])
            + f"，灵敏度 {tune['selected']['sensitivity']:g}，轮廓采用 "
            + escape(STRATEGIES[f["outlineMethod"]])
            + "。</p>"
        )
        if tune.get("needs_review") or loc["lowEvidence"] or count == 0:
            note = tune.get("reason") or "请在原图中检查边界和信噪比。"
            out.append('<p class="flag">建议查看原图。' + escape(note) + "</p>")
        out.append(
            "<nav>"
            + link("筛选后导出.html?" + urlencode({"field": f["key"]}), "查看范围内的轮廓 / 更换对照帧")
            + "</nav>"
        )
        if tracking["bridges"]:
            out.append("<details><summary>查看自动接回原编号的帧</summary><nav>")
            for b in tracking["bridges"]:
                guv = fixed_guv_id(f["key"], b["restoredNumber"])
                out.append(
                    link(
                        "index.html?"
                        + urlencode({"guv": guv, "frame": b["sourceFrame"], "ref": b["previousFrame"]}),
                        f"{guv} · 第 {b['sourceFrame']} 帧",
                    )
                )
            out.append("</nav></details>")
        flagged = review_links(f, low, high, clear_only, clear_strictness) if uncertain else []
        if flagged:
            out.append("<p>优先复核的待定编号（最多列出六个）</p><nav>")
            for guv, frame in flagged:
                out.append(
                    link(
                        "index.html?" + urlencode({"guv": guv, "frame": frame, "ref": max(1, frame - 1)}),
                        f"{guv} · 第 {frame} 帧",
                    )
                )
            out.append("</nav>")
        out.append(
            "<details><summary>代表帧与方案评分</summary><p>原始帧 "
            + "、".join(str(t) for t in tune["representative_frames"])
            + "。"
            + escape(tune.get("reason", ""))
            + "</p><table><tr><th>候选方法</th><th>灵敏度</th><th>原图支持数 / 抽查数</th><th>支持位置覆盖</th><th>综合评分</th></tr>"
        )
        for r in tune["trials"]:
            out.append(
                f"<tr><td>{escape(CANDIDATE_MODES[r['candidate_mode']])}</td><td>{r['sensitivity']:g}</td>"
                f"<td>{r['supported']} / {r['checked']}</td><td>{r['anchor_coverage']:.0%}</td><td>{r['score']:.1f}</td></tr>"
            )
        out.append(
            "</table><small>评分衡量本视野抽查图像上的边界证据和时间一致性。人工标注可用于独立评估准确率。</small></details></section>"
        )
    (stage / "智能分析结果.html").write_text("".join(out) + "</main></body></html>", encoding="utf8")
    record = dict(
        version=1,
        study=study["study"],
        ranges=study["smartAnalysis"]["ranges"],
        clearOnly=clear_only,
        clearStrictness=clear_strictness,
        exports=exports,
        fields=audits,
    )
    (stage / "智能分析记录.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
    )
