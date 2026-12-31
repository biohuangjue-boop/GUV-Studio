"""Convert measurements into one field record and save alternate tracking fits."""

from guvstudio.core.geometry import fixed_guv_id, track_guv_id
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.brightfield import label
from guvstudio.imaging.intake import source_display_name
from guvstudio.imaging.sources import signal_unit, spatial_scale, spatial_unit
from guvstudio.measurement import region_signal
from guvstudio.pipeline.request import Execution
from guvstudio.segmentation.boundary import STRATEGIES
from guvstudio.segmentation.centers import CENTER_METHODS
from guvstudio.segmentation.refinement import area_boundary_label
from guvstudio.segmentation.segment import CANDIDATE_MODES


def field_record(
    job: Execution, item, field_options, detected, tracks, tracking_summary, report, frames, csv_path, slots
):
    req, options, stage = job.request, job.options, job.stage
    source = item["source"]
    seed = item["seed_index"]
    dataset_meta = source_io.source_data(source)
    names = dataset_meta.channel_names
    membrane = item.get("displayMembrane", source.membrane)
    field = dict(
        regionFluorescence=item.get("regionInfo") or region_signal.method(field_options.region_widths),
        key=item["key"],
        file=item["file"],
        label=item["label"],
        source=source_display_name(source.path, getattr(source, "files", None)),
        native=item["size"],
        width=item["width"],
        height=item["height"],
        pixelUm=source.pixel_um,
        pixelScale=spatial_scale(source),
        spatialUnit=spatial_unit(source),
        signalUnit=signal_unit(dataset_meta, source),
        candidateMode=field_options.candidate_mode,
        outlineMethod=field_options.segmentation_strategy,
        detectionPolicy=field_options.detection_policy,
        areaBoundary=field_options.area_boundary,
        areaBoundaryLabel=area_boundary_label(field_options),
        enrollAll=field_options.enroll_all or job.is_open,
        cohortMode=options.cohort_mode,
        referenceIndex=seed,
        openFrameCounts=item.get("open_frame_counts", []),
        openIdentity=[
            dict(v, id=fixed_guv_id(item["key"], v["number"])) for v in item.get("open_identity", [])
        ],
        openEvents=item.get("open_events", []),
        frameMethods=[
            dict(
                candidate=(fr.get("selection") or {}).get("effective_candidate"),
                base=(fr.get("selection") or {}).get("base"),
                outline=(fr.get("selection") or {}).get("effective_outline"),
            )
            for fr in detected
        ]
        if job.is_open
        else [],
        selectionReport=report,
        trackingSummary=tracking_summary,
        segmentationLabel=CANDIDATE_MODES[field_options.candidate_mode]
        + " · "
        + STRATEGIES[field_options.segmentation_strategy]
        + (
            " · 逐帧独立检测与一对一关联"
            if job.is_open
            else (" · 双向寻回" if field_options.verified_tracking else "")
            + (" · 尺度自适应追踪" if field_options.scale_tracking else "")
            + (" · 原位邻域寻回" if field_options.local_tracking else "")
            + (" · 整段原图连续追踪" if field_options.sequence_tracking else "")
        ),
        centerLabel=CENTER_METHODS[field_options.center_method],
        circleSize=field_options.area_boundary == "follow"
        and field_options.segmentation_strategy == "best_circle",
        autoReview=field_options.auto_review,
        signalNote=getattr(dataset_meta, "signal_note", "CZI 原始像素"),
        relative=getattr(dataset_meta, "relative", True),
        format=getattr(dataset_meta, "kind", "CZI"),
        hasMembrane=membrane is not None and membrane != source.egfp,
        egfpLabel=names[source.egfp],
        membraneLabel=names.get(membrane),
        membraneChannel=membrane,
        primary=source.egfp,
        locator=item["locator"],
        seedFrame=None if job.is_open else item["times"][seed] + 1,
        channels=[{"id": c, "name": names[c]} for c in item["channels"]],
        cohort=[track_guv_id(item, i) for i in range(len(tracks))],
        seedMembership=item["seed_membership"],
        candidates=len(detected[seed]["objects"]),
        timeSource=item["time_source"],
        frames=frames,
        referenceCsv=csv_path.relative_to(stage).as_posix() if csv_path else None,
        referenceAll=bool(csv_path and job.is_open and field_options.csv_samples == 0),
        referenceIds=[id_ for id_, _ in slots],
    )
    bf = getattr(source, "brightfield", None)
    if bf is not None:
        field["brightfield"] = bf
        field["brightfieldLabel"] = label(names[bf])
        if bf == source.egfp:
            field["egfpLabel"] = label(names[bf])
            field["channels"][0]["name"] = label(names[bf])
    extra_channels = [
        dict(id=c, name=label(names[c]) if c == bf else names[c])
        for c in item.get("images", ())
        if c not in item["channels"]
    ]
    if extra_channels:
        field["imageChannels"] = [*field["channels"], *extra_channels]
    if not req.live:
        from guvstudio.imaging.acquisition import attach

        attach(field, dataset_meta, item)
    if "motionAudit" in item:
        field["motionAudit"] = item["motionAudit"]
    if "trackingStartFrame" in item:
        field["trackingStartFrame"] = item["trackingStartFrame"]
    if "localRecovery" in item:
        field["localRecovery"] = item["localRecovery"]
    if "gapDiagnostics" in item:
        field["gapDiagnostics"] = item["gapDiagnostics"]
    if req.review:
        active = item["bracketRecoveryEnabled"]
        bracket = item["localRecovery"]["bracketed"] if active else dict(version=1, added=0)
        field["bracketRecovery"] = dict(bracket, enabled=active)
        if active:
            field["bracketRecovery"]["sizeRange"] = item["bracketSizeRange"]
    if item["shape_quality"]:
        from guvstudio.selection.shape_quality import REASONS

        field["shapeQuality"] = dict(version=1, reasons=REASONS)
    if "tracking_profile_report" in item:
        field["trackingProfile"] = item["tracking_profile_report"]
    if options.smart_analysis:
        field.update(
            smartTuning=item["smartTuning"],
            smartLocator=item["smartLocator"],
            smartSizeRange=item["smartSizeRange"],
            smartTracking=item["smart_tracking"],
        )
    return field


