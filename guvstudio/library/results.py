"""Measured GUV projects in a shared library. All application data is read, never executed.

Each archive is a deterministic, content-addressed, immutable copy of a single
result. Write only a completed ZIP onto the share, then read it back and
check its digest before making it visible. Restores always get a new directory.
"""

import csv
import hashlib
import json
import math
import ntpath
import re
import shutil
import stat
from collections import Counter
from pathlib import Path
from tempfile import TemporaryFile
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from guvstudio.project.files import project_files
from guvstudio.project.manifest import MANIFEST, REVIEW, STUDY, project_location
from guvstudio.project.staging import staged_directory
from guvstudio.project.templates import TEMPLATES
from guvstudio.review.study_stream import seek_json

CHUNK = 2**20
FORMAL = "正式统计/"
DETAIL = "results/逐帧GUV实测明细.csv"
MULTI = "results/多通道荧光实测.csv"
SELECTED = FORMAL + "入选逐球观测.csv"
SETTINGS = FORMAL + "统计设置.json"
COUNTS = FORMAL + "逐帧计数与尺寸.csv"
GROUP = FORMAL + "入选组逐帧汇总.csv"

# Deliberately avoid broad extension globs. A project root can also contain
# unrelated lab notes, local settings, raw microscopy files or child projects.
ROOT_FILES = {
    *TEMPLATES,
    "index.html",
    "morphometry.html",
    "track_compare.css",
    "候选与版本.html",
    "分析参数.json",
    "分析方法.md",
    "参数与追踪复核.html",
    "智能分析结果.html",
    "智能分析记录.json",
    "自动复核.html",
    "计算记录.json",
    "复核意见与关键帧.json",
    "data/GUV候选库.sqlite",
    "data/review_context.json",
    "data/review_variants.js",
    STUDY,
    "data/previous-regions.jsonl.gz",
    "results/GUV结果汇总.xlsx",
}
RAW_TABLES = {
    "人工轮廓修正记录",
    "全部按编号形状",
    "全部逐帧形状汇总",
    "全部逐球形状",
    "各阶段耗时",
    "多通道荧光实测",
    "多通道逐帧汇总",
    "入组帧策略比较",
    "成像参数",
    "断轨接回记录",
    "漂移接回",
    "疑似分裂",
    "自动复核",
    "逐帧GUV实测明细",
    "逐帧全场计数",
    "逐帧身份事件",
    "逐球初步统计",
    "手动修改核对",
    "固定数量选球排名",
    "入组编号对应",
}
REPORTS = {
    "统计设置.json",
    "index.html",
    "入选组趋势.html",
    "单球统计.html",
    "单球通道统计.csv",
    "形状与变化.html",
    "形态分类.html",
    "形态聚类方法.json",
    *(
        name + ".csv"
        for name in (
            "GUV大小事件",
            "入选多通道荧光",
            "入选按编号形状",
            "入选组逐帧汇总",
            "入选逐帧形状汇总",
            "入选逐球形状",
            "入选逐球观测",
            "同号荧光配对",
            "尺寸分布",
            "当帧清晰与轨迹入选",
            "按编号轨迹",
            "编号留存",
            "逐帧计数与尺寸",
            "采集与读数检查",
            "锁定编号明细",
            "固定数量选球排名",
            "形态逐球明细",
            "形态逐帧汇总",
            "形态按编号汇总",
        )
    ),
}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _directory(path):
    folder = Path(path).expanduser().absolute()
    _require(
        folder.is_dir() and not folder.is_symlink() and not folder.is_junction(), "请使用已连接的实际目录。"
    )
    return folder.resolve(strict=True)


def _file(root, name):
    p = root
    for part in name.split("/"):
        p = p / part
        if p.is_symlink() or p.is_junction():
            raise ValueError("结果包含链接，不能归档或读取。")
    _require(p.is_file() and p.resolve().is_relative_to(root), f"项目缺少 {name}。")
    return p


