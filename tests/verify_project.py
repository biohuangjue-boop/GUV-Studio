"""Read-only consistency checks for a GUV Studio smart analysis project.

    python tests/verify_project.py PROJECT_DIRECTORY [--json]

Uses only the Python standard library. Reads the saved results, never executes
study.js, and does not need the original microscopy files. Matching records
cannot establish whether an image really shows the same vesicle over time.
"""

import argparse
import csv
import hashlib
import json
import math
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.project.reader import StudyReader

REFERENCE = ["Name", "Time", "Scene", "Area", "At647", "EGFP", "Diameter", "Group"]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def file_in(directory, name):
    path = (directory / name).resolve()
    check(path.is_relative_to(directory) and path.is_file(), f"项目文件缺失或路径无效 · {name}")
    return path


def read_json(root, name):
    with file_in(root, name).open(encoding="utf-8-sig") as handle:
        return json.load(handle)


def matches(text, value):
    if value is None:
        return text == ""
    if isinstance(value, str):
        return text == value
    return (
        text != "" and math.isfinite(value) and math.isclose(float(text), value, rel_tol=1e-10, abs_tol=1e-5)
    )


def next_row(reader, columns, source):
    row = next(reader, None)
    check(row is not None and len(row) == columns, f"{source} · 第 {reader.line_num} 行缺失或列数异常")
    return row


def read_measurements(root, metadata, totals):
    """Cross-check each raw measurement, including each saved per-channel value."""
    cohorts = metadata["cohorts"]
    channels = [c["quantified_channels"] for c in cohorts]  # exported channel numbers are one-based
    channel_keys = [{str(ch["id"] - 1) for ch in group} for group in channels]

    def frame(i, ordinal, fr):
        key, t = cohorts[i]["field"], fr["sourceFrame"]
        location = f"{key} · 第 {t} 帧"
        objects, keys = fr["objects"], fr["candidateKeys"]
        check(len(objects) == len(keys) == len(set(keys)), location + " · 候选号缺失或重复")
        tracks = {}
        manual = set()
        edits = fr.get("manualContours", {})
        for obs, candidate in zip(objects, keys):
            track = obs[0]
            where = f"{location} · {track}"
            check(track.startswith(key + "_G") and track not in tracks, where + " · 编号无效或重复")
            check(candidate and len(obs) >= 26, where + " · 候选或实测记录不完整")
            check(set(obs[13]) == channel_keys[i] == set(obs[25]), where + " · 核心或膜区通道不完整")
            tracks[track] = (candidate, obs[8])
            if track in edits:
                edit = edits[track]
                check(str(obs[14]).startswith("原图人工"), where + " · 人工轮廓与边界来源不符")
                points = edit["points"]
                check(3 <= len(points) <= 1024 and len(obs[10]) == 2 * len(points), where + " · 人工轮廓不完整")
                if edit["original"] is None:
                    expected = hashlib.sha256(f"manual/{track}/{t}".encode()).hexdigest()[:32]
                    check(candidate == expected, where + " · 补画观测的独立候选号不符")
                    manual.add(track)
                else:
                    check(edit["original"][0] == track, where + " · 人工修正改变了编号")
                totals["manualEdits"] += 1
            row = next_row(detail, len(dh), "逐帧GUV实测明细.csv")
            check(
                (row[0], int(row[3]), int(row[4]), row[6], row[7], row[8])
                == (key.split("_")[0], ordinal, t, track, obs[8], obs[9]),
                where + " · 逐帧明细定位或编号不符",
            )
            for col, index in (
                (9, 1),
                (10, 2),
                (11, 4),
                (12, 11),
                (13, 3),
                (15, 5),
                (18, 6),
                (19, 7),
                (39, 19),
                (40, 20),
                (43, 23),
            ):
                check(matches(row[col], obs[index]), f"{where} · 逐帧明细「{dh[col]}」不符")
            for ch in channels[i]:
                signal = next_row(multi, len(mh), "多通道荧光实测.csv")
                channel = str(ch["id"] - 1)
                check(
                    signal[:7] == row[:7] and int(signal[7]) == ch["id"] and signal[8] == ch["name"],
                    where + " · 多通道荧光编号、通道或帧不符",
                )
                for first, length, values in ((9, 8, obs[13][channel]), (18, len(mh) - 18, obs[25][channel])):
                    check(len(values) == length, where + " · 荧光实测字段缺失")
                    for j, value in enumerate(values, first):
                        if not matches(signal[j], value):
                            raise ValueError(f"{where} · {ch['name']}「{mh[j]}」不符")
                totals["signals"] += 1
            totals["pending"] += int(obs[8] == "身份待定")
        totals["observations"] += len(tracks)
        totals["frames"] += 1
        check(not edits.keys() - tracks.keys(), location + " · 人工修正缺少观测")
        return dict(t=t, tracks=tracks, additions=manual, source=fr.get("sourceFile"), candidates=fr["candidates"])

    with (
        file_in(root, "results/逐帧GUV实测明细.csv").open(encoding="utf-8-sig", newline="") as d,
        file_in(root, "results/多通道荧光实测.csv").open(encoding="utf-8-sig", newline="") as m,
        file_in(root, "data/study.js").open(encoding="utf-8-sig") as source,
    ):
        detail, multi = csv.reader(d), csv.reader(m)
        dh, mh = next_row(detail, 44, "逐帧实测表"), next(multi)
        check(len(mh) in (28, 33), "多通道表分区数量不符")
        check(dh[6] == mh[6] == "GUV 编号" and mh[7] == "通道编号", "实测表列名不符")
        data = StudyReader(source).read(frame)
        check(next(detail, None) is None and next(multi, None) is None, "实测表存在多余记录")
    return data


