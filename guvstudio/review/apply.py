"""Apply the controls from one review page to a new project without altering the source."""

import json
import shutil
import uuid
from dataclasses import replace
from datetime import datetime

from guvstudio.core.models import Cancelled
from guvstudio.measurement import region_policy, region_signal
from guvstudio.measurement.size import SIZE_SELECTION
from guvstudio.pipeline.smart import calibration_seeds, run, saved_relink_version, write_landing
from guvstudio.pipeline.smart_overrides import normalize as normalize_strategy
from guvstudio.project.files import copy_for_review
from guvstudio.project.originals import _attach, _restore_plan
from guvstudio.project.registry import _local_record
from guvstudio.project.staging import staged_directory
from guvstudio.project.study import write_study
from guvstudio.review.plan import plan_update
from guvstudio.review.reuse import SavedMeasurements, update_links
from guvstudio.review.variants import _prior_variants, save_manifest
from guvstudio.selection.best_tracks import write_audit as write_ranking
from guvstudio.selection.cohort import normalize as normalize_cohort
from guvstudio.selection.postselection import load_project
from guvstudio.selection.quality import RANKING_VERSION
from guvstudio.selection.relink_settings import normalize as normalize_relink
from guvstudio.selection.track_control import bracket_enabled, relink_level
from guvstudio.tracking.track_relink import CURRENT_RELINK_VERSION