def _allowed(name):
    if (
        not isinstance(name, str)
        or "\\" in name
        or ":" in name
        or any(p in ("", ".", "..") or p[-1] in " ." or ntpath.isreserved(p) for p in name.split("/"))
    ):
        return False
    if name in ROOT_FILES:
        return True
    if name.startswith("results/") and name.endswith(".csv") and name[8:-4] in RAW_TABLES:
        return True
    if name.startswith(FORMAL) and name[len(FORMAL) :] in REPORTS:
        return True
    return bool(
        re.fullmatch(
            r"data/offline/[0-9]{6}\.js|"
            r"frames/[0-9]+_[0-9]+/[0-9]+_c[0-9]+\.webp|results/候选版本/[0-9a-f]{24}\.csv|"
            r"results/参考格式CSV/[0-9]+/[^/]+\.csv|正式统计/入选组参考格式/[0-9]+_[0-9]+\.csv|"
            r"正式统计/(?:逐帧|单球)计数与尺寸分布_[0-9]+\.png|"
            r"figures/(?:清晰单球逐帧统计|逐帧全场计数)_[0-9]+_[0-9]+\.png|"
            r"figures/(?:主通道(?:绝对强度|逐球热图)(?:_单位[0-9]+)?|GUV等效直径(?:_µm|_px)?)(?:-[0-9]+)?\.png",
            name,
        )
    )


def _json(root, name):
    file = _file(root, name)
    _require(file.stat().st_size <= 128 * CHUNK, "项目参数过大，请核实所选项目。")
    text = file.read_text("utf-8-sig")
    _require(
        not re.search(r'"\s*(?:[a-zA-Z]:[\\/]|\\\\|/(?:Users|home|Volumes)/)', text),
        "项目参数含本机目录，请先用新版导出。",
    )
    data = json.loads(text)
    _require(isinstance(data, dict), "项目参数格式有误。")
    return data


def _source(source):
    path = Path(source)
    _require(not path.is_symlink() and not path.is_junction(), "请直接选择结果目录。")
    folder = _directory(project_location(path)[0])
    _require(not folder.name.endswith(".running"), "该分析仍在写入，请在任务完成后重试。")
    return folder


def _rows(root, file, check):
    with _file(root, file).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        for n, row in enumerate(reader):
            if n % 1024 == 0:
                check()
            yield row