def check_catalog(db, field):
    key, version = field["key"], field["candidateVersion"]
    record = db.execute("SELECT recipe FROM revisions WHERE field=? AND version=?", (key, version)).fetchone()
    check(record, f"{key} · 候选库缺少当前版本 {version}")
    recipe = json.loads(record[0])
    for attribute in ("locator", "width", "height"):
        check(recipe[attribute] == field[attribute], f"{key} · 候选库 {attribute} 不符")
    times = [
        n
        for (n,) in db.execute(
            "SELECT frame FROM frames WHERE version=? AND in_scope=1 ORDER BY frame", (version,)
        )
    ]
    check(times == [fr["t"] for fr in field["frames"]], f"{key} · 候选库中追踪范围与帧号不符")
    query = """SELECT m.track, m.observation, m.state, o.observation
               FROM membership m LEFT JOIN observations o
               ON o.field=? AND o.frame=m.frame AND o.observation=m.observation
               WHERE m.version=? AND m.frame=?"""
    assigned = 0
    for fr in field["frames"]:
        rows = db.execute(query, (key, version, fr["t"]))
        expected, seen, count = fr["tracks"], set(), 0
        where = f"{key} · 第 {fr['t']} 帧"
        for track, candidate, state, found in rows:
            count += 1
            check(found, where + " · 候选库缺少观测数据")
            if track is not None:
                check(
                    track not in seen and expected.get(track) == (candidate, state),
                    where + f" · {track} 的候选号或身份状态与数据库不符",
                )
                seen.add(track)
        # Catalog snapshots precede identity assignment. Duplicate candidates
        # can remain in the archive without contributing a measured observation.
        check(len(seen) <= fr["candidates"] <= count, where + " · 候选总数不符")
        # New hand-drawn observations have provenance in the edit layer only.
        # Verify the complete immutable automatic catalog independently.
        check(seen == expected.keys() - fr["additions"], where + " · 候选库与自动轨迹关联不符")
        assigned += len(seen)
    (total,) = db.execute("SELECT COUNT(track) FROM membership WHERE version=?", (version,)).fetchone()
    check(assigned == total, f"{key} · 候选库有额外的轨迹关联")


