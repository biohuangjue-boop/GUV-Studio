"""Read-only acquisition lookup and evidence-based explanations for saved measurements."""

from guvstudio.agent.access import checked, project_file, require
from guvstudio.agent.index import indexed_study
from guvstudio.agent.results import _fields, _record, _selection, page
from guvstudio.measurement.size import SIZE_SELECTION
from guvstudio.project.manifest import read_manifest
from guvstudio.selection.clear_rules import LABELS, evaluate

TIMING = (
    "exposure_ms 是曝光毫秒数。缺失时保留空值。dwell_us 是像素驻留微秒数，"
    "scan_frame_s 是扫描一帧的秒数，均不能代替曝光。RGB 分量可能共享一次采集。"
    "delta_s 的来源见 delta_source。CZI 按轮次记录，单通道时刻请核对当前平面的 acquired_at。"
)


def inspect_plane(data, scene, z_plane, frame, channel):
    """Use the same plane reader as the exporter. Never return the reader's raw XML or paths."""
    from guvstudio.imaging.acquisition import COLUMNS, read

    s = data.scenes[0] if scene is None else scene - 1
    z = data.z[0] if z_plane is None else z_plane - 1
    require(s in data.scenes and z in data.z, "视野或 Z 层不存在，请核对 scenes 和 z_planes。")
    channels = list(data.channels) if channel is None else [channel - 1]
    require(all(c in data.channels for c in channels), "原图中没有指定通道。")
    times = {c: data.times(s, z, c) for c in channels}
    first = [ts[0] for ts in times.values() if len(ts)]
    require(first, "该视野、Z 层与通道组合没有图像。")
    t = min(first) if frame is None else frame - 1
    present = [c for c in channels if t in times[c]]
    require(present, "所选视野、Z 层与通道没有该原始帧。")
    records = read(data, s, z, [t], present)
    rows = [
        dict(
            {key: records.get((t, c), {}).get(key) for key in COLUMNS},
            scene=s + 1,
            z=z + 1,
            frame=t + 1,
            channel=c + 1,
            channel_name=data.channel_names[c],
        )
        for c in present
    ]
    return dict(items=rows, missing_channels=[c + 1 for c in channels if c not in present], timing=TIMING)


def acquisition(scope, project, field=None, frame=None, channel=None, offset=0, limit=50):
    """Page a saved CSV while retaining only matches on this page. No input root is needed."""
    from guvstudio.imaging.acquisition import CSV_FILE, iter_csv

    entry = scope.project(project)
    if field is not None:
        require(field in {f["field"] for f in _fields(read_manifest(entry.root))}, "视野不存在。")
    path = checked(entry.root, f"results/{CSV_FILE}", optional=True)
    if not path.exists():
        return dict(
            project=project,
            available=False,
            message="项目未保存成像参数表。可由用户授权后单独检查原图，旧项目无需修改。",
            **page([], offset, limit),
        )
    require(path.is_file(), "成像参数表无法读取。")
    where = {k: v for k, v in dict(field=field, frame=frame, channel=channel).items() if v is not None}
    items, total = [], 0
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in iter_csv(stream):
            if any(row[k] != v for k, v in where.items()):
                continue
            if offset <= total < offset + limit:
                items.append(row)
            total += 1
    return dict(
        project=project,
        available=True,
        items=items,
        timing=TIMING,
        total=total,
        offset=offset,
        next_offset=offset + limit if offset + limit < total else None,
    )


def _shape_diagnostics(o):
    from guvstudio.selection.shape_quality import REASONS

    evidence = o[24] if len(o) > 24 else None
    levels = {key: evaluate(evidence, key) for key in LABELS}
    reasons = dict(REASONS, missing_evidence="未保存形态证据", shape_rejected="未通过原形态判定")
    codes = {code for level in levels.values() for code in level["reasons"]}
    return dict(
        by_clarity=levels,
        reason_labels={key: reasons.get(key, "请核对原图") for key in sorted(codes)},
        note="仅按已保存的边缘证据比较单帧形态。不会改写参数、重做追踪或改变入选名单。",
    )


