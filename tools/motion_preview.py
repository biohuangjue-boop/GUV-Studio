"""Read-only, offline review of moving 1-to-2 candidates. Not part of the GUI.

Run from the source tree with python -m tools.motion_preview --help.
Image intensities are only evaluated on an explicitly mapped source TIFF.
"""

import argparse
import base64
import csv
import json
import math
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from pathlib import Path

import tifffile

from guvstudio.selection.postselection import load_project
from guvstudio.tracking.motion_review import (
    Parameters,
    associate,
    find_splits,
    fitted_center,
    membrane_strip,
    observations,
    reverse_disagreements,
)

PAGE = "分裂候选复核.html"
CANDIDATES = "疑似分裂.csv"
TRACKS = "逐帧漂移轨迹.csv"
COLUMNS = (
    "序列",
    "视野",
    "候选序号",
    "分裂前参考编号",
    "参考帧",
    "最后单体观测帧",
    "首次双轮廓帧",
    "持续双轮廓至",
    "分支A编号",
    "分支B编号",
    "首次持续双峰帧",
    "峰间距_px",
    "谷深占比",
    "双体面积和比单体面积",
    "质心误差_单体直径倍数",
    "分支对应有歧义",
    "原编号待核对",
    "证据",
    "图像通道",
    "膜信号原始来源",
)
LINKS = (
    "序列",
    "视野",
    "来源帧",
    "临时轨迹",
    "项目编号",
    "中心X_px",
    "中心Y_px",
    "等效直径_px",
    "投影面积_px2",
    "上次实测帧",
    "预测误差_px",
    "视野累计X_px",
    "视野累计Y_px",
    "估计共同位移的配对数",
    "近邻或竞争",
    "对应有歧义",
    "原编号待定",
    "几何连续段起点帧",
    "编号明确片段起点帧",
    "正反向追踪不一致",
)


def select_field(project, key):
    matches = [f for f in project.fields if key is None or f["key"] == key]
    if len(matches) != 1:
        raise ValueError("请选择一个视野 --field，当前可选 " + ", ".join(f["key"] for f in project.fields))
    return matches[0]


@contextmanager
def membrane_reader(path, field, channel):
    """Only accept an explicit full-resolution one-series stack with known axes."""
    if type(channel) is not int or channel < 1:
        raise ValueError("请用从 1 起算的 --channel 指定膜通道。")
    with tifffile.TiffFile(path) as tif:
        if len(tif.series) != 1 or tif.series[0].axes not in ("TCYX", "CTYX", "TYX"):
            raise ValueError("需要单视野 TCYX、CTYX 或 TYX 膜通道原始时序 TIFF。")
        series = tif.series[0]
        sizes = dict(zip(series.axes, series.shape, strict=True))
        src = [f["sourceFrame"] for f in field["frames"]]
        if (
            not src
            or min(src) < 1
            or max(src) > sizes["T"]
            or series.shape[-2:] != (field["height"], field["width"])
        ):
            raise ValueError("原始帧号或图像尺寸与项目不一致。")
        channels = sizes.get("C", 1)
        if channel > channels or len(series.pages) != sizes["T"] * channels:
            raise ValueError("无法按指定通道逐帧读取 TIFF。")
        if (
            channels > 1
            and field.get("hasMembrane")
            and field.get("membraneChannel") not in (None, channel - 1)
        ):
            raise ValueError("指定通道与项目的膜通道不符，请核对通道顺序。")

        @lru_cache(maxsize=3)
        def read(n):
            if not 1 <= n <= sizes["T"]:
                raise ValueError("时序图像超出范围。")
            i = (
                (channel - 1) * sizes["T"] + n - 1
                if series.axes == "CTYX"
                else (n - 1) * channels + channel - 1
            )
            frame = series.pages[i].asarray()
            if frame.shape != series.shape[-2:]:
                raise ValueError("TIFF 帧的实际尺寸不匹配。")
            return frame

        try:
            yield read
        finally:
            read.cache_clear()


def _asset(root, field, i, channel):
    if type(channel) is not int:
        return None
    path = (root / "frames" / field["key"] / f"{i:02d}_c{channel}.webp").resolve()
    if not path.is_relative_to(root / "frames") or not path.is_file():
        return None
    raw = path.read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
        return None
    return "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")