def check_fields(root, data, metadata, totals):
    fields = data["fields"]
    keys = [f["key"] for f in fields]
    check(keys and len(keys) == len(set(keys)), "视野清单为空或重复")
    check(keys == [c["field"] for c in metadata["cohorts"]], "分析参数的视野清单不符")
    references = [f["referenceCsv"] for f in fields if f.get("referenceCsv")]
    check(references == [r["path"] for r in metadata.get("reference_csv", [])], "分析参数的参考表清单不符")
    context = read_json(root, "data/review_context.json")
    check(keys == [f["key"] for f in context["fields"]], "复核索引视野清单不符")
    db_path = file_in(root, "data/GUV候选库.sqlite")
    # immutable prevents journal or shared-memory side files from being created.
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for f, cohort, index in zip(fields, metadata["cohorts"], context["fields"], strict=True):
            key, frames = f["key"], f["frames"]
            channels = [dict(id=c["id"] + 1, name=c["name"]) for c in f["channels"]]
            ids = {c["id"] for c in f["channels"]}
            check(len(ids) == len(channels) and f["primary"] in ids, key + " · 主通道缺失或通道重复")
            check(
                channels == cohort["quantified_channels"] and f["locator"] + 1 == cohort["locator_channel"],
                key + " · 定位或定量通道与分析参数不符",
            )
            times = [fr["t"] for fr in frames]
            check(times and times[0] > 0 and times == sorted(set(times)), key + " · 帧序列为空、乱序或重复")
            check(times == [fr["sourceFrame"] for fr in index["frames"]], key + " · 复核索引帧号不符")
            check(1 <= int(f["file"]) <= len(metadata["inputs"]), key + " · 源文件号超出清单")
            source = metadata["inputs"][int(f["file"]) - 1]
            check(source["egfp"] == f["primary"], key + " · 主通道与分析参数不符")
            if source.get("locator_channel") is not None:
                check(f["locator"] == source["locator_channel"], key + " · 与指定定位通道不符")
            if f["format"] == "图片序列" and source.get("files"):
                for fr in frames:
                    check(
                        fr["source"] == Path(source["files"][fr["t"] - 1]).name,
                        f"{key} · 第 {fr['t']} 帧的源文件名不符",
                    )
            check_catalog(db, f)
            continuous = set(frames[0]["tracks"])
            for fr in frames[1:]:
                continuous.intersection_update(fr["tracks"])
            totals["continuous"] += len(continuous)
            totals["fields"] += 1


def rows(directory, name):
    with file_in(directory, name).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        check(
            reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
            f"{name} · 表头缺失或重复",
        )
        for row in reader:
            check(None not in row and None not in row.values(), f"{name} · 第 {reader.line_num} 行列数不符")
            yield row


def check_track_summary(directory, channel_no, channels, resolved, measured):
    """Require a complete summary of confirmed identities, including n=0 and n=1."""
    file_in(directory, "单球统计.html")
    sizes, signals = set(), set()

    def numeric(row, prefix, n):
        mean, sd = row[prefix + "均值"], row[prefix + "样本标准差"]
        check(bool(mean) == (n > 0) and (not mean or math.isfinite(float(mean))), f"{prefix} 均值与帧数不符")
        check(bool(sd) == (n > 1) and (not sd or 0 <= float(sd) < math.inf), f"{prefix} SD 与帧数不符")

    for row in rows(directory, "按编号轨迹.csv"):
        key = row["视野编号"], row["GUV编号"]
        check(key not in sizes and key in resolved, f"单球汇总包含重复或未入选的编号 · {key}")
        check(int(row["入选身份明确帧数"]) == resolved[key], f"身份明确帧数不符 · {key}")
        check(int(row["入选尺寸实测帧数"]) == measured[key], f"实测帧数不符 · {key}")
        for label in ("实测等效直径", "实测截面积"):
            numeric(row, label, measured[key])
        sizes.add(key)
    check(sizes == set(resolved), "单球尺寸表缺少已确定的入选编号")
    for row in rows(directory, "单球通道统计.csv"):
        key = row["视野编号"], row["GUV编号"]
        cell = key, channel_no(row)
        check(key in resolved and cell not in signals, f"单球通道出现未知或重复的编号 · {cell}")
        check(int(row["入选身份明确帧数"]) == resolved[key], f"单球通道帧数不符 · {cell}")
        metrics = [s.removesuffix("有效帧数") for s in row if s.endswith("有效帧数")]
        check(len(metrics) >= 2, f"单球通道缺少原始值或扣背景值 · {cell}")
        for name in metrics:
            count = int(row[name + "有效帧数"])
            check(0 <= count <= resolved[key], f"通道有效帧数超出范围 · {cell}")
            numeric(row, name, count)
        signals.add(cell)
    check(len(signals) == sum(len(channels[k]) for k, _ in sizes), "单球统计表缺少通道")


