"""Publish a self-contained confirmed copy from saved per-object observations."""

import hashlib
import json
import shutil

from guvstudio.measurement.size import SIZE_SELECTION
from guvstudio.pipeline.smart import write_landing
from guvstudio.project.files import copy_for_review
from guvstudio.project.staging import staged_directory
from guvstudio.project.study import write_study
from guvstudio.reporting import size_events, track_summary
from guvstudio.reporting.statistics import (
    FILES,
    FRAME_COUNTS,
    inclusions_in_window,
    normalize_exclusions,
    normalize_inclusions,
    write_results,
)
from guvstudio.reporting.tables import write_open_tables
from guvstudio.review.settings import review_filters
from guvstudio.selection.best_tracks import AUDIT_NAME, METHOD
from guvstudio.selection.clear_rules import saved as saved_clarity
from guvstudio.selection.cohort import normalize as normalize_cohort
from guvstudio.selection.observation_filter import normalize as normalize_frames
from guvstudio.selection.postselection import load_project
from guvstudio.selection.track_control import saved_stability


def _report_complete(
    root, study_id, excluded=None, included=None, *, require_group=False, events=None, masks=None, shape_mode="basic"
):
    directory = root / "正式统计"
    try:
        report = json.loads((directory / "统计设置.json").read_text("utf-8-sig"))
        names = ["index.html", *FILES.values()]
        names.extend(report.get("selectedReferenceCsv", []))
        if report.get("excludedObservations", {}) != (masks or {}):
            return False
        if report.get("observationCountVersion"):
            names.append(FRAME_COUNTS)
        if require_group:
            if report.get("shapeMode", "basic") != shape_mode:
                return False
            if shape_mode != "off":
                names.extend(("入选逐球形状.csv", "入选逐帧形状汇总.csv", "入选按编号形状.csv"))
            if shape_mode == "cluster":
                from guvstudio.reporting.shape_analysis import FILES as SHAPE_FILES
                from guvstudio.reporting.shape_analysis import VERSION

                if report.get("clusterVersion") != VERSION:
                    return False
                names.extend(SHAPE_FILES)
            if report.get("morphologyVersion") != 1:
                return False
            names.extend(
                (
                    "形状与变化.html",
                    "编号留存.csv",
                    "锁定编号明细.csv",
                    "同号荧光配对.csv",
                    "采集与读数检查.csv",
                )
            )
            if report.get("eventDetection") != events:
                return False
            if events:
                names.append(size_events.FILE)
            if report.get("groupSummaryVersion") != (2 if report.get("regionFluorescence") else 1):
                return False
            if report.get("trackSummaryVersion") != track_summary.VERSION:
                return False
            names.extend(("入选组逐帧汇总.csv", "入选组趋势.html", track_summary.PAGE, track_summary.CHANNELS))
        if report.get("topN") is not None:
            names.append(AUDIT_NAME)
        figures = report.get("figures")
        if report.get("study") != study_id or not isinstance(figures, list) or not figures:
            return False
        if report.get("excludedIds", {}) != (excluded or {}):
            return False
        if report.get("includedIds", {}) != (included or {}):
            return False
        for name in [*names, *figures]:
            path = (directory / name).resolve()
            if not path.is_relative_to(directory.resolve()) or not path.is_file() or not path.stat().st_size:
                return False
        return True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _matches(root, source, excluded, included, events, selection, masks, shape_mode):
    if not root.is_dir():
        return False
    try:
        study = load_project(root).study
        config = study.get("simpleAnalysis") or {}
        return (
            study.get("study") == source["study"]
            and _complete_acquisition(study)
            and config.get("stage") == "confirmed"
            and study["smartAnalysis"].get("selection") == SIZE_SELECTION
            and config.get("confirmedFrom") == source
            and config.get("groupSummaryVersion") == _group_version(study)
            and config.get("trackSummaryVersion") == track_summary.VERSION
            and (config.get("topN") is None or config.get("rankingVersion") == METHOD["version"])
            and config.get("excludedIds", {}) == excluded
            and config.get("excludedObservations", {}) == masks
            and config.get("reviewSelection") == selection
            and config.get("includedIds", {}) == included
            and config.get("shapeMode", "basic") == shape_mode
            and config.get("eventDetection") == events
            and _report_complete(
                root, source["study"], excluded, included, require_group=True, events=events, masks=masks, shape_mode=shape_mode
            )
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _group_version(study):
    return 2 if any(f.get("regionFluorescence") for f in study["fields"]) else 1


def _complete_acquisition(study):
    full = study.get("fullProject") or {}
    return not study.get("previewOnly") and full.get("allFrames") is True and full.get("allScenes") is True


def prepare_selection(study, selection, excluded_ids, included_ids, excluded_observations, check):
    """One selection contract for both confirmation and corrected measurements."""
    from guvstudio.selection.quality import from_config

    opts = study["simpleAnalysis"]
    opts["quality"] = from_config(opts)
    opts["qualityVersion"] = METHOD["version"]
    original_cohort = normalize_cohort(opts.get("cohort"), study["fields"])
    old_links = opts.get("relink")
    if selection is not None:
        selection = review_filters(selection)
        chosen = normalize_cohort(selection["cohort"], study["fields"])
        if "forward" in (chosen["mode"], original_cohort["mode"]) and chosen != original_cohort:
            raise ValueError("重新从原图建号需要在高级设置中应用。")
        if "relink" in selection and selection["relink"] != old_links:
            from guvstudio.review.plan import same_associations

            links = selection["relink"]
            for field in study["fields"]:
                check()
                if not same_associations(field, old_links, links):
                    raise ValueError("接回结果或补测范围有变化，请先更新涉及的视野。")
            opts["relink"] = links
        smart = study["smartAnalysis"]
        if any(f["spatialUnit"] not in selection["ranges"] for f in study["fields"]):
            raise ValueError("请为每种图像单位指定直径范围。")
        opts.setdefault("detectorRanges", smart["ranges"])
        opts.update(
            cohort=chosen,
            topN=selection["topN"],
            quality=selection.get("quality", opts.get("quality")),
            stability=selection["stability"],
            clearStrictness=selection["clearStrictness"],
        )
        smart.update(
            ranges=selection["ranges"],
            clearOnly=selection["clearOnly"],
            clearStrictness=selection["clearStrictness"],
        )
        study["fields"] = [dict(f, smartSizeRange=smart["ranges"][f["spatialUnit"]]) for f in study["fields"]]
        selection = dict(selection, cohort=chosen)
    if opts.get("topN") is not None:
        opts["rankingVersion"] = METHOD["version"]
    else:
        opts.pop("rankingVersion", None)
    previous_masks = opts.get("excludedObservations", {})
    masks = normalize_frames(
        previous_masks if excluded_observations is None else excluded_observations, study["fields"]
    )
    saved = normalize_exclusions(opts.get("excludedIds", {}), study["fields"])
    excluded = saved if excluded_ids is None else normalize_exclusions(excluded_ids, study["fields"])
    cohort = normalize_cohort(opts.get("cohort"), study["fields"])
    prior = normalize_inclusions(opts.get("includedIds", {}), study["fields"], original_cohort, saved)
    requested = prior if included_ids is None else included_ids
    if selection and cohort != original_cohort:
        included = inclusions_in_window(requested, study["fields"], cohort, excluded)
    else:
        included = normalize_inclusions(requested, study["fields"], cohort, excluded)
    return selection, old_links, previous_masks, masks, saved, excluded, cohort, prior, included


def write_official(stage, study, progress, check, prior_exclusions):
    study["simpleAnalysis"]["trackSummaryVersion"] = track_summary.VERSION
    progress(0, 1, "正在准备正式统计表")
    roster = {}
    write_results(
        stage,
        stage / "正式统计",
        clear_only=study["smartAnalysis"]["clearOnly"],
        study=study,
        progress=progress,
        cancel=check,
        prior_exclusions=prior_exclusions,
        sheet_roster=roster,
    )
    # Archive the selection next to the same immutable measurements. This
    # preserves the decision even if a later app changes its ranking rules.
    study["confirmedRoster"] = {"version": 1, "fields": roster}


def confirm(
    project,
    progress,
    check,
    *,
    excluded_ids=None,
    included_ids=None,
    excluded_observations=None,
    event_detection=None,
    shape_mode=None,
    selection=None,
):
    events = size_events.settings(event_detection)
    study = dict(
        project.study,
        simpleAnalysis=dict(project.study["simpleAnalysis"]),
        smartAnalysis=dict(project.study["smartAnalysis"]),
    )
    opts = study["simpleAnalysis"]
    saved_mode = opts.get("shapeMode", "basic")
    if shape_mode is None:
        shape_mode = saved_mode
    if shape_mode not in ("off", "basic", "cluster"):
        raise ValueError("无法识别形状统计设置")
    opts["shapeMode"] = shape_mode
    if study.get("previewOnly") or opts.get("stage") == "trial":
        raise ValueError("试跑只包含部分帧。请先运行全段，再从完整复核页确认统计。")
    state = opts.get("stage")
    if state not in (None, "review", "confirmed"):
        raise ValueError("无法识别此项目的复核阶段")
    selection, old_links, previous_masks, masks, saved, excluded, cohort, prior, included = prepare_selection(
        study, selection, excluded_ids, included_ids, excluded_observations, check
    )
    if (
        selection is None
        and state in (None, "confirmed")
        and study["smartAnalysis"].get("selection") == SIZE_SELECTION
        and opts.get("groupSummaryVersion") == _group_version(study)
        and opts.get("trackSummaryVersion") == track_summary.VERSION
        and saved == excluded
        and prior == included
        and masks == previous_masks
        and saved_mode == shape_mode
        and opts.get("eventDetection") == events
        and _report_complete(
            project.root, study["study"], saved, prior, require_group=True, events=events, masks=masks, shape_mode=shape_mode
        )
    ):
        return project.root
    if not _complete_acquisition(study):
        raise ValueError("请先完成全部帧和视野的分析，再从全段复核页确认。")
    if state == "confirmed":
        if not _report_complete(project.root, study["study"], saved, prior, masks=previous_masks):
            raise ValueError("此确认副本的统计文件不完整，请从原全段草稿重新确认。")
    source_path = project.root / "data/study.js"
    with source_path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    source = dict(study=study["study"], sha256=digest)
    from guvstudio.library import experiment

    source_record = experiment.load(project.root)
    record_version = source_record["version"] if source_record else None
    name = project.root.name
    if state == "confirmed" and "_已确认" in name:
        name = name.rsplit("_已确认", 1)[0]
    suffix = ""
    if (record_version or opts.get("topN") is not None or masks or excluded or included
            or state == "confirmed" or events or selection or shape_mode != "basic"):
        identity = [digest, excluded, included, _group_version(study), {"tracks": track_summary.VERSION}]
        if opts.get("topN") is not None:
            identity.append({"rankingVersion": METHOD["version"]})
        if record_version:
            identity.append({"experimentVersion": record_version})
        if shape_mode != "basic":
            identity.append({"shapeMode": shape_mode})
        if shape_mode == "cluster":
            from guvstudio.reporting.shape_analysis import VERSION

            identity.append({"clusterVersion": VERSION})
        if masks:
            identity.append({"excludedObservations": masks})
        if selection:
            identity.append(selection)
        if events:
            identity.append(events)
        signature = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf8")
        suffix = "_" + hashlib.sha256(signature).hexdigest()[:12]
    final = project.root.with_name(name + "_已确认" + suffix)

    def equivalent(path):
        return (_matches(path, source, excluded, included, events, selection, masks, shape_mode)
                and experiment.load(path) == source_record)

    if final.exists():
        if equivalent(final):
            return final
        final = final.with_name(final.name + "_" + digest[:12])
    if final.exists():
        if equivalent(final):
            return final
        raise FileExistsError(
            "确认目录已存在且内容与本草稿不符，原目录已保留。请将草稿复制到其他位置后确认。"
        )

    with staged_directory(final, check, accept_existing=equivalent) as stage:
        progress(0, 1, "正在保存本次确认的完整项目副本")
        copy_for_review(project, stage, check)
        if experiment.load(stage) != source_record:
            raise ValueError("确认期间实验记录已修改，请核对后再次确认。")
        opts.update(
            version=max(3, opts.get("version", 0)),
            stage="confirmed",
            confirmedFrom=source,
            excludedIds=excluded,
            includedIds=included,
            excludedObservations=masks,
            groupSummaryVersion=_group_version(study),
            trackSummaryVersion=track_summary.VERSION,
        )
        if selection:
            opts["reviewSelection"] = selection
        else:
            opts.pop("reviewSelection", None)
        if events:
            opts["eventDetection"] = events
        else:
            opts.pop("eventDetection", None)
        smart = study["smartAnalysis"]
        opts["stability"] = saved_stability(study)
        opts["clearStrictness"] = smart["clearStrictness"] = saved_clarity(study)
        smart["awaitingConfirmation"] = False
        smart["selection"] = SIZE_SELECTION
        if selection:
            from guvstudio.reporting.smart_report import write_track_summary

            write_track_summary(stage, study, check)
            if opts.get("relink") != old_links:
                from copy import deepcopy

                from guvstudio.review.reuse import update_links
                from guvstudio.selection.relink_settings import write_audit

                for field in study["fields"]:
                    for name in ("relinkAudit", "simpleFits"):
                        if name in field:
                            field[name] = deepcopy(field[name])
                    update_links(field, opts["relink"])
                write_audit(stage, study["fields"], opts["relink"])
        from guvstudio.project.manifest import read_manifest, write_manifest

        config = read_manifest(stage)
        if selection:
            for row, field in zip(config.get("cohorts", []), study["fields"]):
                row["requested_size_range"] = field["smartSizeRange"]
            if "shape_quality" in config:
                config["shape_quality"].update(
                    strict_initial_export=smart["clearOnly"], clearStrictness=smart["clearStrictness"]
                )
        config["shape_mode"] = shape_mode
        write_manifest(stage, study, config)
        log_path = stage / "智能分析记录.json"
        if log_path.is_file():
            log = json.loads(log_path.read_text("utf-8-sig"))
            log.update(
                shapeMode=shape_mode,
                stage="confirmed",
                awaitingConfirmation=False,
                confirmedFrom=source,
                clearStrictness=smart["clearStrictness"],
                stability=opts["stability"],
                excludedIds=excluded,
                includedIds=included,
                excludedObservations=masks,
                groupSummaryVersion=_group_version(study),
                trackSummaryVersion=track_summary.VERSION,
            )
            if selection:
                log.update(selection, cohort=cohort)
                if "relink" in selection:
                    from guvstudio.selection.track_control import relink_level

                    log["trackingStrength"] = relink_level(opts["relink"])
            if events:
                log["eventDetection"] = events
            else:
                log.pop("eventDetection", None)
            log_path.write_text(json.dumps(log, ensure_ascii=False, indent=2, allow_nan=False), "utf8")
        from guvstudio.reporting.shape_report import refresh_shapes

        refresh_shapes(stage, study["fields"], check)
        write_open_tables(stage, study["fields"])
        write_official(stage, study, progress, check, excluded if selection else saved)
        write_study(stage / "data/study.js", study, check)
        if opts.get("topN") is not None:
            shutil.copy2(stage / "正式统计" / AUDIT_NAME, stage / "results" / AUDIT_NAME)
        elif selection:
            (stage / "results" / AUDIT_NAME).unlink(missing_ok=True)
        write_landing(stage, "confirmed")
        progress(0, 1, "正在保存已确认的统计结果")
    return final
