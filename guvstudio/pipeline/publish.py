"""Construct the project payload, provenance, preliminary reports and timings."""

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from guvstudio.core.geometry import SIDE
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.czi import Dataset as CziDataset
from guvstudio.imaging.sources import signal_unit, spatial_unit
from guvstudio.measurement.quantification import GFP_NAME
from guvstudio.measurement.size import SIZE_SELECTION
from guvstudio.pipeline.request import Execution
from guvstudio.reporting.tables import (
    CHANNEL_HEADERS,
    CHANNEL_SUMMARY_HEADERS,
    DETAIL_HEADERS,
    SUMMARY_HEADERS,
    write_open_tables,
    write_seed_mapping,
    write_strategy_comparison,
    write_summary,
)


@dataclass(frozen=True)
class TableSchema:
    detail: list
    channels: list
    summary: list
    channel_summary: list
    original_egfp: bool


def table_schema(sources, is_open):

    original_egfp = all(
        re.search(GFP_NAME, source_io.source_data(s).channel_names[s.egfp], re.I) for s in sources
    )
    all_adu = all(signal_unit(source_io.source_data(s)) == "ADU" for s in sources)
    all_um = all(spatial_unit(s) == "µm" for s in sources)
    frame_label = (
        "CZI 帧" if all(isinstance(source_io.source_data(s), CziDataset) for s in sources) else "原始帧"
    )

    def output_headers(headers):
        return [
            (h if original_egfp else h.replace("EGFP", "主通道"))
            .replace("CZI 帧", frame_label)
            .replace("(µm)", "(µm)" if all_um else "")
            .replace("(µm²)", "(µm²)" if all_um else "")
            .replace("(ADU)", "(ADU)" if all_adu else "")
            for h in headers
        ]

    detail_headers = output_headers(DETAIL_HEADERS)
    summary_headers = output_headers(SUMMARY_HEADERS)
    channel_headers = output_headers(CHANNEL_HEADERS)
    channel_summary_headers = output_headers(CHANNEL_SUMMARY_HEADERS)
    if is_open:
        detail_headers.append("检测等效直径（见尺寸单位）")
        for columns in (summary_headers, channel_summary_headers):
            columns[columns.index("入组数")] = "当帧去重实测球数"
    return TableSchema(
        detail_headers, channel_headers, summary_headers, channel_summary_headers, original_egfp
    )


