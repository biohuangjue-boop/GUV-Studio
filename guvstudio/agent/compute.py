"""The agent uses the desktop's inspection, analysis and review operations."""

import json
from dataclasses import replace

from guvstudio.agent.access import plain_tree, project_file, require


def _inspect(scope, source):
    from guvstudio.imaging.intake import inspect_inputs
    from guvstudio.imaging.media import IMAGE_EXTENSIONS

    path = scope.source(source)
    if path.is_dir():
        # Use a fixed list rather than silently grouping a different series if files appear.
        files = [p for p in path.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS]
        require(files, "输入目录不含支持的图片。")
        records, errors = inspect_inputs(files, series=True)
    else:
        records, errors = inspect_inputs([path])
    require(not errors and len(records) == 1, "输入无效，请检查格式、图片顺序、位深与尺寸。")
    return records[0]


def inspect(scope, source, acquisition=False, scene=None, z_plane=None, frame=None, channel=None):
    from guvstudio.imaging.sources import isolated_readers, source_data

    extra = {}
    with isolated_readers():
        info = _inspect(scope, source)
        if acquisition or any((scene, z_plane, frame, channel)):
            from guvstudio.agent.diagnostics import inspect_plane

            extra["acquisition"] = inspect_plane(source_data(info.source), scene, z_plane, frame, channel)
    return dict(
        kind=info.kind,
        fields=len(info.scenes),
        scenes=[s + 1 for s in info.scenes],
        channels=[dict(id=c + 1, name=info.channel_names[c]) for c in info.channels],
        primary_channel=info.source.egfp + 1,
        brightfield_channel=info.source.brightfield + 1 if info.source.brightfield is not None else None,
        membrane_channel=info.source.membrane + 1 if info.source.membrane is not None else None,
        z_planes=[z + 1 for z in info.z[:100]],
        z_count=len(info.z),
        pixel_um=info.source.pixel_um,
        calibration_note=info.calibration_note,
        frames_first_field=info.count(info.source),
        signal_unit=info.signal_unit,
        sequence_files=len(info.files),
        **extra,
    )


def _extend(scope, project, workers, progress, stop):
    from guvstudio.core.models import Source
    from guvstudio.project.manifest import read_manifest
    from guvstudio.project.reader import StudyReader
    from guvstudio.project.registry import _local_record
    from guvstudio.review.apply import apply

    entry = scope.project(project)
    require(entry.stage == "trial", "只有试跑项目可继续全跑。")
    plain_tree(entry.root)
    meta = read_manifest(entry.root)
    with project_file(entry.root, "data/study.js").open(encoding="utf-8-sig") as stream:
        study = StudyReader(stream).read(lambda *_: None)
    require(
        study.get("previewOnly") and study.get("simpleAnalysis", {}).get("stage") == "trial",
        "试跑标记与项目内容不一致。",
    )
    original = _local_record(study["study"])
    require(original.is_file(), "没有本机原图登记，请先在桌面重新载入原图。")
    source_list = []
    for record in json.loads(original.read_text("utf-8-sig")):
        src = Source(**record)
        scope.original(src.path)
        for image in src.files or ():
            scope.original(image)
        source_list.append(src)
    require(source_list and len(source_list) == len(meta["inputs"]), "原图来源不完整。")
    smart = study["smartAnalysis"]
    settings = dict(
        action="full",
        trialFrames=None,
        workers=workers,
        ranges=smart["ranges"],
        clearOnly=smart["clearOnly"],
        trackingFit=study["simpleAnalysis"]["trackingFit"],
    )
    return apply(entry.root, settings, progress, stop, sources=source_list)


def execute(scope, task, params, progress, stop):
    from guvstudio.imaging.sources import spatial_unit
    from guvstudio.pipeline.smart import run
    from guvstudio.selection.track_control import relink_settings

    workers = params.get("workers", scope.max_workers)
    require(scope.allow_run and 1 <= workers <= scope.max_workers, "计算未授权或进程数超过上限。")
    if task == "guv_extend_trial":
        progress(0, 0, "核对试跑项目和本机原图")
        return _extend(scope, params["project"], workers, progress, stop)
    require(task == "guv_analyze", "未知的计算任务。")
    from guvstudio.selection.ranking_rule import from_agent

    sample = from_agent(params)
    progress(0, 0, "检查原图和通道")
    info = _inspect(scope, params["source"])
    src = info.source
    from guvstudio.imaging.brightfield import primary_for

    bf = params["brightfield_channel"] - 1 if "brightfield_channel" in params else src.brightfield
    require(bf is None or bf in info.channels, "指定的明场通道不存在。")
    primary = params.get("primary_channel", primary_for(info.channels, src.egfp, bf, src.membrane) + 1) - 1
    require(len(info.channels) == 1 or bf != primary, "多通道图像中明场不能作为主荧光通道。")
    locator = params["locator_channel"] - 1 if "locator_channel" in params else (bf if "brightfield_channel" in params else None)
    z = params.get("z_plane", src.z + 1) - 1
    require(primary in info.channels and (locator is None or locator in info.channels), "指定通道不存在。")
    require(z in info.z, "指定 Z 层不存在。")
    src = replace(
        src, egfp=primary, locator_channel=locator, z=z, pixel_um=params.get("pixel_um", src.pixel_um),
        brightfield=bf, membrane=None if src.membrane == bf else src.membrane,
    )
    low, high = params.get("min_diameter", 0), params.get("max_diameter", 0)
    require(not high or low <= high, "直径范围无效。")
    strategy = {
        "candidate_mode": params.get("candidate_mode", "auto_select"),
        "detection_policy": params.get("detection_policy", "balanced"),
    }
    for key in ("area_boundary", "drift_tracking", "split_detection"):
        if key in params:
            strategy[key] = params[key]
    widths = tuple(params.get(k, 1.5) for k in ("membrane_in_px", "membrane_out_px", "interior_gap_px"))
    links = relink_settings(params.get("relink_level", 5))
    if "same_id_gap" in params:
        require(links["enabled"], "0 级关闭接回，不能扩展同号漏检补找。")
        links["same_id_gap"] = params["same_id_gap"]
    trial = params.get("trial_frames", 3) if params.get("mode", "trial") == "trial" else None
    return run(
        [src],
        {spatial_unit(src): [low, high]},
        scope.projects,
        progress,
        stop,
        workers=workers,
        trial_frames=trial,
        strategy=strategy,
        clear_only=params.get("clear_only", True),
        clear_strictness=params.get("clarity", "standard"),
        stability=params.get("stability", "balanced"),
        region_widths=widths,
        relink=links,
        top_n=sample,
        quality=dict(
            tracking=params.get("quality_tracking", 60),
            edge=params.get("quality_edge", 32),
            measurement=params.get("quality_measurement", 8),
            minimumCoverage=params.get("quality_min_coverage", 0),
            minimumMeasured=params.get("quality_min_measured", 0),
        ),
        tracking_profile=params.get("tracking", "recommended"),
    )