def _summary(root, check):
    meta = _json(root, MANIFEST)
    info, cfg = meta["project_info"], meta["simple_analysis"]
    stage = info["stage"]
    _require(stage in ("review", "confirmed") and cfg["stage"] == stage, "请选择完整的待复核或已确认项目。")
    confirmed = stage == "confirmed"
    for name in (
        REVIEW,
        MULTI,
        *(["正式统计/index.html", "正式统计/入选多通道荧光.csv", GROUP] if confirmed else []),
    ):
        _require(_file(root, name).stat().st_size > 0, f"项目文件为空 · {name}")
    with _file(root, STUDY).open("rb") as stream:
        seek_json(stream)
    names = []
    for source in meta["inputs"]:
        for name in [source["path"], *(source.get("files") or ())]:
            _require(
                isinstance(name, str)
                and name
                and ntpath.basename(name) == name
                and not ntpath.isreserved(name)
                and name not in (".", ".."),
                "项目含本机来源路径，请先用新版导出。",
            )
        names.append(source["path"])
    _require(names and ntpath.basename(info["study"]) == info["study"], "缺少有效的来源名称或项目编号。")
    fields = {}
    channels = {}
    circle = {}
    for co, n in zip(meta["cohorts"], info["frameCounts"], strict=True):
        key = co["field"]
        _require(
            key not in fields and type(n) is int and n > 0 and co["spatial_unit"] in ("µm", "px"),
            "视野清单、标定或帧数有误。",
        )
        labels = {ch["id"]: ch["name"] for ch in co["quantified_channels"]}
        fields[key] = dict(
            key=key,
            field=key,
            frames=n,
            observations=0,
            selected=0 if confirmed else None,
            diameter=None,
            diameterCount=0,
            unit=co["spatial_unit"],
            signalUnit=co.get("signal_unit"),
            locator=labels.get(co.get("locator_channel"), str(co.get("locator_channel", ""))),
            strategy=co.get("candidate_mode"),
            boundary=co.get("area_boundary_label"),
            tracking=(co.get("tracking_profile") or {}).get("selected"),
            format=co.get("format"),
        )
        channels[key] = labels
        circle[key] = co.get("circle_size")
    _require(fields, "未找到视野。")
    sums = Counter()

    def add_size(key, raw, area):
        if raw and area:
            d = float(raw)
            _require(
                math.isfinite(d) and d > 0 and math.isfinite(float(area)) and float(area) > 0,
                "实测尺寸无效。",
            )
            sums[key] += d
            fields[key]["diameterCount"] += 1

    # Keep only reported IDs, not image planes, tracks or object measurements.
    # One observation is one GUV in one source frame, independent of channel count.
    measured = set()
    observed_counts = Counter()
    rows = _rows(root, DETAIL, check)
    header = next(rows)
    _require(header[6] == "GUV 编号" and len(header) >= 41, "请使用新版完整的逐帧实测表。")
    for row in rows:
        key = row[6].rsplit("_G", 1)[0]
        field = fields[key]
        _require(
            len(row) == len(header) and field["unit"] == row[22] and 1 <= int(row[3]) <= field["frames"],
            "逐帧明细与视野不符。",
        )
        identity = row[6], row[4]
        _require(identity not in measured, "同一帧包含重复的 GUV 编号。")
        measured.add(identity)
        observed_counts[key, row[4]] += 1
        field["observations"] += 1
        field["field"] = row[2] or key
        if not confirmed:
            if circle[key]:
                add_size(key, row[11], row[12])
            else:
                add_size(key, row[40], row[39])
    total = sum(field["observations"] for field in fields.values())
    _require(total == info["observations"], "实测表与项目记录的观测数不一致。")
    formal = {}
    if confirmed:
        formal = _json(root, SETTINGS)
        _require(
            formal["study"] == info["study"] and formal["stage"] == "confirmed", "正式统计与所选项目不符。"
        )
        expected = {}
        for row in _dict_rows(root, COUNTS, check):
            pos = row["视野编号"], row["原始帧"]
            _require(pos not in expected and pos[0] in fields, "正式表中视野或帧重复。")
            expected[pos] = int(row["入选数"])
            _require(0 <= expected[pos] <= observed_counts[pos], "正式入选数超过原始观测数。")
            if "原始检出数" in row:
                _require(int(row["原始检出数"]) == observed_counts[pos], "正式检出数与实测明细不符。")
        counts = Counter()
        for row in _dict_rows(root, SELECTED, check):
            key, frame = row["视野编号"], row["原始帧"]
            _require(fields[key]["unit"] == row["尺寸单位"], "入选尺寸单位与原项目不符。")
            identity = row["GUV编号"], frame
            _require(
                identity in measured and identity[0].rsplit("_G", 1)[0] == key, "入选编号重复或不在实测表内。"
            )
            measured.remove(identity)
            add_size(key, row["实测等效直径"], row["实测截面积"])
            counts[key, frame] += 1
            fields[key]["selected"] += 1
        _require(expected and counts == Counter(expected), "入选观测数与逐帧计数不一致。")
        grouped = set()
        for row in _dict_rows(root, GROUP, check):
            key, frame, ch = row["视野编号"], row["原始帧"], int(row["通道编号"])
            pos = key, frame, ch
            _require(
                ch in channels[key] and pos not in grouped and expected[key, frame] == int(row["入选数"]),
                "入选组汇总与正式计数不一致。",
            )
            grouped.add(pos)
        _require(len(grouped) == sum(len(channels[key]) for key, _ in expected), "正式汇总缺少帧或通道。")
    for key, field in fields.items():
        if field["diameterCount"]:
            field["diameter"] = sums[key] / field["diameterCount"]
    acquisition = {}
    if (root / "results/成像参数.csv").is_file():
        for r in _dict_rows(root, "results/成像参数.csv", check):
            label = r["通道名"]
            values = acquisition.setdefault(label, {})
            for column in ("曝光时间(ms)", "增益", "增益单位", "物镜", "分析采用标定(µm/px)", "文件记录时间"):
                item = r.get(column)
                if item:
                    items = values.setdefault(column, [])
                    if len(items) < 6 and item not in items:
                        items.append(item)
    parameters = {
        k: cfg[k]
        for k in (
            "trackingFit",
            "shapeMode",
            "regionWidths",
            "regionPolicy",
            "regionCalibration",
            "cohort",
            "stability",
            "relink",
            "clearStrictness",
            "eventDetection",
            "quality",
            "topN",
            "strategy",
        )
        if k in cfg
    }
    smart = meta.get("smart_analysis") or {}
    parameters.update(
        clearOnly=smart.get("clearOnly"),
        ranges=smart.get("ranges"),
        trackingStrength=formal.get("trackingStrength"),
    )
    value = dict(
        study=info["study"],
        stage=stage,
        software=info["appVersion"],
        created=info.get("created"),
        fields=len(fields),
        frames=sum(info["frameCounts"]),
        observations=total,
        selected=sum(v["selected"] for v in fields.values()) if confirmed else None,
        sources=names,
        channels=list(dict.fromkeys(c for labels in channels.values() for c in labels.values())),
        summary=list(fields.values()),
        parameters=parameters,
        acquisition=acquisition,
        diameterBasis=("正式入选" if confirmed else "待复核，全部实测")
        + " · 各视野有效球帧的等效直径算术平均值",
        eventCounts=formal.get("eventCounts"),
    )
    _require(
        len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode()) < 1_900_000, "项目摘要过大。"
    )
    return value