def check_confirmed(root, data, totals):
    directory = root / "正式统计"
    report = read_json(directory, "统计设置.json")
    config = data["simpleAnalysis"]
    check(report["study"] == data["study"], "正式统计的项目编号不符")
    for item in ("cohort", "includedIds", "excludedIds", "excludedObservations", "eventDetection"):
        check(report.get(item) == config.get(item), f"正式统计与复核条件不符 · {item}")
    scope = report["cohort"]
    frames, channels = {}, {}
    for field in data["fields"]:
        key = field["key"]
        start = scope["frames"][key] if scope["mode"] in ("anchor", "since") else 1
        channels[key] = {ch["id"] + 1: ch["name"] for ch in field["channels"]}
        for fr in field["frames"]:
            if fr["t"] >= start:
                frames[key, fr["t"]] = fr["tracks"]

    def frame_key(r):
        return r["视野编号"], int(r["原始帧"])

    def channel_no(r):
        field, n = r["视野编号"], int(r["通道编号"])
        check(channels[field].get(n) == r["通道名"], f"{field} · 通道 {n} 名称不符")
        return n

    counts = {}
    for row in rows(directory, "逐帧计数与尺寸.csv"):
        pos = frame_key(row)
        check(pos in frames and pos not in counts, f"正式统计中帧号无效或重复 · {pos}")
        check(int(row["原始检出数"]) == len(frames[pos]), f"原始检出数不符 · {pos}")
        counts[pos] = int(row["入选数"])
    check(counts.keys() == frames.keys(), "正式统计的逐帧记录不全")
    chosen = {pos: set() for pos in frames}
    resolved, measured = Counter(), Counter()
    for row in rows(directory, "入选逐球观测.csv"):
        pos, track = frame_key(row), row["GUV编号"]
        check(track in frames[pos] and track not in chosen[pos], f"未知或重复的入选观测 · {pos} · {track}")
        chosen[pos].add(track)
        if report.get("trackSummaryVersion") and row["身份明确"] == "是":
            key = pos[0], track
            resolved[key] += 1
            measured[key] += int(bool(row["实测等效直径"] and row["实测截面积"]))
    if report.get("trackSummaryVersion"):
        check_track_summary(directory, channel_no, channels, resolved, measured)
    for pos, tracks in chosen.items():
        check(len(tracks) == counts[pos], f"入选逐球观测与逐帧入选数不符 · {pos}")
    coverage = set()
    for row in rows(directory, "入选多通道荧光.csv"):
        pos, track, ch = frame_key(row), row["GUV编号"], channel_no(row)
        k = (pos, track, ch)
        check(track in chosen[pos] and k not in coverage, f"未入选或重复的荧光记录 · {k}")
        coverage.add(k)
    check(len(coverage) == sum(v * len(channels[k[0]]) for k, v in counts.items()), "入选观测缺少定量通道")
    grouped = set()
    for row in rows(directory, "入选组逐帧汇总.csv"):
        pos, ch = frame_key(row), channel_no(row)
        check(
            (pos, ch) not in grouped and int(row["入选数"]) == counts[pos],
            f"入选组汇总重复或计数不符 · {pos} · 通道 {ch}",
        )
        grouped.add((pos, ch))
    check(len(grouped) == sum(len(channels[k[0]]) for k in counts), "入选组逐帧汇总缺少帧或通道")
    if report.get("eventDetection"):
        events = Counter(r["事件类型"] for r in rows(directory, "GUV大小事件.csv"))
        check(events == Counter(report["eventCounts"]), "事件类型与计数不符")
        totals["events"] = sum(events.values())
    totals.update(selected=sum(counts.values()), statisticsFrames=len(counts), groups=len(grouped))
    return chosen, report.get("selectedReferenceCsv", [])