def _gallery(project, field, motion, candidates, channel, include_tracks, disputed):
    # By default only embed candidate windows. No network or source-file access
    # is needed to read a report. An absent overlay remains explicitly absent.
    frames = {}
    native = field["native"]
    zoom = native / project.study["preview"]
    wanted = {n: {k for k, _ in motion.by_frame.get(n, ())} for n in motion.drift} if include_tracks else {}
    for c in candidates:
        for n in range(min(c.reference, c.first_pair - 8), c.first_pair + 11):
            wanted.setdefault(n, set()).update([c.parent] if n < c.first_pair else [c.first, c.second])
    for i, frame in enumerate(field["frames"], 1):
        n = frame["sourceFrame"]
        if n not in wanted:
            continue
        source = {obj[0]: obj for obj in frame["objects"]}
        measured = {}
        for k, o in motion.by_frame.get(n, ()):
            if k not in wanted[n]:
                continue
            obj = source[o.label]
            polygon = obj[21] if len(obj) > 21 and obj[21] else obj[10]
            if fitted_center(obj, field.get("circleSize")):
                polygon = None
            edge = (
                [round((v + 0.5) * zoom - 0.5, 2) for v in polygon]
                if isinstance(polygon, list) and len(polygon) >= 6
                else []
            )
            measured[k] = dict(
                x=o.x,
                y=o.y,
                d=o.diameter,
                area=o.area,
                id=o.label.rsplit("_", 1)[-1],
                edge=edge,
                near=(k, n) in motion.contacts,
                dispute=(k, n) in disputed,
                unsure=(k, n) in motion.ambiguous,
                pending=o.uncertain,
            )
        frames[n] = dict(
            src=_asset(project.root, field, i, channel) if channel in frame.get("images", []) else None,
            rows=measured,
            shift=motion.drift[n],
            support=motion.support[n],
        )
    return frames


def _event(m, c, read):
    pair = c.first_pair
    parent = m.tracks[c.parent][c.reference]
    children = [m.tracks[k][pair] for k in (c.first, c.second)]
    profiles = {}
    if read:
        for t in range(pair, min(c.last_pair + 1, pair + 6)):
            strip = membrane_strip(read(t), m.tracks[c.first][t], m.tracks[c.second][t])
            if strip is not None:
                u, _, line = strip
                profiles[t] = [round(float(u[-1]), 3), [round(float(v), 2) for v in line]]
    return dict(
        parent=c.parent,
        a=c.first,
        b=c.second,
        ref=c.reference,
        last=c.last_single,
        pair=pair,
        end=c.last_pair,
        gap=c.gap_frame,
        ratio=round(c.area_ratio, 4),
        error=round(c.centroid_error, 4),
        ambiguous=c.ambiguous_link,
        status=c.status,
        pending=c.provisional,
        id=parent.label,
        ids=[x.label for x in children],
        peaks={n: (d, v) for n, d, v in c.profiles},
        profiles=profiles,
        d=round(math.sqrt(4 * c.parent_area / math.pi), 3),
    )


def _tabulate(m, label, key, disputed, candidates):
    # Keep provisional one-to-one paths for diagnosis, but never summarize
    # a segment across a disputed link, a missing image or a new branch.
    segments = {}
    geometric = {}
    cuts = {(key, c.first_pair) for c in candidates for key in (c.first, c.second)}
    for n in m.drift:
        for k, o in m.by_frame.get(n, ()):
            last, residual = m.edges.get((k, n), (None, None))
            idx = (k, n)
            conflict = idx in disputed or idx in m.ambiguous or idx in m.contacts
            for group, skip in ((geometric, conflict), (segments, conflict or o.uncertain)):
                if skip:
                    group.pop(k, None)
                elif k not in group or idx in cuts or last != n - 1:
                    group[k] = n
            yield [
                label,
                key,
                n,
                k,
                o.label,
                round(o.x, 4),
                round(o.y, 4),
                round(o.diameter, 4),
                round(o.area, 4),
                last,
                round(residual, 4) if residual is not None else None,
                *(round(z, 4) for z in m.drift[n]),
                m.support[n],
                int((k, n) in m.contacts),
                int((k, n) in m.ambiguous),
                int(o.uncertain),
                geometric.get(k),
                segments.get(k),
                int((k, n) in disputed),
            ]