def diagnose(scope, project, field, frame, track=None, channel=None):
    """Describe one frame. For a gap, confirm the ID exists elsewhere before reporting it missing."""
    entry = scope.project(project)
    metadata = read_manifest(entry.root)
    fields = _fields(metadata)
    info = next((f for f in fields if f["field"] == field), None)
    require(info, "视野不存在。")
    if channel is not None:
        require(any(c["id"] == channel for c in info["channels"]), "此视野未定量该通道。")
    settings = metadata.get("smart_analysis", {})
    level = settings.get("clearStrictness", "standard")
    with indexed_study(project_file(entry.root, "data/study.js"), fields, level) as (index, observation):
        rows = [row for row in index if fields[row["i"]]["field"] == field]
        fr = next((r for r in rows if r["t"] == frame), None)
        require(fr, "项目没有该原始帧。请从 guv_frames 返回的 frame 选取。")
        if track:
            hits = [r["t"] for r in rows if track in r["spans"]]
            require(hits, "此视野中没有该 GUV 编号。请从 guv_tracks 选取。")
            o = observation(fr["spans"], track)
    selected = _selection(entry, field)
    kept = selected.get((field, frame)) if selected is not None else None
    notes = []
    report = dict(
        project=project,
        stage=entry.stage,
        field=field,
        frame=frame,
        minute=fr["minute"],
        size_unit=info["size_unit"],
        intensity_unit=info["intensity_unit"],
        size_range=info["size_range"],
        clear_only=settings.get("clearOnly"),
        clarity=level,
        counts=fr["summary"],
        in_formal_window=None if selected is None else kept is not None,
        selected_count=None if kept is None else len(kept),
        notes=notes,
    )
    if selected is None:
        notes.append("尚无确认后的正式名单。入选为空不代表淘汰。")
    elif kept is None:
        notes.append("此帧不在正式统计时间窗内。")
    if (
        selected is not None
        and settings.get("selection") != SIZE_SELECTION
        and any(info.get("size_range") or ())
    ):
        notes.append("保留了历史正式名单。当前大小筛选按实测等效直径计算，与旧版名单可能不同。")
    if info["size_unit"] == "px":
        notes.append("本视野以像素计。换算实际尺寸需要核对采集标定或手动提供 µm/px。")
    if fr["summary"]["suspected_contact_regions"]:
        notes.append("紫框提示区域未能可靠分开。框本身不计球数，也不能据此认定某颗球黏连。")
    if not track:
        return report
    report.update(
        track=track,
        observed=o is not None,
        measurement=None,
        previous_observation=max((t for t in hits if t < frame), default=None),
        next_observation=min((t for t in hits if t > frame), default=None),
    )
    if o is None:
        notes.append("此帧没有该编号的观测。请对照前后原图和附近编号，不能据此判断漏检、改号或消失。")
        return report
    record = _record(o, info, level, kept)
    if channel is not None:
        record["signals"] = [s for s in record["signals"] if s["channel"] == channel]
    report.update(measurement=record, shape=_shape_diagnostics(o))
    if record["identity"] == "身份待定":
        notes.append("身份待定。请对照前后位置和轮廓，再决定是否保留该段。")
    if not record["clear_in_range"] and report["shape"]["by_clarity"][level]["keep"]:
        notes.append("形态通过，但当前筛选直径缺失或超出范围。请核对 screening_diameter 和 size_range。")
    if record["selected"] is False:
        notes.append("本帧有观测但未正式入选。需核对入组帧、稳定性、优选排名和手动修改。")
    for signal in record["signals"]:
        if signal["raw"] is None:
            notes.append(f"通道 {signal['channel']} 固定核心缺测。不要补零，请核对 status 和取样像素数。")
        if (signal["saturation_percent"] or 0) > 0:
            notes.append(f"通道 {signal['channel']} 固定核心存在饱和像素。请检查曝光和增益，定量可能偏低。")
    return report


def motion(scope, project, kind, field=None, offset=0, limit=50):
    """Read only the requested page of a saved audit, without parsing images or rerunning."""
    import csv

    from guvstudio.reporting.motion_audit import LINKS, SPLITS

    entry = scope.project(project)
    meta = read_manifest(entry.root)
    fields = {row["field"]: row.get("frames") for row in _fields(meta)}
    if field is not None:
        require(field in fields, "视野不存在。")
    split = kind == "splits"
    option = "split_detection" if split else "drift_tracking"
    strategy = meta.get("simple_analysis", {}).get("strategy") or {}
    path = checked(entry.root, "results/" + (SPLITS if split else LINKS), optional=True)
    needed = 6 if split else 4
    result = dict(
        project=project,
        kind=kind,
        enabled=bool(strategy.get(option)),
        available=path.is_file(),
        scope="all_measured_observations",
        minimum_frames=needed,
        fields_too_short=[
            k for k, n in fields.items() if (not field or k == field) and n is not None and n < needed
        ],
        interpretation=(
            "仅供复核的一变二候选，不能确认断膜。空的 gap_frame 表示未取得持续膜双峰证据。"
            if split
            else "每行是接回的一个已测片段。中间的缺测帧不增加测量。"
        ),
    )
    if not result["available"]:
        return dict(**result, **page([], offset, limit))
    items, total = [], 0
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream)
        header = next(rows, [])
        require(
            header[:2] == ["视野编号", "单轮廓参考编号" if split else "前段编号"], "运动复核表的列不匹配。"
        )
        for row in rows:
            require(len(row) == len(header) and row[0] in fields, "运动复核表与项目不匹配。")
            if field and row[0] != field:
                continue
            total += 1
            if not offset < total <= offset + limit:
                continue
            if split:
                items.append(
                    dict(
                        field=row[0],
                        parent_reference_id=row[1],
                        first_id=row[2],
                        second_id=row[3],
                        reference=int(row[4]),
                        last_single=int(row[5]),
                        first_pair=int(row[6]),
                        last_pair=int(row[7]),
                        gap_frame=int(row[8]) if row[8] else None,
                        area_ratio=float(row[9]),
                        centroid_error_diameters=float(row[10]),
                        ambiguous=row[11] == "是",
                        note=row[13],
                        status="candidate",
                    )
                )
            else:
                items.append(
                    dict(
                        field=row[0],
                        before=row[1],
                        fragment=row[2],
                        target=row[3],
                        from_frame=int(row[4]),
                        to_frame=int(row[5]),
                        missing_frames=int(row[6]),
                        fragment_measurements=int(row[7]),
                        distance_px=float(row[8]),
                        prediction_error_diameters=float(row[9]),
                        size_change=float(row[10]),
                        similarity=float(row[11]),
                        method=row[14],
                        verified_frames=[int(t) for t in row[15].split(",")],
                    )
                )
    return dict(
        **result,
        items=items,
        total=total,
        offset=offset,
        next_offset=offset + limit if offset + limit < total else None,
    )
