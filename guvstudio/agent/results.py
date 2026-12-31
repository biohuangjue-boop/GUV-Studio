"""Read bounded pages of measurements. Do not execute JavaScript or modify a project."""

from __future__ import annotations

import csv

from guvstudio.agent.access import checked, project_file, require
from guvstudio.agent.index import clear_in_range, indexed_study
from guvstudio.measurement.size import SIZE_SELECTION, final_size
from guvstudio.measurement.validity import core_valid, region_valid
from guvstudio.project.manifest import REPORT, REVIEW, TRIAL, read_manifest
from guvstudio.selection.clear_rules import evaluate


def page(rows, offset=0, limit=50):
    end = offset + limit
    return dict(
        items=rows[offset:end], total=len(rows), offset=offset, next_offset=end if end < len(rows) else None
    )


def describe_entry(entry):
    return dict(
        project=entry.root.name,
        stage=entry.stage,
        sources=list(entry.sources),
        fields=entry.fields,
        frames=entry.frames,
        observations=entry.observations,
        has_report=entry.has_report,
        issue=entry.issue or None,
    )


def projects(scope, query="", stage="", offset=0, limit=50):
    entries = []
    if scope.projects.is_dir():
        paths = (
            (scope.projects / name for name in scope.only_projects)
            if scope.only_projects
            else scope.projects.iterdir()
        )
        for item in paths:
            try:
                if item.name.startswith(".") or item.is_symlink() or item.is_junction() or not item.is_dir():
                    continue
                row = scope.project(item.name, require_data=False)
                if row.matches(query, stage):
                    entries.append(row)
            except (OSError, ValueError):
                continue
    entries.sort(key=lambda r: (r.modified, r.root.name), reverse=True)
    return page([describe_entry(r) for r in entries], offset, limit)


def _fields(meta):
    fields = meta.get("cohorts", [])
    counts = meta.get("project_info", {}).get("frameCounts", [])
    return [
        dict(
            field=f["field"],
            frames=counts[i] if i < len(counts) else len(f.get("frame_methods", [])) or None,
            locator=f.get("locator_channel"),
            channels=f.get("quantified_channels", []),
            size_unit=f.get("spatial_unit"),
            intensity_unit=f.get("signal_unit"),
            boundary=f.get("area_boundary"),
            circle_size=f.get(
                "circle_size",
                f.get("area_boundary") == "follow" and f.get("segmentation_strategy") == "best_circle",
            ),
            size_range=f.get("requested_size_range"),
            **(
                {"gap_recovery": meta["gap_recovery_fields"][f["field"]]}
                if f["field"] in meta.get("gap_recovery_fields", {})
                else {}
            ),
            **(
                {"region_sampling": _agent_region(meta["region_fields"][f["field"]])}
                if f["field"] in meta.get("region_fields", {})
                else {}
            ),
        )
        for i, f in enumerate(fields)
    ]


def _agent_region(saved):
    # Agent channels are one-based. Keep project listings lightweight; the
    # per-field display profile remains in the study and its evidence export.
    ref = saved.get("calibration")
    if not ref:
        return saved
    compact = {k: v for k, v in ref.items() if k != "profile"}
    if isinstance(ref.get("channel"), int):
        compact["channel"] = ref["channel"] + 1
    return dict(saved, calibration=compact)


def project(scope, project, offset=0, limit=50):
    entry = scope.project(project)
    meta = read_manifest(entry.root)
    simple = meta.get("simple_analysis", {})
    smart = meta.get("smart_analysis", {})
    selection = {
        key: simple.get(key)
        for key in (
            "strategy",
            "trackingFit",
            "relink",
            "cohort",
            "topN",
            "quality",
            "stability",
            "regionWidths",
            "regionPolicy",
        )
    }
    selection.update({key: smart.get(key) for key in ("clearOnly", "clearStrictness", "ranges")})
    return dict(
        **describe_entry(entry),
        version=meta.get("project_info", {}).get("appVersion"),
        parameters=selection,
        channel_numbering="one-based",
        field_page=page(_fields(meta), offset, limit),
        entry=TRIAL if entry.stage == "trial" else REVIEW,
        review=REVIEW,
        formal=REPORT if entry.has_report else None,
    )