def _rescreen(project, settings, progress, check, *, sources=None):
    from guvstudio.core.runtime import StageLog

    timer = StageLog("准备独立副本")
    study = project.study
    old_id = study["study"]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:7]
    preview = bool(study.get("previewOnly"))
    state = "trial" if preview else "review"
    final = project.root.parent / (("GUV试跑_" if preview else "GUV待复核_") + stamp)
    ranges = settings["ranges"]
    fit = settings["trackingFit"]
    strict = settings["clearOnly"]
    with staged_directory(final, check) as stage:
        progress(0, 1, "正在将新设置应用到已保存的逐球测量")
        missing_regions = settings.get("measureRegions") is True and any(
            not f.get("regionFluorescence") for f in project.fields
        )
        remeasure = (
            missing_regions
            or settings["regionPolicy"]
            != region_policy.normalize(study["simpleAnalysis"].get("regionPolicy"))
            or tuple(settings["regionWidths"])
            != region_signal.normalize(study["simpleAnalysis"].get("regionWidths"))
        )
        copy_for_review(project, stage, check, study_id=final.name, remeasure=remeasure)
        if remeasure:
            timer.begin("更新膜区与内部荧光")
            region_signal.remeasure(
                project,
                stage,
                settings["regionWidths"],
                progress,
                check,
                policy=settings["regionPolicy"],
                sources=sources,
            )
        from guvstudio.reporting.motion_audit import write as write_motion

        split = settings["strategy"].get("split_detection", False)
        if split != bool((study["simpleAnalysis"].get("strategy") or {}).get("split_detection")):
            from guvstudio.tracking.split_candidates import refresh

            timer.begin("更新分裂候选")
            refresh(project, split, progress, check, sources)
        write_motion(stage, project.fields, check)
        timer.begin("更新筛选条件与名单")
        study["simpleAnalysis"]["regionWidths"] = settings["regionWidths"]
        region_policy.store(study["simpleAnalysis"], settings["regionPolicy"])
        if remeasure:
            from guvstudio.reporting.region_audit import write as write_region_audit

            write_region_audit(stage, study, check)
        study["simpleAnalysis"].setdefault("detectorRanges", study["smartAnalysis"]["ranges"])
        study["simpleAnalysis"]["workers"] = settings["workers"]
        study["simpleAnalysis"]["updatePlan"] = settings["updatePlan"]
        study["simpleAnalysis"]["reusedFields"] = [f["key"] for f in project.fields]
        study["simpleAnalysis"].pop("confirmedFrom", None)
        study["simpleAnalysis"].pop("groupSummaryVersion", None)
        study["simpleAnalysis"].pop("trackSummaryVersion", None)
        study["simpleAnalysis"].update(
            version=5,
            reusedFrom=old_id,
            stage=state,
            clearStrictness=settings["clearStrictness"],
            trackingFit=fit,
            cohort=settings["cohort"],
            strategy=settings["strategy"],
            relink=settings["relink"],
            topN=settings["topN"],
            quality=settings["quality"],
            qualityVersion=RANKING_VERSION,
            stability=settings["stability"],
        )
        study["smartAnalysis"].update(
            selection=SIZE_SELECTION,
            ranges=ranges,
            clearOnly=strict,
            clearStrictness=settings["clearStrictness"],
            awaitingConfirmation=True,
        )
        study["study"] = final.name
        for f in project.fields:
            f["smartSizeRange"] = ranges[f["spatialUnit"]]
            f["trackingProfile"]["requested"] = fit
        if settings.get("replayLinks"):
            from guvstudio.selection.relink_settings import write_audit

            for field in project.fields:
                update_links(field, settings["relink"])
            write_audit(stage, project.fields, settings["relink"])
        progress(0, 1, "正在更新筛选结果和完整复核页")
        from guvstudio.reporting.shape_report import refresh_shapes
        from guvstudio.reporting.smart_report import write_track_summary

        if not preview:
            refresh_shapes(stage, project.fields,check)
        write_track_summary(stage, study, check)
        write_ranking(stage, study, check)
        write_study(stage / "data/study.js", study, check)
        save_manifest(
            stage,
            _prior_variants(project.root, allow_preview=preview),
            project_id=final.name,
            preview_only=preview,
        )
        from guvstudio.project.manifest import read_manifest, write_manifest

        meta = read_manifest(stage)
        meta["parameters"]["tracking_profile"] = fit
        meta["parameters"]["workers"] = settings["workers"]
        meta["parameters"]["region_widths"] = settings["regionWidths"]
        if "shape_quality" in meta:
            meta["shape_quality"].update(
                strict_initial_export=strict, clearStrictness=settings["clearStrictness"]
            )
        for c, f in zip(meta["cohorts"], project.fields, strict=True):
            c.update(requested_size_range=f["smartSizeRange"], tracking_profile=f["trackingProfile"])
        write_manifest(stage, study, meta)
        audit = stage / "智能分析记录.json"
        record = json.loads(audit.read_text("utf8"))
        record.pop("confirmedFrom", None)
        record.pop("groupSummaryVersion", None)
        record.pop("trackSummaryVersion", None)
        record["trackingStrength"] = relink_level(settings["relink"])
        record.update(
            updatePlan=settings["updatePlan"],
            regionWidths=settings["regionWidths"],
            regionPolicy=settings["regionPolicy"],
            stage=state,
            awaitingConfirmation=True,
            study=final.name,
            ranges=ranges,
            clearOnly=strict,
            clearStrictness=settings["clearStrictness"],
            cohort=settings["cohort"],
            strategy=settings["strategy"],
            relink=settings["relink"],
            topN=settings["topN"],
            quality=settings["quality"],
            qualityVersion=RANKING_VERSION,
            stability=settings["stability"],
            excludedIds=study["simpleAnalysis"].get("excludedIds", {}),
            includedIds=study["simpleAnalysis"].get("includedIds", {}),
            excludedObservations=study["simpleAnalysis"].get("excludedObservations", {}),
        )
        for c, f in zip(record["fields"], project.fields, strict=True):
            c["trackingProfile"] = f["trackingProfile"]
        audit.write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf8")
        write_landing(stage, state)
        progress(0, 1, "正在保存新版本的复核项目")
        timer.save(stage, project=final.name, plan=settings["updatePlan"])
    old_registry = _local_record(old_id)
    if old_registry.is_file():
        try:
            shutil.copy2(old_registry, _local_record(final.name))
        except OSError:
            pass
    return final


