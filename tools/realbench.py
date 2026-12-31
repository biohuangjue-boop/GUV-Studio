"""Run the desktop workflow against a private, lossless GUV-RealBench folder.

No images are distributed with the repository. The manifest is data only.
Use "python -m tools.realbench DATASET --verify" to check the application
reader without running a detector. All results go to a new run directory.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import time
from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from html import escape
from pathlib import Path

import guvstudio
import numpy as np

from guvstudio.core.models import Options
from guvstudio.desktop.jobs import RunSettings, run_snapshot
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.imaging.sources import source_data
from guvstudio.measurement.size import final_size
from guvstudio.selection.postselection import load_project
from guvstudio.selection.track_control import relink_settings
from guvstudio.selection.track_stability import evaluate, signed_numbers

GROUPS = {
    "quick": {"快测"},
    "challenge": {"快测", "完整"},
    "whole": {"整幅"},
    "all": {"快测", "完整", "整幅"},
}
NAMES = {
    "id": "片段",
    "title": "检查内容",
    "frames": "帧",
    "detections": "检出记录",
    "measured": "直径可测",
    "assigned": "编号明确",
    "clear_measured": "稳定清晰可测",
    "gaps": "同号缺口",
    "continuous": "连续缺口",
    "missing": "中间缺帧",
    "full": "完整轨迹",
    "full_measured": "全程可测",
    "recovered": "双端补找",
    "remeasured": "外缘复测",
    "step_alerts": "大步长提示",
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def select(root, suite, ids):
    manifest = json.loads((root / "cases.json").read_text("utf-8-sig"))
    if manifest["schema"] != "guv-realbench-1":
        raise ValueError("无法读取此版本的基准清单。")
    cases = [
        c
        for c in manifest["cases"]
        if (c["id"] in ids if ids else c["tier"] in GROUPS[suite])
    ]
    found = {c["id"] for c in cases}
    if not cases or len(found) != len(cases) or ids and set(ids) != found:
        raise ValueError("片段编号缺失或重复。")
    return cases


def verified_source(root, case):
    """Require both file integrity and a bit-exact round trip through app intake."""
    path = (root / case["path"]).resolve(strict=True)
    if not path.is_relative_to(root) or not path.name.lower().endswith(".ome.tif"):
        raise ValueError("基准图像应位于基准目录内，格式为 OME-TIFF。")
    if sha(path) != case["sha256"]:
        raise ValueError(f"{path.name} 的校验值不符。请检查基准数据副本。")
    detected, errors = inspect_inputs([path])
    if errors or len(detected) != 1:
        raise ValueError(f"{path.name} 导入失败，{errors}")
    src = replace(
        detected[0].source, egfp=case["primary"], membrane=case["membrane"],
        locator_channel=case["locator"], z=0,
    )
    data = source_data(src)
    nt, nc, h, w = case["shape"]
    frames = case["frames"]
    if (
        not math.isclose(src.pixel_um or 0, case["umPerPx"], rel_tol=1e-7)
        or [data.channel_names[j] for j in range(nc)] != case["channels"]
        or not 0 <= case["locator"] < nc
        or len(frames) != nt
        or len(set(frames)) != nt
        or len(case["planes"]) != nt * nc
    ):
        raise ValueError(f"{path.name} 通道、帧号或像素标定不匹配。")
    seconds = data.seconds_by_scene.get(0, ())
    expected = case.get("seconds", [])
    if len(seconds) != len(expected) or not np.allclose(seconds, expected, rtol=0, atol=1e-6):
        raise ValueError(f"{path.name} 时间轴不匹配。")
    for i, check in enumerate(case["planes"]):
        t, ch = divmod(i, nc)
        plane = data.plane(0, 0, t, ch)
        if (
            int(check["frame"]) != frames[t]
            or check["channel"] != ch
            or str(plane.dtype) != case["dtype"]
            or plane.shape != (h, w)
            or hashlib.sha256(np.ascontiguousarray(plane).tobytes()).hexdigest() != check["sha256"]
        ):
            raise ValueError(f"{path.name} 原始第 {frames[t]} 帧，通道 {ch + 1} 像素或顺序异常。")
    return src


def gap_summary(tracks, n_frames):
    if n_frames < 2:
        return dict(gaps=None, continuous=None, missing=None, full=None, full_measured=None)
    holes = [
        b[0] - a[0] - 1
        for track in tracks.values()
        for a, b in zip(track, track[1:])
        if b[0] > a[0] + 1
    ]
    return dict(
        gaps=len(holes), continuous=sum(n > 1 for n in holes), missing=sum(holes),
        full=sum(len(track) == n_frames for track in tracks.values()),
        full_measured=sum(
            len(track) == n_frames and all(item[1] for item in track) for track in tracks.values()
        ),
    )


def summarize(case, field):
    frames = field["frames"]
    if (
        len(frames) != len(case["frames"]) or field["locator"] != case["locator"]
        or (field["height"], field["width"]) != tuple(case["shape"][2:])
        or not math.isclose(field["pixelScale"], case["umPerPx"], rel_tol=1e-7)
    ):
        raise ValueError(f"{case['id']} 分析输出与输入片段不符。")
    ids = signed_numbers(field)
    kept = evaluate(field, "balanced", clear_only=True)["kept"]
    tracks = defaultdict(list)
    points = []
    alerts = 0
    roll = hashlib.sha256()
    for i, fr in enumerate(frames):
        if fr["sourceFrame"] != i + 1 or len(set(map(abs, ids[i]))) != len(fr["objects"]):
            raise ValueError(f"{case['id']} 原始帧序或单帧编号异常。")
        accepted = set(kept[i])
        for j, o in enumerate(fr["objects"]):
            n = ids[i][j]
            d, _ = final_size(o, circle=bool(field.get("circleSize")))
            x, y = o[1:3]
            r = (o[23] or 0) / (2 * field["pixelScale"])
            if n > 0:
                track = tracks[n]
                if track:
                    t, _, x0, y0, r0 = track[-1]
                    if t + 1 == i and min(r, r0) > 0 and math.hypot(x-x0, y-y0) > max(r, r0):
                        alerts += 1
                track.append((i, d is not None, x, y, r))
            point = dict(
                case=case["id"], local=i + 1, source=case["frames"][i], id=abs(n), assigned=n > 0,
                camera_x=x+case["crop"][0], camera_y=y+case["crop"][1], radius_px=r,
                diameter_um=d, kept=j in accepted, recovered="双端实测" in (o[9] or ""),
                remeasured="外缘复测" in (o[9] or ""),
            )
            points.append(point)
            roll.update(json.dumps(point, sort_keys=True, allow_nan=False).encode())
    return dict(
        id=case["id"], title=case["title"], frames=len(frames), detections=len(points),
        measured=sum(p["diameter_um"] is not None for p in points),
        assigned=sum(p["assigned"] for p in points),
        clear_measured=sum(p["kept"] and p["diameter_um"] is not None for p in points),
        **gap_summary(tracks, len(frames)),
        recovered=sum(p["recovered"] for p in points), remeasured=sum(p["remeasured"] for p in points),
        step_alerts=alerts if len(frames) > 1 else None, observation_digest=roll.hexdigest(),
        candidate=field.get("candidateMode"), outline=field.get("outlineMethod"),
    ), points


def table(path, rows, columns):
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(columns.values())
        for row in rows:
            writer.writerow([row.get(k) for k in columns])


def compare_reference(info, reference):
    """Match inputs and parameters first. A changed output is a review target, not an accuracy score."""
    if (
        info["manifest"] != reference["manifest"]
        or info["settings"] != reference["settings"]
    ):
        return []
    old = {r["id"]: r for r in reference["rows"]}
    results = []
    for row in info["rows"]:
        key = row["id"]
        if key not in old or info["inputs"][key] != reference["inputs"].get(key):
            continue
        previous = old[key]
        changes = {
            name: row[name] - previous[name] if row[name] is not None and previous[name] is not None else None
            for name in NAMES
            if name not in ("id", "title")
        }
        results.append(dict(
            id=key, matching=row["observation_digest"] == previous["observation_digest"], **changes,
        ))
    return results


def report(root, project, info):
    data = info["rows"]
    columns = {**NAMES, "candidate": "实际找球", "outline": "描边", "observation_digest": "观测指纹"}
    table(root / "metrics.csv", data, columns)
    (root / "run.json").write_text(
        json.dumps(info, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8"
    )
    header = "".join(f"<th>{escape(v)}</th>" for v in NAMES.values())
    body = ""
    for r in data:
        cells = "".join(f"<td>{escape(str(r[k])) if r[k] is not None else '—'}</td>" for k in NAMES)
        body += "<tr>" + cells + "</tr>"
    comparison = "没有相同参数和输入的参考结果。"
    if info.get("comparison"):
        rows = info["comparison"]
        changed = [r["id"] for r in rows if not r["matching"]]
        same = len(rows) - len(changed)
        comparison = f"匹配 {len(rows)} 组参考结果，逐帧观测完全一致 {same} 组。"
        if changed:
            comparison += "建议核对 " + escape("、".join(changed)) + "。差异本身不能证明改进或退化。"
        comparison += ' <a href="delta.csv">查看本次减参考的差值</a>'
        table(
            root / "delta.csv", rows,
            {"id": "片段", "matching": "观测指纹一致", **{k: NAMES[k] for k in rows[0] if k in NAMES and k != "id"}},
        )
    query = escape(project.name, quote=True)
    text = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>GUV Studio · 真实片段回归</title><style>
body{{margin:4vw;background:#f2f7f6;color:#193d42;font:15px/1.7 system-ui,'Microsoft YaHei'}}
table{{background:white;border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}
th,td{{border-bottom:1px solid #dfebea;padding:9px;text-align:right;white-space:nowrap}}
th{{background:#0a5f56;color:white;font-weight:500}}td:nth-child(2){{text-align:left}}
a{{color:#04665f;margin-right:2em}}article{{overflow:auto}}p{{max-width:85em}}
</style><body><small>GUV STUDIO　{escape(info["version"])}　/　REALBENCH</small>
<h1>真实片段回归　{len(data)} 组</h1>
<p>处理 {sum(r['frames'] for r in data)} 帧，用时 {info["seconds"]:.1f} 秒。每一行是一段独立输入，同一来源的裁剪与整幅不能合并成总体样本。</p>
<p><a href="{query}/单球原图与轨迹.html">查看原图与编号</a>
<a href="metrics.csv">指标表</a><a href="points.csv">逐帧坐标</a><a href="run.json">参数与校验信息</a></p>
<article><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></article>
<p>{comparison}</p>
<h2>怎样判断变化</h2>
<p>检出记录按帧计，包含待定位置。直径按最终测量边界统计。稳定清晰可测须通过标准清晰单球和均衡稳定筛选。完整轨迹要求每帧都有同一明确编号，全程可测还要求每帧都有实测直径。单帧无法评价连续性。</p>
<p>同号缺口只计两个明确观测之间的空段。连续缺口至少缺两帧。大步长提示指相邻帧中心移动超过两端较大检测半径，未校正漂移。缺口少也可能是拆号或漏检，须结合原图、编号和完整轨迹核对。这里没有全量人工真值，不能据此计算准确率。</p>
</body></html>"""
    (root / "index.html").write_text(text, encoding="utf8")