def write_payload(job: Execution, schema: TableSchema):
    req, options, stage = job.request, job.options, job.stage
    progress, cancel = job.progress, job.cancel
    project, sources = job.fields, job.sources
    timer, catalog, workers = job.timer, job.catalog, job.workers
    resolved_cohort, relink = req.selection.cohort, req.relink
    summary_headers, channel_summary_headers = schema.summary, schema.channel_summary
    original_egfp = schema.original_egfp
    timer.begin("写入项目与逐球明细")
    progress(
        job.total,
        job.total,
        "保存单球观测与复核页面" if options.smart_analysis else "生成汇总表、分析图与复核页面",
    )
    if options.auto_review:
        from guvstudio.tracking.auto_review import write_review

        write_review(stage, job.review_rows, project)
    write_strategy_comparison(stage, project)
    if job.is_open:
        write_open_tables(stage, project, include_counts=not req.review)
    elif options.candidate_mode == "multiscale" or options.enroll_all:
        write_seed_mapping(stage, project)
    figures = []
    if not options.smart_analysis:
        write_summary(
            stage,
            job.summaries,
            job.channel_summaries,
            project,
            options,
            summary_headers,
            channel_summary_headers,
            original_egfp,
        )
        from guvstudio.reporting.plots import plot_figures

        figures = plot_figures(project, stage / "figures")
    payload = dict(
        version=2,
        study=job.project_name,
        preview=SIDE,
        fields=project,
        figures=figures,
        measurements=job.measured,
        target=None if options.enroll_all or job.is_open else options.samples,
    )
    if job.is_open:
        payload["postselectionVersion"] = 1
        if not req.live:
            from guvstudio.review.variants import save_manifest

            save_manifest(
                stage,
                job.comparisons,
                project_id=job.project_name,
                preview_only=bool(req.review and options.frame_limit),
            )
    if req.full_project:
        payload["fullProject"] = dict(
            schemaVersion=1,
            allFrames=not options.frame_limit,
            allScenes=not options.scene_limit,
            allChannels=True,
            selectedZ=[s.z + 1 for s in sources],
            diameterUnit="field.spatialUnit",
            roiAnchor="first_observation",
        )
    if req.full_project and any(f.get("trackingStartFrame") for f in project):
        payload["fullProject"]["trackingStartFrames"] = {f["key"]: f["trackingStartFrame"] for f in project}
    if options.smart_analysis:
        payload["smartAnalysis"] = dict(
            version=2,
            ranges=req.selection.ranges,
            clearOnly=req.selection.clear_only,
            clearStrictness=req.selection.clear_strictness,
            awaitingConfirmation=True,
            selection=SIZE_SELECTION,
            tracking="all_detected_sizes",
        )
    if req.review:
        from guvstudio.selection.relink_settings import write_audit

        write_audit(stage, project, relink)
        from guvstudio.selection.quality import RANKING_VERSION

        payload["simpleAnalysis"] = dict(
            qualityVersion=RANKING_VERSION,
            version=5,
            regionWidths=list(options.region_widths),
            stage="trial" if options.frame_limit else "review",
            shapeMode="off",
            workers=options.workers,
            workerPool=workers,
            trialFrames=options.frame_limit or None,
            trackingFit=options.tracking_profile,
            detectorRanges=req.reuse.detector_ranges or req.selection.ranges,
            strategy=req.strategy or {},
            cohort=resolved_cohort,
            relink=relink,
            relinkVersion=req.relink_version,
            topN=req.selection.top_n,
            quality=req.selection.quality,
            stability=req.selection.stability,
            clearStrictness=req.selection.clear_strictness,
        )
        payload["previewOnly"] = bool(options.frame_limit)
        from guvstudio.measurement.region_policy import store as store_region_policy

        store_region_policy(payload["simpleAnalysis"], req.reuse.region_policy)
        if req.reuse.catalog_parent:
            from guvstudio.review.region_calibration import audit

            previous=req.reuse.catalog_parent.study.get("simpleAnalysis", {})
            evidence=audit(previous, options.region_widths)
            if evidence is not None:
                payload["simpleAnalysis"]["regionCalibration"]=evidence
        if req.reuse.saved_fields:
            cfg = payload["simpleAnalysis"]
            cfg["reusedFields"] = list(req.reuse.saved_fields.fields)
            for key, mapping in req.reuse.saved_fields.lists.items():
                cfg[key] = {k: lst for k, lst in mapping.items() if k in req.reuse.saved_fields.fields}
        if req.reuse.catalog_parent and getattr(req.reuse.catalog_parent, "update_plan", None):
            payload["simpleAnalysis"]["updatePlan"] = req.reuse.catalog_parent.update_plan
    if catalog:
        if req.reuse.catalog_parent:
            from guvstudio.project.manual_transfer import transfer

            transfer(req.reuse.catalog_parent, project, payload["simpleAnalysis"], stage, cancel)
        for field in project:
            if not field.get("candidateVersion") and field["key"] in catalog.old:
                field["candidateVersion"] = catalog.old[field["key"]]
        active = {f.get("candidateVersion") for f in project}
        catalog.publish(active, cancel)

        payload["candidateCatalog"] = dict(
            version=1, page="候选与版本.html", database="data/GUV候选库.sqlite"
        )
    if req.review:
        from guvstudio.reporting.motion_audit import write as write_motion
        from guvstudio.selection.best_tracks import write_audit as write_ranking

        if (req.strategy or {}).get("split_detection"):
            from guvstudio.tracking.split_candidates import from_run

            timer.begin("核对分裂候选")
            from_run(project, sources, progress, cancel)
            timer.begin("写入项目与逐球明细")
        else:
            for field in project:
                field.pop("splitReview", None)
        write_motion(stage, project, cancel)
        write_ranking(stage, payload, cancel)
    from guvstudio.imaging.acquisition import write_csv
    from guvstudio.project.study import write_study
    from guvstudio.reporting.shape_report import write_shapes

    write_csv(stage, project, cancel)
    if payload.get("simpleAnalysis", {}).get("regionPolicy"):
        from guvstudio.reporting.region_audit import write as write_region_audit

        write_region_audit(stage, payload, cancel)
    if not payload.get("previewOnly"):
        write_shapes(stage / "results", project, cancel)

    write_study(stage / "data/study.js", payload, cancel)

    return payload


