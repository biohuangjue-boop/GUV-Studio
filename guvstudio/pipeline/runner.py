"""Validate a job, schedule independent fields, and control the publication boundary."""

import csv
import shutil
import uuid
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from guvstudio.core.models import Cancelled, Options
from guvstudio.core.runtime import StageLog, TrackingImages, analysis_pool_size
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.planning import plans
from guvstudio.imaging.sources import spatial_unit
from guvstudio.measurement import region_signal
from guvstudio.pipeline.calibration import configure_field
from guvstudio.pipeline.candidates import detect_field
from guvstudio.pipeline.field_result import field_record, save_associations
from guvstudio.pipeline.measure import measure_frames, track_and_refine
from guvstudio.pipeline.publish import finish_project, table_schema
from guvstudio.pipeline.request import Execution, RunRequest
from guvstudio.project.staging import staged_directory


def run_full_project(sources, options, destination, progress=lambda *a: None, stopped=lambda: False):
    """Measure every detectable observation of every frame at the chosen Z, once."""
    full_options = replace(
        options,
        cohort_mode="all_frames",
        start_frame=1,
        frame_limit=0,
        scene_limit=0,
        enroll_all=True,
        samples=Options.samples,
        diameter=3.0,
        size_filter=True,
        diameter_min=0.0,
        diameter_max=0.0,
    )
    inputs = [replace(s, channels=None) for s in sources]
    return run(inputs, full_options, destination, progress, stopped, request=RunRequest(mode="full"))


def smart_options(workers, tracking_profile, region_widths, trial_frames=None):
    return Options(
        region_widths=region_signal.normalize(region_widths),
        workers=workers,
        cohort_mode="all_frames",
        enroll_all=True,
        size_filter=True,
        diameter_min=0.0,
        csv_samples=0,
        diameter_max=0.0,
        smart_analysis=True,
        candidate_mode="multiscale",
        segmentation_strategy="auto_select",
        area_boundary="follow",
        tracking_profile=tracking_profile,
        frame_limit=trial_frames or 0,
        scene_limit=1 if trial_frames else 0,
    )


def run_smart(
    sources,
    ranges,
    destination,
    progress=lambda *a: None,
    stopped=lambda: False,
    *,
    workers=Options.workers,
    clear_only=False,
    clear_strictness="standard",
    tracking_profile="recommended",
    review_compare=False,
    region_widths=None,
    trial_frames=None,
    request=None,
):
    """Tune per field, track all detected sizes, then export the requested cohort."""
    from guvstudio.selection.clear_rules import validate as validate_clarity
    from guvstudio.selection.diameter_preview import validate_range

    validate_clarity(clear_strictness)
    if not sources:
        raise ValueError("请先添加图像或视频数据")
    if type(clear_only) is not bool:
        raise ValueError("只统计清晰近圆单球需为布尔值")
    if type(review_compare) is not bool:
        raise ValueError("生成调参对比包需为布尔值")
    if not isinstance(ranges, dict):
        raise ValueError("请按各数据的尺寸单位指定直径范围")
    wanted = {}
    for unit in dict.fromkeys(spatial_unit(s) for s in sources):
        limits = ranges.get(unit)
        if not isinstance(limits, (list, tuple)) or len(limits) != 2:
            raise ValueError(f"缺少 {unit} 的直径范围，输入 0 表示该端不限")
        if any(isinstance(value, bool) for value in limits):
            raise ValueError(f"{unit} 的直径请输入非负数字，输入 0 表示该端不限")
        try:
            numbers = [float(value) for value in limits]
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"{unit} 的直径请输入非负数字，输入 0 表示该端不限") from exc
        wanted[unit] = validate_range(*numbers)
    inputs = [replace(s, channels=None) for s in sources]

    options = smart_options(workers, tracking_profile, region_widths, trial_frames)
    req = request or RunRequest(mode="smart")
    if req.mode not in ("smart", "review"):
        raise ValueError("智能分析需要相应的项目模式。")
    selection = replace(
        req.selection, ranges=wanted, clear_only=clear_only, clear_strictness=clear_strictness
    )
    req = replace(req, selection=selection, compare=review_compare)
    return run(inputs, options, destination, progress, stopped, request=req)