def _dict_rows(root, file, check):
    rows = _rows(root, file, check)
    header = next(rows)
    for row in rows:
        yield dict(zip(header, row, strict=True))


def _inspect(root, check):
    try:
        return _summary(root, check)
    except (KeyError, TypeError, AttributeError, StopIteration, IndexError, csv.Error) as exc:
        raise ValueError("分析项目缺少必要参数、逐帧记录或统计列，请核对结果版本。") from exc


def inspect_result(source):
    """Read the metadata and CSV rows, never materialize the large study arrays."""
    return _inspect(_source(source), lambda: None)


def _files(root, confirmed, check):
    result = {}
    manifest = _json(root, MANIFEST)
    allowed_refs = {r["path"] for r in manifest.get("reference_csv", ())}
    field_frames = dict(
        zip((c["field"] for c in manifest["cohorts"]), manifest["project_info"]["frameCounts"], strict=True)
    )
    for file, name, size in project_files(root, check):
        if not _allowed(name) or (not confirmed and name.startswith(FORMAL)):
            continue
        if name.startswith("results/参考格式CSV/") and name not in allowed_refs:
            continue
        if name.startswith("frames/"):
            _, field, frame = name.split("/")
            if not 1 <= int(frame.split("_", 1)[0]) <= field_frames.get(field, 0):
                continue
        result[name] = (size, file.stat().st_mtime_ns)
    _require(allowed_refs <= result.keys(), "参考表缺失或路径有误。")
    return result


def _asset_dir(library, create=False):
    directory = _directory(library) / "assets"
    if create:
        directory.mkdir(exist_ok=True)
    return _directory(directory)


def _copy(infile, outfile, total, progress, check, message):
    copied = 0
    while block := infile.read(CHUNK):
        check()
        copied += len(block)
        outfile.write(block)
        progress(copied, total, message)
    _require(copied == total, "归档传输未完成。")


def _digest(file, check):
    h = hashlib.sha256()
    while block := file.read(CHUNK):
        check()
        h.update(block)
    return h.hexdigest()


