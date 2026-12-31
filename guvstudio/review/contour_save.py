"""Create an independent corrected review, keeping the automatic candidate set immutable."""

import csv
import hashlib
import json
import uuid
from copy import deepcopy
from datetime import datetime

import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.imaging.sources import source_data
from guvstudio.measurement import manual_measure as measure
from guvstudio.measurement import quantification as quant
from guvstudio.measurement import region_policy, region_signal
from guvstudio.measurement.manual_edges import validate_outline
from guvstudio.measurement.size import final_size
from guvstudio.pipeline.smart import write_landing
from guvstudio.project.files import copy_for_review
from guvstudio.project.manifest import read_manifest, write_manifest
from guvstudio.project.registry import remember_sources
from guvstudio.project.staging import staged_directory
from guvstudio.project.study import write_study
from guvstudio.reporting.shape_report import refresh_shapes
from guvstudio.reporting.smart_report import write_track_summary
from guvstudio.reporting.tables import write_open_tables
from guvstudio.review import manual_track
from guvstudio.review.confirmation import prepare_selection, write_official
from guvstudio.review.contour_preview import (
    METHODS,
    check_overlap,
    find_row,
    locate,
    raw_plane,
    verified_plan,
)
from guvstudio.review.variants import _prior_variants, save_manifest
from guvstudio.segmentation.refinement import core_limit
from guvstudio.selection import observation_filter
from guvstudio.selection.best_tracks import write_audit

LOG = "人工轮廓修正记录.csv"


