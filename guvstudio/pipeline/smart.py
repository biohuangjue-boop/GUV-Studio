"""Single-pass smart analysis and optional bounded tuning run."""

import shutil
from dataclasses import replace

from guvstudio.core import models
from guvstudio.pipeline import runner
from guvstudio.tracking.open_tracking import open_tracks
from guvstudio.tracking.track_relink import CURRENT_RELINK_VERSION


def saved_relink_version(study):
    value = (study.get("simpleAnalysis") or {}).get("relinkVersion")
    if value is None:
        value = next((f["relinkAudit"]["version"] for f in study["fields"] if f.get("relinkAudit")), 2)
    if type(value) is not int or value not in (1, 2, 3, 4, 5):
        raise ValueError("当前程序无法复现此项目使用的断轨接回版本")
    return value


def calibration_seeds(study, strategy, ranges):
    """Trial candidates scoped to a verified source, spatial sampling and locator."""
    def calibration_options(settings):
        return {k: v for k, v in (settings or {}).items() if k not in ("drift_tracking", "split_detection")}

    if not study.get("previewOnly") or calibration_options(
        study["simpleAnalysis"].get("strategy")
    ) != calibration_options(strategy):
        return {}
    seeds = {}
    for field in study["fields"]:
        audit = field.get("smartTuning") or {}
        unit = field["spatialUnit"]
        if (
            not audit.get("selected")
            or unit not in ranges
            or list(ranges[unit]) != [audit.get("diameter_min"), audit.get("diameter_max")]
        ):
            continue
        key = (
            field["file"],
            field["locator"],
            field["width"],
            field["height"],
            field.get("pixelUm"),
            audit.get("has_membrane_channel"),
        )
        seeds[key] = (f"试跑 {field['label']}", dict(audit, calibration_field=field["key"]))
    return seeds


def run(
    sources,
    ranges,
    destination,
    progress=lambda *args: None,
    stopped=lambda: False,
    *,
    workers=models.Options.workers,
    clear_only=True,
    clear_strictness="standard",
    tracking_profile="recommended",
    trial_frames=None,
    strategy=None,
    cohort=None,
    relink=None,
    top_n=None,
    quality=None,
    stability="balanced",
    region_widths=None,
    reuse=None,
    trial_project=None,
    relink_version=CURRENT_RELINK_VERSION,
    local_recovery=True,
    fresh_search=False,
):
    from guvstudio.pipeline.request import ReuseState, RunRequest, Selection

    reuse = reuse or ReuseState()
    from guvstudio.pipeline.smart_overrides import normalize as normalize_strategy
    from guvstudio.selection.best_tracks import validate_limit
    from guvstudio.selection.cohort import normalize as normalize_cohort
    from guvstudio.selection.quality import normalize as quality_profile
    from guvstudio.selection.track_control import validate_stability

    if tracking_profile not in ("recommended", "conservative", "adaptive", "legacy"):
        raise ValueError("请选择已有的追踪匹配方案")
    if trial_frames is not None and (type(trial_frames) is not int or not 3 <= trial_frames <= 10):
        raise ValueError("试跑帧数须为 3 至 10 的整数")
    if not isinstance(ranges, dict):
        raise ValueError("请按图像尺寸单位填写直径范围")
    if reuse.detector_ranges is None:
        parent = reuse.catalog_parent or trial_project
        saved = (parent.study.get("simpleAnalysis") or {}).get("detectorRanges") if parent else None
        reuse = replace(reuse, detector_ranges={unit: (saved or {}).get(unit, [0.0, 0.0]) for unit in ranges})
    if trial_project is not None and trial_frames is None:
        seeds = calibration_seeds(trial_project.study, strategy, reuse.detector_ranges)
        if seeds:
            from guvstudio.project.originals import _attach, _restore_plan

            def check():
                if stopped():
                    raise models.Cancelled("已取消任务")

            try:
                attached = _attach(trial_project, sources)
                if list(sources) == attached:
                    for field in trial_project.fields:
                        check()
                        progress(0, 1, "核对试跑原图 · " + field["label"])
                        _restore_plan(trial_project, field, attached[int(field["file"]) - 1], check)
                    reuse = replace(
                        reuse, calibration_prior=seeds, catalog_parent=reuse.catalog_parent or trial_project
                    )
            except (OSError, ValueError):
                progress(0, 1, "试跑来源有变化，将按当前数据校准")
    selection = Selection(
        cohort=normalize_cohort(cohort), top_n=validate_limit(top_n), stability=validate_stability(stability),
        quality=quality_profile(quality),
    )
    request = RunRequest(
        mode="review",
        selection=selection,
        reuse=reuse,
        strategy=normalize_strategy(strategy),
        relink=relink,
        relink_version=relink_version,
        local_recovery=local_recovery,
        fresh_search=fresh_search,
    )
    return runner.run_smart(
        sources,
        ranges,
        destination,
        progress,
        stopped,
        workers=workers,
        clear_only=clear_only,
        clear_strictness=clear_strictness,
        tracking_profile=tracking_profile,
        region_widths=region_widths,
        trial_frames=trial_frames,
        request=request,
    )