def save_associations(
    job: Execution, item, label, pool, field_options, field, detected, tracks, version, tracking_frame
):
    req = job.request
    progress, cancel = job.progress, job.cancel
    timer, catalog = job.timer, job.catalog
    frames = field["frames"]
    timer.field(
        item["key"],
        len(detected),
        sum(bool(f.get("fromCatalog")) for f in detected),
        sum(len(f["objects"]) for f in detected),
        sum(len(f["objects"]) for f in frames),
        "沿用本视野"
        if "replaySource" in item.get("smartTuning", {})
        else (item.get("smartTuning", {}).get("reuse") or {}).get("decision", ""),
    )
    timer.begin("保存关联与复核方案", item["key"])
    if req.compare or req.review:
        by_id = {track_guv_id(item, i): tr for i, tr in enumerate(tracks)}
        order = [[by_id[o[0]][t]["_review_index"] for o in fr["objects"]] for t, fr in enumerate(frames)]
    if req.review:
        if catalog:
            catalog.assign(version, item, detected, frames, order, cancel)
            field["candidateVersion"] = version
        from guvstudio.pipeline.smart import review_fits
        from guvstudio.tracking.track_relink import finalize_indices

        finalize_indices(item["relinkAudit"], order, item["times"])
        field["relinkAudit"] = item["relinkAudit"]
        if req.preview.plan is None and "trackingStartFrame" not in item and "motionAudit" not in item:
            progress(job.done, job.total, "准备复核时可即时切换的追踪编号 · " + label)
            field["simpleFits"] = review_fits(
                item,
                field_options,
                detected,
                order,
                cancel,
                on_frame=tracking_frame,
                on_fit=lambda n, count: progress(n, count, "复核追踪方案 · " + label),
            )
        item.pop("_motion_cache", None)
        if "_tracking_images" in item:
            images = item.pop("_tracking_images")
            timer.fields[item["key"]].update(
                rawPlaneReads=images.loads,
                rawPlaneReuse=images.hits,
                peakPlaneCacheMiB=round(images.peak / 1024**2, 2),
            )
            if images.temporary is not None:
                timer.fields[item["key"]].update(
                    temporaryPlaneReuse=images.temporary.hits,
                    temporaryPlaneMiB=round(images.temporary.used / 1024**2, 2),
                )
            images.values.clear()
    if req.compare:
        from guvstudio.review.variants import build_field

        job.comparisons[item["key"]] = build_field(
            field,
            item,
            field_options,
            pool,
            cancel,
            lambda m: progress(job.done, job.total, "调参对比 · " + label + " · " + m),
            cached=(detected, order),
        )