def _reference(stage, project, field, plan, track, changed):
    """Update the fixed-area legacy signal columns without changing their eight-column schema."""
    if not field.get("referenceCsv"):
        return
    path = (stage / field["referenceCsv"]).resolve()
    if not path.is_relative_to((stage / "results/参考格式CSV").resolve()) or path.suffix.lower() != ".csv":
        raise ValueError("参考格式表路径无效。")
    source = plan["source"]
    data = source_data(source)
    channels = [
        quant.legacy_reference_channel(data.channel_names, plan["channels"], pattern, preferred)
        for pattern, preferred in ((quant.AT647_NAME, source.membrane), (quant.GFP_NAME, source.egfp))
    ]
    diameter = float(project.parameters["csv_diameter"])
    radius = diameter / (2 * field["pixelScale"])
    with path.open(encoding="utf-8-sig", newline="") as handle:
        header, *rows = csv.reader(handle)
    for i in changed:
        frame = field["frames"][i]
        number = frame["sourceFrame"]
        old = next((j for j, r in enumerate(rows) if r[0] == track and int(r[1]) == number), None)
        if old is None and not field.get("referenceAll"):
            continue
        row = find_row(frame, track)
        if row is None:
            if old is not None:
                rows.pop(old)
            continue
        ratio = SIDE / plan["size"]
        obj = dict(
            x=(row[1] + 0.5) * ratio - 0.5,
            y=(row[2] + 0.5) * ratio - 0.5,
            poly=np.asarray(row[10], np.float32).reshape(-1, 2) if row[10] else None,
            r=(row[23] or 0) * ratio / (2 * field["pixelScale"]),
        )
        values = [None, None]
        if core_limit(obj, plan) >= radius * ratio:
            for col, ch in enumerate(channels):
                if ch is not None and not plan["availability"][i][ch]:
                    slots = [(track, {i: (row[1], row[2])})]
                    values[col] = quant.fixed_circle_means(raw_plane(plan, i, ch), slots, i, radius).get(
                        track
                    )
        if old is None:
            where = next((j for j, r in enumerate(rows) if int(r[1]) > number), len(rows))
            rows.insert(
                where,
                [
                    track,
                    number,
                    plan["scene"] + 1,
                    f"{np.pi * (diameter / 2) ** 2:.10g}",
                    *values,
                    f"{diameter:.10g}",
                    project.parameters["csv_group"],
                ],
            )
        else:
            rows[old][4:6] = values
    with path.open("w", encoding="utf8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def _apply_frame(project, field, i, track, edit, plan, widths, anchor):
    frame = field["frames"][i]
    rows = frame["objects"]
    number, kind = frame["sourceFrame"], edit["method"]
    record = frame.setdefault("manualContours", {})
    prior = record.get(track)
    old = find_row(frame, track)
    slot = len(rows) if old is None else rows.index(old)
    if kind == "restore":
        if not prior or old is None:
            raise ValueError("本帧没有人工修正，无法恢复。")
        new = record.pop(track)["original"]
        if not record:
            del frame["manualContours"]
    else:
        if prior and kind == "propagate":
            raise ValueError("局部重追不能覆盖另一帧的手工修正。")
        points = validate_outline(edit["points"], (field["height"], field["width"])).tolist()
        check_overlap(field, i, track, points)
        new = measure.remeasure(
            plan,
            field,
            i,
            track,
            points,
            core=project.parameters.get("core", 0.53),
            widths=widths,
            circle=edit["circle"],
        )
        new[9] += " · " + METHODS[kind]
        record[track] = dict(
            method=kind,
            circle=edit["circle"],
            points=points,
            anchor=anchor,
            original=prior["original"] if prior else deepcopy(old),
        )
    keys = frame.get("candidateKeys")
    profiles = (field.get("simpleFits") or {}).get("profiles", {})
    if new is None:
        frame.get("regionGaps", {}).pop(track, None)
        rows.pop(slot)
        if keys is not None:
            keys.pop(slot)
        for mapping in profiles.values():
            mapping[i].pop(slot)
    elif old is None:
        rows.append(new)
        if keys is not None:
            key = hashlib.sha256(f"manual/{track}/{number}".encode()).hexdigest()[:32]
            keys.append(key)
        # A missing detection has no alternative automatic assignment. Keep it
        # unassigned in previews that change the tracking solution.
        for mapping in profiles.values():
            mapping[i].append(None)
    else:
        rows[slot] = new
    if kind == "restore" and new is not None:
        _refresh_restored(plan, field, i, new, widths)
    changed = measure.refresh_neighbours(plan, field, i, track, widths=widths, previous=old)
    return changed, [
        field["key"],
        track,
        number,
        anchor,
        "撤销补画" if new is None else METHODS[kind],
        *final_size(old, field.get("circleSize")),
        *final_size(new, field.get("circleSize")),
        field["spatialUnit"],
    ]


def _refresh_restored(plan, field, index, row, widths):
    """A restored automatic outline may have been measured with other region widths."""
    frame = field["frames"][index]
    regions = region_signal.PreviewContours(frame["objects"], frame.get("neighbourOutlines", ()), plan, SIDE)
    aperture = regions.aperture(row[0], widths, gaps=region_policy.gap_map(field, frame))
    for ch in plan["channels"]:
        status = plan["availability"][index][ch]
        plane = None if status else raw_plane(plan, index, ch)
        row[25][str(ch)] = region_signal.measure(plane, aperture, row[13][str(ch)][2], status)


def _refresh_identity(field, track):
    frames = field["frames"]
    hits = [(i, row) for i, fr in enumerate(frames) if (row := find_row(fr, track)) is not None]
    manual = track in field.get("manualTrackIds", ())
    if not hits and not manual:
        raise ValueError("不能删除此编号的所有观测。")
    number = int(track.rsplit("_G", 1)[1])
    identities = field.setdefault("openIdentity", [])
    record = next((r for r in identities if r["id"] == track), None)
    if manual and not record and hits:
        record = dict(id=track, number=number, provisional=False, possibleNumbers=[], manual=True)
        identities.append(record)
    if record and hits:
        record.update(first=hits[0][0], last=hits[-1][0], frames=len(hits))
    elif record:
        identities.remove(record)
    events = field.get("openEvents", [])
    events[:] = [e for e in events if not (e["number"] == number and e["event"] == "人工补画")]
    previous = -1
    for i, row in hits:
        frame = frames[i]
        edit = frame.get("manualContours", {}).get(track)
        if edit and edit["original"] is None:
            events.append(
                dict(
                    t=i,
                    sourceFrame=frame["sourceFrame"],
                    number=number,
                    event="人工补画",
                    candidate="",
                    x=row[1],
                    y=row[2],
                    diameter=row[20],
                    possibleNumbers=[],
                    gap=i - previous - 1 if previous >= 0 else 0,
                )
            )
        previous = i
    events.sort(key=lambda e: e["sourceFrame"])
    for counts, frame in zip(field.get("openFrameCounts", ()), frames):
        counts["observed"] = len(frame["objects"])
    field["manualGapCount"] = sum(
        entry["original"] is None for frame in frames for entry in frame.get("manualContours", {}).values()
    )
    # The original end check is only evidence about its own final outline.
    tails = (field.get("tailAudit") or {}).get("tracks", {})
    backup = field.setdefault("manualTailOriginals", {})
    if any(track in fr.get("manualContours", {}) for fr in frames):
        if track in tails:
            backup[track] = tails.pop(track)
    elif track in backup:
        tails[track] = backup.pop(track)
    return [i for i, _ in hits]


def _write_audit(stage, rows, parent, current):
    path = stage / "results" / LOG
    first = not path.exists()
    with path.open("a", encoding="utf-8-sig", newline="") as handle:
        out = csv.writer(handle)
        if first:
            out.writerow(
                [
                    "视野编号",
                    "GUV编号",
                    "原始帧",
                    "锚点帧",
                    "操作",
                    "原等效直径",
                    "原截面积",
                    "新等效直径",
                    "新截面积",
                    "长度单位",
                    "来源项目",
                    "修正项目",
                    "保存时间",
                ]
            )
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        for row in rows:
            out.writerow([*row, parent, current, now])


def save_contours(project, settings, progress, check, sources=None):
    from guvstudio.project.originals import _attach
    from guvstudio.review.reuse import update_links
    from guvstudio.selection.relink_settings import write_audit as link_audit

    batch = settings["contour"]
    study = project.study
    opts = study["simpleAnalysis"]
    confirmed = opts.get("stage") == "confirmed"
    field, anchor, track = locate(project, batch)
    if (field.get("regionFluorescence") or {}).get("version", 0) < 3:
        raise ValueError("该旧项目缺少全轮廓测量。请先在新版完成全段测量。")
    progress(0, 1, "核对原图与轮廓修正范围")
    frames = field["frames"]
    positions = {f["sourceFrame"]: i for i, f in enumerate(frames)}
    edits = {positions.get(e["frame"]): e for e in batch["edits"]}
    if any(i is None or abs(i - anchor) > 5 for i in edits):
        raise ValueError("局部追踪范围不能超过锚点前后各 5 帧。")
    if anchor not in edits and find_row(frames[anchor], track) is None:
        raise ValueError("缺测帧需要先补画锚点。")
    resolved = _attach(project, sources)
    plan = verified_plan(project, field, set(edits) | {anchor}, check, resolved)
    widths = region_policy.widths_for(field, opts.get("regionWidths"))
    selection, old_links, _, masks, _, removed, cohort, _, added = prepare_selection(
        study,
        settings.get("selection"),
        settings.get("excludedIds"),
        settings.get("includedIds"),
        settings.get("excludedObservations"),
        check,
    )
    smart = study["smartAnalysis"]
    field = next(f for f in study["fields"] if f["key"] == batch["field"])
    create = batch.get("create", False)
    before = []
    if track in field.get("manualTrackIds", ()):
        before = [i for i, fr in enumerate(frames) if find_row(fr, track) is not None]
    if create:
        manual_track.register(field, track, cohort, edits.values())
    changed_ids, history = {track}, []
    for step, i in enumerate(sorted(edits), 1):
        check()
        if plan["availability"][i][plan["locator"]]:
            raise ValueError("原始定位通道缺失，无法核实此帧。")
        progress(step, len(edits), f"原图重测 · {track} · 第 {frames[i]['sourceFrame']} 帧")
        neighbours, log = _apply_frame(project, field, i, track, edits[i], plan, widths, batch["frame"])
        history.append(log)
        changed_ids.update(neighbours)
    after = _refresh_identity(field, track)
    manual_track.sync(field, track, before, after, cohort, added, removed, create=create)
    measure.refresh_track(field, track)
    study.pop("confirmedRoster", None)
    masks = observation_filter.normalize(masks, study["fields"], retain_only=True)
    previous_id = study["study"]
    name = "GUV修正_" + datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:7]
    final = project.root.with_name(name + ("_已确认" if confirmed else ""))
    study["study"] = name
    opts.update(
        reusedFrom=previous_id,
        contourRevision=dict(
            field=field["key"], id=track, frame=batch["frame"], frames=[row[2] for row in history],
            created=create, deleted=not after,
        ),
        includedIds=added,
        excludedIds=removed,
        excludedObservations=masks,
        shapeMode=settings.get("shapeMode", opts.get("shapeMode", "basic")),
    )
    if "eventDetection" in settings:
        from guvstudio.reporting.size_events import settings as event_settings

        opts["eventDetection"] = event_settings(settings["eventDetection"])
    if not opts.get("eventDetection"):
        opts.pop("eventDetection", None)
    if selection:
        opts["reviewSelection"] = selection
    if confirmed:
        with (project.root / "data/study.js").open("rb") as handle:
            opts["confirmedFrom"] = dict(
                study=previous_id, sha256=hashlib.file_digest(handle, "sha256").hexdigest()
            )
    with staged_directory(final, check) as stage:
        progress(0, 1, "保存独立修正版，保留原始项目")
        copy_for_review(project, stage, check, study_id=name)
        (stage / "data" / region_signal.CACHE_FILE).unlink(missing_ok=True)
        _write_audit(stage, history, previous_id, name)
        progress(0, 1, "更新实测明细、固定区域参考表和邻球取样")
        measure.rewrite_tables(stage, field, changed_ids, check, fields=study["fields"])
        if opts.get("regionPolicy"):
            from guvstudio.reporting.region_audit import write as write_region_audit

            write_region_audit(stage, study, check)
        _reference(stage, project, field, plan, track, edits)
        if old_links != opts.get("relink"):
            for f in study["fields"]:
                update_links(f, opts["relink"])
            link_audit(stage, study["fields"], opts["relink"])
        progress(0, 1, "更新全段逐球统计、形状、排名和筛选")
        from guvstudio.reporting.motion_audit import write as write_motion

        if (opts.get("strategy") or {}).get("split_detection"):
            from guvstudio.tracking.split_candidates import with_plan

            with_plan(field, plan, check)
        write_motion(stage, study["fields"], check)
        refresh_shapes(stage, study["fields"], check)
        write_open_tables(stage, study["fields"])
        write_track_summary(stage, study, check)
        write_audit(stage, study, check)
        if confirmed:
            write_official(stage, study, progress, check, removed)
        check()
        progress(0, 1, "保存曲线与复核页面")
        write_study(stage / "data/study.js", study, check)
        save_manifest(stage, _prior_variants(project.root), project_id=name)
        config = read_manifest(stage)
        config["shape_mode"] = opts["shapeMode"]
        for item, f in zip(config.get("cohorts", ()), study["fields"]):
            item["requested_size_range"] = f["smartSizeRange"]
            if f["key"] == field["key"] and (create or not after):
                item["selected"] = f["cohort"]
        if "shape_quality" in config:
            config["shape_quality"].update(
                strict_initial_export=smart["clearOnly"], clearStrictness=opts["clearStrictness"]
            )
        write_manifest(stage, study, config)
        audit = stage / "智能分析记录.json"
        if audit.is_file():
            doc = json.loads(audit.read_text("utf-8-sig"))
            doc.update(opts, study=name, ranges=smart["ranges"], clearOnly=smart["clearOnly"])
            if not opts.get("eventDetection"):
                doc.pop("eventDetection", None)
            audit.write_text(json.dumps(doc, ensure_ascii=False, indent=2, allow_nan=False), "utf8")
        write_landing(stage, opts["stage"])
    remember_sources(name, resolved)
    return final