def main(argv=None):
    parser = argparse.ArgumentParser(description="使用桌面分析流程运行本地真实图像小基准。")
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--suite", choices=GROUPS, default="quick")
    parser.add_argument("--ids", nargs="+", help="只运行指定片段编号，覆盖 --suite")
    parser.add_argument("--verify", action="store_true", help="只检查像素和成像信息")
    parser.add_argument("--workers", type=int, choices=range(1, 33), default=min(os.cpu_count() or 4, 8))
    parser.add_argument("--gap", type=int, choices=(0, 6, 12, 90), default=90)
    parser.add_argument("--strength", type=int, choices=range(13), default=5)
    parser.add_argument("--policy", choices=("balanced", "quality", "quantity"), default="quantity")
    parser.add_argument("--mode", choices=("auto", "multiscale", "free_outline"), default="auto")
    parser.add_argument("--reference", type=Path, help="与给定的 run.json 对照，默认读取样本目录的 reference.json")
    parser.add_argument("--output", type=Path, help="结果父目录。每次创建独立子目录。")
    args = parser.parse_args(argv)
    root = args.dataset.resolve(strict=True)
    cases = select(root, args.suite, args.ids)
    inputs = []
    for i, c in enumerate(cases, 1):
        inputs.append((f"{i:02}", verified_source(root, c)))
        print("校验通过", c["id"], c["title"], flush=True)
    if args.verify:
        return
    destination = (args.output or root / "runs") / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destination.mkdir(parents=True)
    strategy = {} if args.policy == "balanced" else {"detection_policy": args.policy}
    if args.mode != "auto":
        strategy["candidate_mode"] = args.mode
    link = relink_settings(args.strength)
    if args.gap and args.strength:
        link = {**link, "same_id_gap": args.gap}
    settings = RunSettings(
        inputs=tuple(inputs), destination=destination, strategy=strategy, fit="recommended",
        cohort=dict(mode="all", frames={}), relink=link, clear=False, strictness="standard",
        stability="balanced", ranges={"µm": (0, 0)}, top_n=None, regions=Options.region_widths,
    )
    start = time.perf_counter()
    last = -10

    def progress(_, __, text):
        nonlocal last
        now = time.perf_counter() - start
        if now >= last + 5:
            print(f"{now:.1f}s", text, flush=True)
            last = now

    output = Path(run_snapshot(
        settings, workers=args.workers, count=None, existing=None, trial_project=None, parent_path=None,
        progress=progress, stopped=lambda: False,
    ))
    seconds = time.perf_counter() - start
    fields = {f["key"]: f for f in load_project(output).fields}
    if len(fields) != len(cases):
        raise ValueError("基准片段数量与结果视野数不符。")
    rows, points = [], []
    for i, c in enumerate(cases, 1):
        row, locations = summarize(c, fields[f"{i:02}_00"])
        rows.append(row)
        points.extend(locations)
    keys = list(points[0]) if points else ["case", "local", "source", "id"]
    table(destination / "points.csv", points, {k: k for k in keys})
    info = dict(
        version=guvstudio.__version__, schema="guv-realbench-run-1", seconds=round(seconds, 3),
        python=platform.python_version(), platform=platform.platform(), manifest=sha(root / "cases.json"),
        settings=settings.payload(), workers=args.workers, project=output.name,
        inputs={c["id"]: c["sha256"] for c in cases}, rows=rows,
    )
    reference = args.reference or root / "reference.json"
    if args.reference or reference.is_file():
        baseline = json.loads(reference.read_text("utf-8-sig"))
        info["comparison"] = compare_reference(info, baseline)
        info["reference"] = dict(version=baseline.get("version"), sha256=sha(reference))
    report(destination, output, info)
    print(destination / "index.html", flush=True)
    if info.get("comparison"):
        matching = sum(row["matching"] for row in info["comparison"])
        print("逐帧观测与参考一致", matching, "/", len(info["comparison"]))


if __name__ == "__main__":
    main()