def archive_result(source, library_path, *, progress=lambda *_: None, check=lambda: None):
    """Stage completely on the local disk, verify the shared copy, then commit."""
    check()
    root = _source(source)
    library = _directory(library_path)
    _require(
        not library.is_relative_to(root) and not root.is_relative_to(library),
        "请选择独立于项目库的分析结果。",
    )
    progress(0, 1, "正在核对分析参数与实测表")
    summary = _inspect(root, check)
    files = _files(root, summary["stage"] == "confirmed", check)
    total = sum(n for n, _ in files.values())
    copied = 0
    with TemporaryFile() as tmp:
        with ZipFile(tmp, "w") as archive:
            for name, (size, modified) in sorted(files.items()):
                check()
                path = _file(root, name)
                info = ZipInfo(name)
                info.compress_type = ZIP_STORED if name.endswith((".png", ".webp", ".gz")) else ZIP_DEFLATED
                info.compress_level = 1
                info.file_size = size
                with path.open("rb") as file, archive.open(info, "w", force_zip64=size >= 2**31) as output:
                    exported_data = name.endswith((".csv", ".json")) or name == STUDY
                    tail = b""
                    while block := file.read(CHUNK):
                        check()
                        if exported_data:
                            # Check across chunk boundaries without parsing full study.js.
                            window = tail + block
                            _require(
                                b":\\" not in window and b"/Users/" not in window and b"/home/" not in window,
                                "结果含本机来源路径，未上传。请先用新版导出。",
                            )
                            tail = block[-16:]
                        output.write(block)
                        copied += len(block)
                        progress(copied, total, "正在打包分析结果")
                _require(
                    path.stat().st_mtime_ns == modified and info.file_size == size,
                    "打包期间结果已变化，请重试。",
                )
        _require(files == _files(root, summary["stage"] == "confirmed", check), "打包期间结果目录发生变化。")
        size = tmp.tell()
        tmp.seek(0)
        digest = _digest(tmp, check)
        folder = _asset_dir(library, True) / digest

        def identical(path):
            f = _file(_directory(path), "project.zip")
            with f.open("rb") as stream:
                return f.stat().st_size == size and _digest(stream, check) == digest

        if folder.exists():
            _require(identical(folder), "库中同名快照校验失败，原记录保留。")
        else:
            with staged_directory(folder, check, accept_existing=identical) as stage:
                tmp.seek(0)
                with (stage / "project.zip").open("xb") as out:
                    _copy(tmp, out, size, progress, check, "正在传输分析快照")
                progress(size, size, "正在核验已写入的快照")
                _require(identical(stage), "写入后的快照不一致，请重试。")
    return dict(summary, archiveId=digest, bytes=size)


def restore_result(
    library_path,
    result,
    destination,
    *,
    progress=lambda *_: None,
    check=lambda: None,
    record=None,
    library_id=None,
):
    """Verify a library snapshot before safely unpacking it into a new local directory."""
    check()
    digest = result.get("archiveId")
    _require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "分析快照编号无效。")
    directory = _directory(destination)
    _require(not directory.is_relative_to(_directory(library_path)), "请将分析结果取回到项目库以外的目录。")
    archive = _file(_asset_dir(library_path), digest + "/project.zip")
    size = archive.stat().st_size
    _require(size == result.get("bytes"), "快照大小不符，请重新连接项目库。")
    final = directory / ("GUV取回_" + digest[:10] + "_" + uuid4().hex[:8])
    with staged_directory(final, check) as stage:
        with TemporaryFile() as tmp, archive.open("rb") as stream:
            _copy(stream, tmp, size, progress, check, "正在取回分析快照")
            tmp.seek(0)
            _require(_digest(tmp, check) == digest, "快照内容校验失败，未生成结果。")
            try:
                with ZipFile(tmp, "r") as z:
                    total = sum(i.file_size for i in z.infolist())
                    _require(total < shutil.disk_usage(directory).free, "空间不足，无法取回完整的分析快照。")
                    copied = 0
                    names = set()
                    for item in z.infolist():
                        check()
                        name = item.filename
                        _require(
                            _allowed(name)
                            and not stat.S_ISLNK(item.external_attr >> 16)
                            and name.casefold() not in names,
                            "快照包含不支持的文件名或链接。",
                        )
                        names.add(name.casefold())
                        path = stage.joinpath(*name.split("/"))
                        path.parent.mkdir(parents=True, exist_ok=True)
                        _require(path.resolve().is_relative_to(stage.resolve()), "快照包含无效路径。")
                        with z.open(item) as member, path.open("xb") as out:
                            while block := member.read(CHUNK):
                                check()
                                out.write(block)
                                copied += len(block)
                                progress(copied, total, "正在校验并还原结果")
            except BadZipFile as exc:
                raise ValueError("快照文件无效，未取回。") from exc
        restored = _inspect(stage, check)
        for key in (
            "study",
            "stage",
            "fields",
            "frames",
            "observations",
            "selected",
            "software",
            "sources",
            "channels",
            "summary",
        ):
            _require(restored[key] == result.get(key), "取回的结果与登记信息不一致。")
        if record is not None:
            from guvstudio.library import experiment

            _require(record["result"] == result, "实验版本与分析快照不符。")
            experiment.attach(stage, record, library_id)
            check()
    return final