def experiment(scope, project, view="full"):
    """Read the same saved snapshot as review, without following its library origin."""
    from guvstudio.library.experiment import FILENAME, load

    entry = scope.project(project)
    checked(entry.root, FILENAME, optional=True)
    record = load(entry.root)
    data = record["data"] if record else {}
    extra = {}
    if record and view == "template":
        # Provide a small projection for agents that only need structured conditions.
        record = {**record, "data": {k: data[k] for k in ("date", "template") if k in data}}
    elif view == "notebook":
        from guvstudio.agent.notebook import field_links

        if record:
            keys = (
                "project", "experiment", "date", "purpose", "sample", "batch", "replicate",
                "condition", "conditions", "instrument", "template", "groups", "findings",
                "outcomes", "conclusion", "pending", "sources",
            )
            record = {**record, "data": {k: data[k] for k in keys if k in data}}
        extra["field_links"] = field_links(entry.root, data)
    return dict(
        project=entry.root.name,
        stage=entry.stage,
        source="saved_experiment_record",
        view=view,
        available=record is not None,
        template_available=data.get("template") is not None,
        record=record,
        **extra,
    )


def tracks(scope, project, field=None, min_frames=1, offset=0, limit=50):
    entry = scope.project(project)
    rows = []
    if field:
        require(field in {f["field"] for f in _fields(read_manifest(entry.root))}, "视野不存在。")
    with project_file(entry.root, "results/逐球初步统计.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if field and row["视野编号"] != field:
                continue
            hits = int(row["观测帧数"])
            if hits < min_frames:
                continue
            rows.append(
                dict(
                    field=row["视野编号"],
                    track=row["GUV编号"],
                    first=int(row["首次原始帧"]),
                    last=int(row["末次原始帧"]),
                    observed=hits,
                    clear=int(row["形态清晰帧数"]),
                    uncertain=int(row["身份待定帧数"]),
                )
            )
    rows.sort(key=lambda r: (-r["observed"], r["uncertain"], -r["clear"], r["field"], r["track"]))
    return dict(scope="all_detected", **page(rows, offset, limit))


def _selection(entry, field):
    if entry.stage != "confirmed":
        return None
    selected = {}
    with project_file(entry.root, "正式统计/当帧清晰与轨迹入选.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        for r in csv.DictReader(stream):
            if (not field or field == r["视野编号"]) and r["在统计时间窗内"] == "是":
                selected[r["视野编号"], int(r["原始帧"])] = set()
    with project_file(entry.root, "正式统计/入选逐球观测.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        for row in csv.DictReader(stream):
            if field and row["视野编号"] != field:
                continue
            selected[row["视野编号"], int(row["原始帧"])].add(row["GUV编号"])
    return selected


def _signal(observation, channel):
    key = str(channel["id"] - 1)
    readings = (observation[13] or {}).get(key) if len(observation) > 13 else None
    regions = (observation[25] or {}).get(key) if len(observation) > 25 else None
    raw, _, background, net, _, saturation, n, status = readings or [None] * 8

    def region(first):
        if not regions or len(regions) < first + 5:
            return dict(
                raw=None,
                net=None,
                pixels=None,
                status=None,
                saturation_percent=None,
                quantitative_valid=False,
            )
        value, corrected, count, clipped, state = regions[first : first + 5]
        return dict(
            raw=value,
            net=corrected,
            pixels=count,
            status=state,
            saturation_percent=clipped,
            quantitative_valid=region_valid(regions, first),
        )

    return dict(
        channel=channel["id"],
        name=channel["name"],
        raw=raw,
        net=net,
        background=background,
        saturation_percent=saturation,
        quantitative_valid=core_valid(readings, observation[3]),
        pixels=n,
        status=status,
        membrane=region(0),
        interior=region(5),
        whole=region(10),
    )


def _record(o, info, level, kept, gaps=None):
    # Keep project listings and metadata-only agent calls free of image-processing imports.
    from guvstudio.measurement.morphology import KEYS, values

    if o is None:
        return None
    shape = values(o)
    circle = info.get("circle_size") is True
    diameter, area = final_size(o, circle)
    region = info.get("region_sampling")
    sampling = {}
    if region:
        gap = (gaps or {}).get(o[0], region["gapPx"])
        sampling["sampling_px"] = dict(
            inward=region["inwardPx"],
            outward=region["outwardPx"],
            gap=gap,
            base_gap=region["gapPx"],
            adjusted=gap < region["gapPx"],
            interior_beyond=region["inwardPx"] + gap,
        )
    return dict(
        **sampling,
        track=o[0],
        x_px=o[1],
        y_px=o[2],
        diameter=diameter,
        area=area,
        morphology=dict(zip(KEYS, shape, strict=True)) if shape else None,
        identity=o[8],
        method=o[9],
        clear_in_range=clear_in_range(o, info["size_range"], level, circle),
        screening_diameter=diameter,
        detection_diameter=o[23] if len(o) > 23 else None,
        shape_reasons=evaluate(o[24] if len(o) > 24 else None, level)["reasons"],
        selected=None if kept is None else o[0] in kept,
        signals=[_signal(o, ch) for ch in info["channels"]],
    )


def observations(scope, project, field=None, frame=None, track=None, offset=0, limit=50):
    """With no target summarize all frames; otherwise inspect a frame or time series."""
    entry = scope.project(project)
    metadata = read_manifest(entry.root)
    fields = _fields(metadata)
    require(not (frame and track), "请选择单帧或单球。")
    if track or frame:
        require(field, "请指定视野编号。")
    require(not field or any(f["field"] == field for f in fields), "视野不存在。")
    selected = _selection(entry, field)
    level = metadata.get("smart_analysis", {}).get("clearStrictness", "standard")
    rows = []
    observed, matched = False, False
    with indexed_study(project_file(entry.root, "data/study.js"), fields, level) as (index, observation):
        for fr in index:
            info = fields[fr["i"]]
            key, t = info["field"], fr["t"]
            if (field and key != field) or (frame is not None and t != frame):
                continue
            matched = True
            kept = selected.get((key, t)) if selected is not None else None
            common = dict(
                field=key,
                frame=t,
                minute=fr["minute"],
                size_unit=info["size_unit"],
                intensity_unit=info["intensity_unit"],
                in_formal_window=None if selected is None else kept is not None,
            )
            spans = fr["spans"]
            if frame is not None:
                for tid in spans:
                    if offset <= len(rows) < offset + limit:
                        r = _record(observation(spans, tid), info, level, kept, fr.get("region_gaps"))
                        rows.append(dict(common, **r))
                    else:
                        rows.append(None)
            elif track:
                observed |= track in spans
                if offset <= len(rows) < offset + limit:
                    o = observation(spans, track)
                    rows.append(
                        dict(
                            common,
                            observed=o is not None,
                            measurement=_record(o, info, level, kept, fr.get("region_gaps")),
                        )
                    )
                else:
                    rows.append(None)
            else:
                rows.append(dict(common, **fr["summary"], selected_count=None if kept is None else len(kept)))
    require(matched, "找不到原始帧。")
    extra = {}
    if track:
        require(observed > 0, "此视野中没有该 GUV 编号。")
        if not offset:
            from guvstudio.agent.track_stats import read

            extra["formal_summary"] = read(entry.root, field, track) if selected is not None else None
    return dict(
        project=entry.root.name,
        stage=entry.stage,
        confirmed=selected is not None,
        screening_rule=SIZE_SELECTION,
        saved_rule=(metadata.get("smart_analysis") or {}).get("selection"),
        clarity=level,
        track=track,
        **extra,
        **page(rows, offset, limit),
    )