def write_provenance(job: Execution, payload):
    req, options, stage = job.request, job.options, job.stage
    project, sources = job.fields, job.sources
    provenance = {
        "parameters": asdict(options),
        "inputs": [
            {
                **asdict(s),
                "path": Path(s.path).name,
                "files": [Path(f).name for f in source_io.source_data(s).files]
                if hasattr(source_io.source_data(s), "files")
                else None,
            }
            for s in sources
        ],
        "cohorts": [
            {
                "field": f["key"],
                "start_frame": f["seedFrame"],
                "candidates": f["candidates"],
                "selected": f["cohort"],
                "locator_channel": f["locator"] + 1,
                "cohort_mode": f["cohortMode"],
                "frame_methods": f["frameMethods"],
                "candidate_mode": f["candidateMode"],
                "segmentation_strategy": f["outlineMethod"],
                "area_boundary": f["areaBoundary"],
                "circle_size": f.get("circleSize") is True,
                "area_boundary_label": f["areaBoundaryLabel"],
                "seed_membership": f["seedMembership"],
                "selection_report": f["selectionReport"],
                "tracking_summary": f["trackingSummary"],
                "tracking_profile": f.get("trackingProfile"),
                "spatial_unit": f["spatialUnit"],
                "signal_unit": f["signalUnit"],
                "time_source": f["timeSource"],
                "format": f["format"],
                "quantified_channels": [{"id": c["id"] + 1, "name": c["name"]} for c in f["channels"]],
            }
            for f in project
        ],
        "reference_csv": [
            {"path": f["referenceCsv"], "row_slot_ids": f["referenceIds"]}
            for f in project
            if f["referenceCsv"]
        ],
    }
    if req.full_project:
        provenance["full_project"] = payload["fullProject"]
    if any("shapeQuality" in f for f in project):
        provenance["shape_quality"] = dict(
            version=1,
            scope="per_observation",
            strict_initial_export=req.selection.clear_only,
            clearStrictness=req.selection.clear_strictness,
        )
    if options.smart_analysis:
        provenance["smart_analysis"] = payload["smartAnalysis"]
        if req.review:
            provenance["simple_analysis"] = payload["simpleAnalysis"]
        for cohort, field in zip(provenance["cohorts"], project, strict=True):
            cohort.update(
                smart_tuning=field["smartTuning"],
                smart_locator=field["smartLocator"],
                smart_tracking=field["smartTracking"],
                requested_size_range=field["smartSizeRange"],
            )
    from guvstudio.project.manifest import write_manifest

    write_manifest(stage, payload, provenance)


def finish_project(job: Execution, schema: TableSchema):
    req, options, stage = job.request, job.options, job.stage
    progress, cancel = job.progress, job.cancel
    timer, workers = job.timer, job.workers
    payload = write_payload(job, schema)
    write_provenance(job, payload)
    if options.smart_analysis:
        from guvstudio.reporting.smart_report import write_preliminary

        progress(
            job.total, job.total, "保存逐球实测数据" if req.review else "保存初步单球数据，准备逐帧参数对比"
        )
        write_preliminary(stage, payload, cancel)
    if req.review:
        from guvstudio.pipeline.smart import finish

        finish(stage, payload, progress, cancel)
    if req.review:
        timer.save(
            stage, project=job.project_name, workers=workers, plan=payload["simpleAnalysis"].get("updatePlan")
        )