def apply(
    project_root, settings, progress=lambda *args: None, stopped=lambda: False, *, workers=None, sources=None,
    contour_snapshot=None, region_calibration=None,
):
    def check():
        if stopped():
            raise Cancelled("已取消复核")

    check()
    project = contour_snapshot if contour_snapshot is not None else load_project(project_root)
    if not project.study.get("simpleAnalysis"):
        raise ValueError("请选择一键分析生成的项目")
    if isinstance(settings, dict) and settings.get("action") == "contour":
        from guvstudio.review.contour_save import save_contours
        from guvstudio.review.settings import validate_update

        return save_contours(project, validate_update(settings), progress, check, sources)
    if isinstance(settings, dict) and settings.get("action") == "confirm":
        from guvstudio.review.settings import validate_update

        settings = validate_update(settings)
        from guvstudio.review.confirmation import confirm

        events = settings.get("eventDetection", project.study["simpleAnalysis"].get("eventDetection"))
        return confirm(
            project,
            progress,
            check,
            excluded_ids=settings.get("excludedIds"),
            included_ids=settings.get("includedIds"),
            excluded_observations=settings.get("excludedObservations"),
            event_detection=events,
            shape_mode=settings.get("shapeMode"),
            selection=settings.get("selection"),
        )
    update = plan_update(project, settings, check, workers=workers)
    settings = update.settings
    progress(0, 1, update.label + " · " + update.reason)
    original = project.study["simpleAnalysis"]
    from guvstudio.review.region_calibration import audit as calibration_record

    calibration = calibration_record(original, settings["regionWidths"], region_calibration)
    if calibration is not None and not settings["regionPolicy"]["channelName"]:
        if calibration.get("coverageAdaptive", False) != settings["regionPolicy"]["adaptive"]:
            calibration.pop("coverage", None)
            calibration.pop("coverageAdaptive", None)
        original["regionCalibration"] = calibration
    else:
        original.pop("regionCalibration", None)
    preview = bool(project.study.get("previewOnly"))
    n, workers, widths = settings["trialFrames"], settings["workers"], tuple(settings["regionWidths"])
    strategy, cohort, fit = settings["strategy"], settings["cohort"], settings["trackingFit"]
    clarity, stability, top_n = settings["clearStrictness"], settings["stability"], settings["topN"]
    saved_relink = normalize_relink(original.get("relink"), legacy="relink" not in original)
    relink, search_missing = settings["relink"], settings["searchMissing"]
    from guvstudio.selection.observation_filter import normalize as normalize_frames

    original["excludedObservations"] = normalize_frames(
        settings.get("excludedObservations", original.get("excludedObservations", {})), project.fields
    )
    full_rescreen = n is None and not preview
    same_strategy, rebuild_scope, reusable = update.same_strategy, update.rebuild_scope, update.reusable
    if update.kind in ("filter", "regions", "split"):
        settings["updatePlan"] = update.describe()
        settings["replayLinks"] = relink != saved_relink
        if settings["replayLinks"]:
            progress(0, 1, "接回证据核对完成 · 所有视野编号相同，复用已保存的实测")
        if full_rescreen:
            from guvstudio.reporting.statistics import normalize_exclusions, normalize_inclusions

            removed = normalize_exclusions(
                settings.get("excludedIds", original.get("excludedIds", {})), project.fields
            )
            old_scope = normalize_cohort(original.get("cohort"), project.fields)
            requested_ids = settings.get("includedIds", original.get("includedIds", {}))
            if cohort != old_scope:
                from guvstudio.reporting.statistics import inclusions_in_window

                added = inclusions_in_window(requested_ids, project.fields, cohort, removed)
            else:
                added = normalize_inclusions(requested_ids, project.fields, old_scope, removed)
            original.update(includedIds=added, excludedIds=removed)
        if (
            update.kind == "filter"
            and region_calibration is None
            and not update.changed
            and not settings["replayLinks"]
            and original.get("stage") in ("trial", "review")
        ):
            # Keep a single authoritative copy when every user choice is identical.
            # Confirmation has a separate, content-addressed publication path.
            from guvstudio.project.manifest import REVIEW, TRIAL

            page = TRIAL if preview else REVIEW
            if (project.root / page).is_file():
                check()
                progress(1, 1, "参数和名单未变，继续使用当前项目")
                return project.root
        return _rescreen(project, settings, progress, check, sources=sources)
    try:
        sources = _attach(project, sources)
    except (FileNotFoundError, ValueError, OSError) as e:
        raise ValueError("这项计算需要原图。请在保存原图的电脑打开项目，或在桌面重新拖入原图。") from e
    scopes_equal, same_window = update.same_cohort, update.same_window
    locator_reports = {}
    old_strategy = normalize_strategy(original.get("strategy"))
    from guvstudio.review.calibration import adjusted_calibration, same_detection

    same_calibration = same_detection(strategy, old_strategy)
    mixed = None
    if full_rescreen:
        from guvstudio.reporting.statistics import normalize_exclusions, normalize_inclusions

        removed = normalize_exclusions(
            settings.get("excludedIds", original.get("excludedIds", {})), project.fields
        )
        added = normalize_inclusions(
            settings.get("includedIds", original.get("includedIds", {})),
            project.fields,
            {"frames": {}},
            removed,
        )
        original.update(includedIds=added, excludedIds=removed)
        if reusable:
            mixed = SavedMeasurements(project, reusable)
    project = replace(project, update_plan=update.describe())
    inputs = dict(zip(dict.fromkeys(f["file"] for f in project.fields), sources, strict=True))
    for f in project.fields:
        check()
        if mixed is None or f["key"] not in mixed.fields:
            progress(0, 1, "正在核对原始定位图 · " + f["label"])
            limit = n if n and cohort["mode"] == "all" and not strategy.get("keyframes") else 0
            _restore_plan(project, f, inputs[f["file"]], check, limit=limit)
        if (
            same_window
            and scopes_equal
            and strategy.get("keyframes") == old_strategy.get("keyframes")
            and f.get("smartLocator")
        ):
            locator_reports[f["key"]] = f["smartLocator"]
    # A full-project review preserves the detector calibration, so replaying a
    # different fit uses the exact candidates displayed in the single-page preview.
    detector_ranges = (
        (original.get("detectorRanges") or project.study["smartAnalysis"]["ranges"])
        if full_rescreen
        else None
    )
    # Old projects retain the observations displayed by their saved fit previews.
    # The explicit raw-image search upgrades the measurements in a new project.
    use_recovery = (
        bracket_enabled(relink)
        or search_missing
        or not same_strategy
        or (preview and n is None)
        or any("localRecovery" in f for f in project.fields)
    )
    field_calibrations = {}
    if (full_rescreen or same_window) and same_calibration:
        for f in project.fields:
            audit = f.get("smartTuning")
            if audit:
                audit = adjusted_calibration(audit, strategy)
                field_calibrations[f["key"]] = (
                    dict(audit, verifyLocator=f["locator"]) if rebuild_scope else audit
                )
    from guvstudio.pipeline.request import ReuseState

    seeds = None
    if n is None and preview:
        seeds = calibration_seeds(
            project.study,
            strategy,
            original.get("detectorRanges") or project.study["smartAnalysis"]["ranges"],
        )
    reuse = ReuseState(
        region_policy=settings["regionPolicy"],
        detector_ranges=detector_ranges,
        calibration_prior=seeds,
        field_calibrations=field_calibrations,
        saved_fields=mixed,
        verified_locators=locator_reports,
        catalog_parent=project,
    )
    return run(
        sources,
        settings["ranges"],
        project.root.parent,
        progress,
        stopped,
        workers=workers,
        clear_only=settings["clearOnly"],
        clear_strictness=clarity,
        tracking_profile=fit,
        region_widths=widths,
        trial_frames=n,
        cohort=cohort,
        strategy=strategy,
        relink=relink,
        top_n=top_n,
        quality=settings["quality"],
        stability=stability,
        local_recovery=use_recovery,
        relink_version=CURRENT_RELINK_VERSION if search_missing else saved_relink_version(project.study),
        reuse=reuse,
        fresh_search=search_missing,
    )