def _plans(sources, options, first_source_number, req, progress, cancel):

    on_field = None
    if options.smart_analysis:
        field_count = sum(
            len(source_io.source_data(src).scenes[: options.scene_limit or None]) for src in sources
        )

        def on_field(n, name):
            progress(n - 1, field_count, f"核对定位通道 · 视野 {n}/{field_count} · {name}")

    plan = (
        [req.preview.plan]
        if req.preview.plan is not None
        else plans(
            sources,
            options,
            first_source_number,
            cancel,
            locator_frame_limit=options.frame_limit if req.review else 0,
            strategy=req.strategy,
            cohort=req.selection.cohort,
            on_field=on_field,
            verified_locators=req.reuse.verified_locators,
            prefer_stable_membrane=req.relink_version >= 4,
        )
    )
    if req.review:
        from guvstudio.selection.cohort import normalize as normalize_cohort
        from guvstudio.selection.relink_settings import normalize as normalize_relink
        from guvstudio.selection.track_control import bracket_enabled as needs_bracket

        relink = normalize_relink(req.relink)
        if type(req.relink_version) is not int or req.relink_version not in (1, 2, 3, 4, 5):
            raise ValueError("无法识别断轨接回版本")
        bracket_enabled = (
            req.local_recovery
            and options.local_tracking
            and needs_bracket(relink)
            and (req.strategy or {}).get("candidate_mode") != "free_outline"
        )
        for p in plan:
            p.update(
                relinkSettings=relink,
                relinkVersion=req.relink_version,
                bracketRecoveryEnabled=bracket_enabled,
            )
        fields = [{"key": p["key"], "frames": [{"sourceFrame": t + 1} for t in p["times"]]} for p in plan]
        resolved_cohort = normalize_cohort(
            req.selection.cohort, fields, allow_extra=bool(options.frame_limit)
        )

        req = replace(req, relink=relink, selection=replace(req.selection, cohort=resolved_cohort))
    return plan, req


def _project_name(options, req):

    tag = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:5]
    prefix = (
        "GUV智能项目_" if options.smart_analysis else ("GUV全量项目_" if req.full_project else "GUV分析_")
    )
    if req.review:
        prefix = "GUV试跑_" if options.frame_limit else "GUV待复核_"
    project_name = prefix + tag
    return project_name


def _workers(req, options, plan):

    workers = min(options.workers, max(len(item["times"]) for item in plan))
    if (
        req.review
        and req.reuse.reuse_calibration
        and not req.live
        and not (req.strategy or {}).get("sensitivity")
    ):
        # Short trials can still run three independent sensitivity levels per frame.
        workers = min(options.workers, max(workers, 3 * min(4, max(len(item["times"]) for item in plan))))
    if req.live:
        workers = min(3, workers)
    workers = analysis_pool_size(workers, plan)
    return workers


def _check_reuse(req, plan, schema, total, progress, cancel):

    if req.reuse.saved_fields:
        from guvstudio.tracking.auto_review import HEADERS as review_headers

        req.reuse.saved_fields.check_plan(plan)
        if not req.reuse.saved_fields.tables_available((schema.detail, schema.channels, review_headers)):
            from guvstudio.project.originals import _restore_plan

            for item in plan:
                field = req.reuse.saved_fields.fields.get(item["key"])
                if field:
                    progress(0, total, "旧版表格需更新，核对原始定位图 · " + field["label"])
                    _restore_plan(req.reuse.saved_fields.project, field, item["source"], cancel)
            return replace(req, reuse=replace(req.reuse, saved_fields=None))
    return req


def _copy_saved(job: Execution, item, label, writer, multi_writer):
    req, options, stage = job.request, job.options, job.stage
    progress, cancel, timer = job.progress, job.cancel, job.timer
    source = item["source"]
    from guvstudio.review.reuse import update_links

    progress(job.done, job.total, "沿用已核对编号及逐球实测 · " + label)
    field = req.reuse.saved_fields.copy_field(
        item["key"], stage, writer, multi_writer, job.review_rows, cancel
    )
    if field.get("relinkAudit") and field["relinkAudit"]["settings"] != req.relink:
        update_links(field, req.relink)
    field["smartSizeRange"] = list(req.selection.ranges[spatial_unit(source)])
    field["trackingProfile"]["requested"] = options.tracking_profile
    job.fields.append(field)
    job.measured += sum(o[5] is not None for fr in field["frames"] for o in fr["objects"])
    amount = sum(len(fr["objects"]) for fr in field["frames"])
    timer.field(
        item["key"],
        len(field["frames"]),
        len(field["frames"]),
        sum(fr["candidates"] for fr in field["frames"]),
        amount,
        "沿用全部实测",
    )
    job.done += len(field["frames"])


def _process_field(job: Execution, item, ordinal, pool, writer, multi_writer):
    """Process one field. Frame arrays fall out of scope before entering the next field."""
    job.cancel()
    label = f"视野 {ordinal}/{job.field_count} · {item['label']}"
    if len(job.sources) > 1:
        label += f" · 文件 {item['file']}"
    saved = job.request.reuse.saved_fields
    if saved and item["key"] in saved.fields:
        job.timer.begin("沿用原测量", item["key"])
        _copy_saved(job, item, label, writer, multi_writer)
        return
    job.timer.begin("校准", item["key"])
    opts, seed, report = configure_field(job, item, label, pool)
    detected, version = detect_field(job, item, label, pool, opts, seed)
    with ExitStack() as resources:
        if job.request.review and not job.request.live:
            cache = TrackingImages(locator=item["locator"], frames=len(detected), temporary=job.stage)
            item["_tracking_images"] = cache
            resources.callback(cache.close)
            resources.callback(item.pop, "_tracking_images", None)
        tracks, summary, on_frame = track_and_refine(job, item, label, pool, opts, detected)
        frames, csv_path, slots = measure_frames(
            job, item, label, pool, opts, detected, tracks, writer, multi_writer
        )
        field = field_record(job, item, opts, detected, tracks, summary, report, frames, csv_path, slots)
        if job.request.review and not job.request.live and len(frames) > 1:
            from guvstudio.tracking.tail_audit import diagnose

            job.timer.begin("追踪末端核查", item["key"])
            job.progress(job.done, job.total, "核对提前结束的轨迹 · " + label)
            field["tailAudit"] = diagnose(item, detected, tracks, frames, job.cancel)
        save_associations(job, item, label, pool, opts, field, detected, tracks, version, on_frame)
        job.fields.append(field)