def reference_rows(directory, name):
    with file_in(directory, name).open(encoding="utf-8-sig", newline="") as fp:
        reader = csv.reader(fp)
        check(next(reader, None) == REFERENCE, f"{name} · 参考格式应为 Name 至 Group 八列")
        for row in reader:
            check(len(row) == len(REFERENCE), f"{name} · 第 {reader.line_num} 行列数不符")
            yield (int(row[1]), row[0]), row


def check_references(root, data, selected, names, totals):
    paths = []
    for f in data["fields"]:
        if not f.get("referenceCsv"):
            continue
        key = f["key"]
        expected = {(fr["t"], track) for fr in f["frames"] for track in fr["tracks"]}
        exported = {}
        for pos, row in reference_rows(root, f["referenceCsv"]):
            check(pos in expected and pos not in exported, f"{key} · 参考表包含未知或重复观测 · {pos}")
            exported[pos] = row
        totals["referenceRows"] += len(exported)
        if not f["referenceAll"]:
            continue
        check(expected == exported.keys(), key + " · 全量参考表缺少观测")
        if selected is None:
            continue
        name = f"入选组参考格式/{key}.csv"
        paths.append(name)
        wanted = {(t, track) for (k, t), tracks in selected.items() if k == key for track in tracks}
        for pos, row in reference_rows(root / "正式统计", name):
            check(pos in wanted and row == exported[pos], f"{key} · 入选参考表与原始八列记录不符 · {pos}")
            wanted.remove(pos)
            totals["selectedReferenceRows"] += 1
        check(not wanted, f"{key} · 入选参考表缺少 {len(wanted)} 条观测")
    check(sorted(names) == sorted(paths), "入选参考表文件清单不符")


def validate(project):
    root = Path(project).resolve(strict=True)
    metadata = read_json(root, "分析参数.json")
    totals = Counter(signals=0, pending=0, observations=0)
    data = read_measurements(root, metadata, totals)
    check_fields(root, data, metadata, totals)
    stage = data["simpleAnalysis"]["stage"]
    check(stage in ("trial", "review", "confirmed"), "项目阶段无效")
    check(stage == metadata["simple_analysis"]["stage"], "分析参数中的复核阶段不符")
    selected, names = None, []
    if stage == "confirmed":
        selected, names = check_confirmed(root, data, totals)
    check_references(root, data, selected, names, totals)
    return dict(study=data["study"], stage=stage, totals=dict(totals))


def main():
    parser = argparse.ArgumentParser(description="只读核对 GUV 智能分析项目内的候选、轨迹与统计表。")
    parser.add_argument("project", type=Path, help="试跑、完整复核或已确认项目目录")
    parser.add_argument("--json", action="store_true", help="将核对结果以 JSON 输出到终端")
    args = parser.parse_args()
    try:
        result = validate(args.project)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        csv.Error,
        sqlite3.Error,
    ) as exc:
        print(
            json.dumps(dict(ok=False, error=str(exc)), ensure_ascii=False)
            if args.json
            else f"核对失败 · {exc}",
            file=sys.stderr,
        )
        return 1
    if args.json:
        print(json.dumps(dict(ok=True, **result), ensure_ascii=False))
    else:
        t = result["totals"]
        print(
            f"核对通过 · {result['study']} · {t['fields']} 个视野 · {t['frames']} 帧 · "
            f"{t['observations']} 条逐球观测 · {t['signals']} 条通道实测"
        )
        if "selected" in t:
            print(f"正式统计 · {t['selected']} 条入选观测 · {t['groups']} 条逐帧通道汇总")
        if "referenceRows" in t:
            print(
                f"参考格式 · {t['referenceRows']} 条原始观测 · {t.get('selectedReferenceRows', 0)} 条入选观测"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