def review_fits(plan, options, detected, order, cancel, *, on_fit=None, on_frame=None):
    """Re-associate existing observations. Record only alternate IDs and ambiguity flags."""
    report = plan["tracking_profile_report"]
    current = report["selected"]
    recommended = report.get("recommended") or current
    fits = dict(current=current, recommended=recommended, profiles={}, relinkAudits={})
    names = [n for n in dict.fromkeys((recommended, "conservative", "adaptive", "legacy")) if n != current]
    if on_fit:
        on_fit(0, len(names))
    for n, name in enumerate(names, 1):
        cancel()
        alternate = dict(plan)
        extra = {}
        if on_frame:

            def notify(step, done, total, frame):
                on_frame(f"{step} · 备选方案 {n}/{len(names)}", done, total, frame)

            extra["on_frame"] = notify
        tracks = open_tracks(detected, alternate, replace(options, tracking_profile=name), cancel, **extra)
        by_frame = [{} for _ in detected]
        for hits, identity in zip(tracks, alternate["open_identity"], strict=True):
            value = identity["number"] * (-1 if identity["provisional"] else 1)
            for t, obj in hits.items():
                by_frame[t][obj["_review_index"]] = value
        if any(set(indices) != set(assigned) for indices, assigned in zip(order, by_frame, strict=True)):
            raise ValueError("复核方案与原始逐帧观测不一致")
        fits["profiles"][name] = [
            [assigned[j] for j in indices] for indices, assigned in zip(order, by_frame, strict=True)
        ]
        if "relinkAudit" in alternate:
            from guvstudio.tracking.track_relink import finalize_indices

            finalize_indices(alternate["relinkAudit"], order, plan["times"])
            fits["relinkAudits"][name] = alternate["relinkAudit"]
        if on_fit:
            on_fit(n, len(names))
    return fits


def finish(stage, study, progress, cancel):
    """Open the saved measurements for review before producing group statistics."""
    (stage / "index.html").rename(stage / "单球原图与轨迹.html")
    write_landing(stage, study["simpleAnalysis"]["stage"])


def write_landing(stage, state):
    target, label = {
        "trial": ("GUV预览.html", "试跑画面"),
        "review": ("单球原图与轨迹.html", "追踪复核"),
        "confirmed": ("正式统计/index.html", "已确认统计"),
    }[state]
    # Legacy annotations and reports use index.html?guv=... to open a track.
    landing = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>GUV 分析结果</title>
<script>location.replace(location.search?"单球原图与轨迹.html"+location.search+location.hash:"{target}");</script>
<a href="{target}">打开{label}</a></html>'''
    (stage / "index.html").write_text(landing, "utf8")
    shutil.copyfile(stage / "index.html", stage / "智能分析结果.html")