@contextmanager
def _writers(job, schema):
    if job.request.live:
        yield None, None
        return
    with ExitStack() as stack:

        def writer(filename, header):
            stream = stack.enter_context(
                (job.stage / "results" / filename).open("w", encoding="utf-8-sig", newline="")
            )
            out = csv.writer(stream)
            out.writerow(header)
            return out

        yield writer("逐帧GUV实测明细.csv", schema.detail), writer("多通道荧光实测.csv", schema.channels)


def _execute(job: Execution, plan, schema):
    if not job.request.live:
        from guvstudio.project.templates import VIEWER

        shutil.copytree(VIEWER, job.stage, dirs_exist_ok=True)
    for name in ("results", "data", "figures"):
        (job.stage / name).mkdir()
    with ExitStack() as resources:
        if job.request.review and not job.request.live:
            from guvstudio.project.candidate_catalog import Catalog

            job.catalog = Catalog(job.stage, job.request.reuse.catalog_parent)
            resources.callback(job.catalog.close)
        if job.reuse_across_fields:
            job.calibration_bank.update(job.request.reuse.calibration_prior or {})
        from guvstudio.core.workers import frame_pool

        executor = ThreadPoolExecutor if job.request.live else ProcessPoolExecutor
        saved = job.request.reuse.saved_fields
        with (
            saved if saved else nullcontext(),
            _writers(job, schema) as (writer, multi_writer),
            frame_pool(job, executor, plan) as pool,
        ):
            for ordinal, item in enumerate(plan, 1):
                _process_field(job, item, ordinal, pool, writer, multi_writer)
        job.cancel()
        if job.request.live:
            return job.request.preview.result(job.fields[0], job.stage)
        finish_project(job, schema)


def run(
    sources,
    options,
    destination,
    progress=lambda *a: None,
    stopped=lambda: False,
    *,
    first_source_number=1,
    preflight_capture=None,
    preview_window=False,
    request=None,
):
    """Coordinate a manual, full-field or review project from one explicit request."""
    req = request or RunRequest()
    if not sources:
        raise ValueError("请先添加图像或视频数据")
    if options.smart_analysis != (req.mode in ("smart", "review")):
        raise ValueError("项目工作流与智能分析开关不一致。")

    def cancel():
        if stopped():
            raise Cancelled("已取消任务")

    cancel()
    timer = StageLog("读取数据与定位通道")
    if options.smart_analysis and not req.selection.ranges:
        raise ValueError("请通过智能分析入口设置各单位的直径范围")
    if preview_window:
        options = replace(options, frame_limit=min(3, options.frame_limit or 3))
    if options.candidate_mode == "free_outline":
        method = (
            "free_outline"
            if options.segmentation_strategy in ("auto", "auto_select")
            else options.segmentation_strategy
        )
        options = replace(
            options,
            segmentation_strategy=method,
            local_tracking=False,
            scale_tracking=False,
            fit_membrane=False,
            verified_tracking=False,
            sequence_tracking=False,
        )

    plan, req = _plans(sources, options, first_source_number, req, progress, cancel)
    if not plan:
        raise ValueError("没有可分析的视野。")
    timer.begin("准备项目")
    project_name = _project_name(options, req)
    final = Path(destination).resolve() / project_name
    total = sum(len(p["times"]) for p in plan)
    schema = table_schema(sources, options.cohort_mode == "all_frames")
    req = _check_reuse(req, plan, schema, total, progress, cancel)
    with staged_directory(final, cancel, publish=not req.live) as stage:
        parent = req.reuse.catalog_parent
        if parent is not None and not req.live:
            from guvstudio.library import experiment

            experiment.inherit(parent.root, stage)
        job = Execution(
            request=req,
            options=options,
            sources=sources,
            stage=stage,
            project_name=project_name,
            progress=progress,
            cancel=cancel,
            total=total,
            timer=timer,
            workers=_workers(req, options, plan),
            preflight_capture=preflight_capture,
            field_count=len(plan),
        )
        result = _execute(job, plan, schema)
        if req.live:
            return result
    if job.is_open:
        from guvstudio.project.registry import remember_sources

        remember_sources(project_name, sources)
    return final