def build_case(project, field, *, label, read=None, raw_name="", options=Parameters(), include_tracks=False):
    """Score every available measured observation before current review filters."""
    frames = observations(field)
    m = associate(frames, options)
    disputed = reverse_disagreements(frames, m, options)
    candidates = find_splits(m, options, read_membrane=read)
    channel = field.get("membraneChannel") if field.get("hasMembrane") else field.get("locator")
    name = next((c["name"] for c in field.get("channels", []) if c["id"] == channel), "未标记")
    events = [_event(m, c, read) for c in candidates]
    rows = []
    for i, e in enumerate(events, 1):
        e["ambiguous"] |= any((e[k], e["pair"]) in disputed for k in ("a", "b"))
        distance, drop = e["peaks"].get(e["gap"], (None, None))
        rows.append(
            [
                label,
                field["key"],
                i,
                e["id"],
                e["ref"],
                e["last"],
                e["pair"],
                e["end"],
                *e["ids"],
                e["gap"],
                distance,
                drop,
                e["ratio"],
                e["error"],
                int(e["ambiguous"]),
                int(e["pending"]),
                e["status"],
                name,
                raw_name,
            ]
        )
    data = dict(
        label=label,
        key=field["key"],
        channel=name,
        raw=raw_name,
        events=events,
        native=field["native"],
        width=field["width"],
        height=field["height"],
        count=len(frames),
        objects=sum(map(len, frames.values())),
        tracks=len(m.tracks),
        support=sum(bool(s) for s in m.support.values()),
        warnings=project.warnings,
        paths=[
            dict(k=k, first=min(tr), last=max(tr), label=next(iter(tr.values())).label, count=len(tr))
            for k, tr in m.tracks.items()
        ]
        if include_tracks
        else [],
        um=field.get("pixelScale") if field.get("spatialUnit") in ("µm", "μm", "um") else None,
        frames=_gallery(project, field, m, candidates, channel, include_tracks, disputed),
    )
    return data, rows, _tabulate(m, label, field["key"], disputed, candidates)


def _csv(path, columns, rows):
    def cell(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        for row in rows:
            if len(row) != len(columns):
                raise ValueError("CSV 列不匹配。")
            writer.writerow([cell(v) for v in row])


def write_preview(output, cases, *, demo=None):
    """Write a new independent report, leaving an existing result untouched."""
    output = Path(output)
    cases = list(cases)
    if not cases:
        raise ValueError("需要至少一个视野。")
    output.mkdir(parents=True, exist_ok=False)
    payload = json.dumps(
        dict(cases=[c[0] for c in cases], demo=demo),
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    template = Path(__file__).with_suffix(".html").read_text("utf-8")
    _csv(output / CANDIDATES, COLUMNS, (row for _, rows, _ in cases for row in rows))
    _csv(output / TRACKS, LINKS, (row for _, _, links in cases for row in links))
    (output / PAGE).write_text(template.replace("$$MOTION_DATA$$", payload), "utf-8")
    return output / PAGE


def main(argv=None):
    p = argparse.ArgumentParser(description="按视野独立检查移动目标的一变二候选，不更改已有项目。")
    p.add_argument("project", type=Path, help="逐帧全场项目目录或其中的 data/study.js")
    p.add_argument("--output", type=Path, required=True, help="新的独立报告目录，不能已存在")
    p.add_argument("--field", help="视野编号，如 01_00。多视野时必填")
    p.add_argument("--membrane-tiff", type=Path, help="与项目逐帧对齐的原分辨率膜通道 TIFF，可选")
    p.add_argument("--channel", type=int, help="TIFF 的膜通道序号，从 1 开始")
    p.add_argument(
        "--all-tracks", action="store_true", help="额外嵌入全部缩略帧和临时轨迹以供单球复核。适用于短序列。"
    )
    args = p.parse_args(argv)
    if (args.membrane_tiff is None) != (args.channel is None):
        p.error("--membrane-tiff 和 --channel 应同时指定。")
    try:
        project = load_project(args.project)
        out = args.output.resolve()
        if out.is_relative_to(project.root):
            raise ValueError("请把报告保存在原有项目目录之外。")
        field = select_field(project, args.field)
        source = args.membrane_tiff
        with membrane_reader(source, field, args.channel) if source else nullcontext() as read:
            case = build_case(
                project,
                field,
                label=field.get("label") or field["key"],
                read=read,
                include_tracks=args.all_tracks,
                raw_name=f"{source.name} · C{args.channel}" if source else "",
            )
        page = write_preview(out, [case])
    except (OSError, ValueError, KeyError) as exc:
        p.error(str(exc))
    print(page)


if __name__ == "__main__":
    main()
