"""Build portable, measured per-frame alternatives for a full-field tracking review."""

import hashlib
import json
import math
import shutil
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import fields, replace
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from guvstudio.core import geometry, models
from guvstudio.imaging import sources as source_io
from guvstudio.measurement import quantification
from guvstudio.pipeline.smart_tuning import tune_field
from guvstudio.project import staging
from guvstudio.project.originals import _attach, _restore_plan
from guvstudio.project.registry import remember_sources
from guvstudio.segmentation import detection, refinement
from guvstudio.segmentation import segment as segmentation_modes
from guvstudio.selection.postselection import load_project
from guvstudio.tracking.open_tracking import _distinct, open_tracks
from guvstudio.tracking.tracking_profiles import TRACKING_PROFILES, recommend_profile

PROFILES = ("legacy", "conservative", "adaptive")


def save_manifest(stage, fields_, *, project_id=None, preview_only=False):
    d = stage / "data"
    d.mkdir(exist_ok=True)
    with (d / "review_variants.js").open("w", encoding="utf8") as out:
        out.write("window.GUV_REVIEW_VARIANTS=")
        json.dump(
            dict(
                version=2,
                engine="1.21",
                quantificationVersion=1,
                projectId=project_id or uuid.uuid4().hex,
                previewOnly=preview_only,
                fields=fields_,
            ),
            out,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        out.write(";\n")


def _prior_variants(root, *, allow_preview=False):
    file = root / "data/review_variants.js"
    if not file.is_file():
        return {}
    text = file.read_text("utf-8-sig").strip()
    prefix = "window.GUV_REVIEW_VARIANTS="
    if not text.startswith(prefix):
        return {}
    saved = json.loads(text[len(prefix) :].rstrip(";"))
    if saved.get("previewOnly") and not allow_preview:
        raise ValueError("请在原完整项目中执行全量重算，前三帧小试仅供比较。")
    return saved.get("fields", {}) if saved.get("quantificationVersion") == 1 else {}


def _valid_custom(custom):
    if custom is None:
        return None
    if not isinstance(custom, dict):
        raise ValueError("自选方案需包含检测和追踪参数")
    smart = custom.get("smart", False)
    mode = custom.get("candidate_mode", "auto_select" if smart else "edge_circle")
    outline = custom.get("segmentation_strategy", "auto_select" if smart else "disk")
    profile = custom.get("tracking_profile", "recommended")
    if type(smart) is not bool or profile not in TRACKING_PROFILES:
        raise ValueError("自选智能开关或追踪档位无效")
    if mode not in segmentation_modes.CANDIDATE_MODES or (not smart and mode == "auto_select"):
        raise ValueError("请指定有效的找球方法")
    if outline not in ("auto_select", "auto", "disk", "rim", "edge_circle", "best_circle") or (
        not smart and outline == "auto_select"
    ):
        raise ValueError("请指定有效的逐帧轮廓方法")
    sensitivity = float(custom.get("sensitivity", 1.0))
    if not 0.65 <= sensitivity <= 1.5:
        raise ValueError("灵敏度或推荐灵敏度倍数的范围为 0.65–1.50")
    return dict(
        smart=smart,
        candidate_mode=mode,
        segmentation_strategy=outline,
        sensitivity=sensitivity,
        tracking_profile=profile,
    )


def _collect(pool, times, job, cancel):
    futures = {}
    data = [None] * len(times)
    try:
        for t, raw_time in enumerate(times):
            cancel()
            fn, args = job(t, raw_time)
            futures[pool.submit(fn, *args)] = t
        for future in as_completed(futures):
            cancel()
            data[futures[future]] = future.result()
    finally:
        for future in futures:
            future.cancel()
    return data


def _variant_size(obj, outline, measured, scale):
    # The independent contour can be valid while the requested fit failed.
    # In that case it may be drawn but cannot replace the fitted size.
    if outline == "best_circle":
        if not obj["edge_status"].startswith("原图"):
            return None, None
        return round(obj["d"], 5), round(obj["area"], 5)
    if measured is None:
        return None, None
    area = cv2.contourArea(np.asarray(measured, dtype=np.float32)) * scale**2
    return round(2 * math.sqrt(area / math.pi), 5), round(area, 5)


def _geometry(source, scene, raw_time, objects, outline, core, channels, availability, exterior):
    if not objects:
        return []
    from guvstudio.selection.shape_quality import assess_frame

    data = source_io.source_data(source)
    loc = source_io.tracking_channel(source)
    raw = data.plane(scene, source.z, raw_time, loc)
    native = max(raw.shape)
    plan = dict(size=native, width=raw.shape[1], height=raw.shape[0])
    scale = source_io.spatial_scale(source) * native / geometry.SIDE
    refined = refinement.refine_and_measure(raw, objects, source, outline)
    marks = assess_frame(
        raw, refined, native, source_io.spatial_scale(source),
        membrane_locator=getattr(source, "membrane", None) == loc,
        inspect_crossings=getattr(source, "brightfield", None) != loc and getattr(outline, "candidate_mode", None) != "free_outline",
    )
    rows = []
    radii = [max(0.0, core * refinement.core_limit(o, plan)) for o in refined]
    apertures = [quantification.roi_aperture(o, r, plan) for o, r in zip(refined, radii, strict=True)]
    signals = [{} for _ in refined]
    for channel in channels:
        status = availability[channel]
        plane = (
            None if status else (raw if channel == loc else data.plane(scene, source.z, raw_time, channel))
        )
        background = None
        if plane is not None and exterior is not None:
            outside = plane[::4, ::4][exterior]
            if outside.size and outside.size >= 0.015 * exterior.size:
                background = float(np.percentile(outside, 20))
        for values, aperture in zip(signals, apertures, strict=True):
            values[str(channel)] = quantification.read_intensity(plane, aperture, background, None, status)
    for seed, o, mark, r, values in zip(objects, refined, marks, radii, signals, strict=True):
        x, y = geometry.native_center(o, native)
        direct = o["edge_status"].startswith("原图")
        measured = o.get("poly") if direct else o.get("measured_outline")
        diameter, area = _variant_size(o, outline, measured, scale)
        exact = dict(
            area=area,
            diameter=diameter,
            landmark=o["edge_status"] if direct or outline == "best_circle" else o.get("outline_landmark"),
            quality=mark,
            signals=values,
            roiRadius=round(r * scale, 5),
            roiMode="observation_core",
        )
        poly = measured if measured is not None else o.get("poly")
        if poly is not None:
            # Display vertices only. The decision and diameter use the full contour.
            poly = np.asarray(poly).reshape(-1, 2)
            poly = poly[:: max(1, math.ceil(len(poly) / 36))].astype(float).round(2).ravel().tolist()
        rows.append([round(x, 4), round(y, 4), float(seed["d"]), mark["keep"], poly, exact])
    return rows


def _settings(options, plan, report, smart):
    return dict(
        candidate_mode=options.candidate_mode,
        sensitivity=round(options.sensitivity, 5),
        area_boundary=options.area_boundary,
        center_method=options.center_method,
        core=options.core,
        segmentation_strategy=options.segmentation_strategy,
        locator=source_io.source_data(plan["source"]).channel_names[plan["locator"]],
        tracking_profile=report["selected"],
        tracking_parameters=report.get("parameters", {}),
        tracking_reason=report.get("recommendationReason", report.get("reason", "")),
        tracking_evidence=report.get("evidence", {}),
        recommended_profile=report.get("recommended"),
        smart=smart,
        smart_bridge=options.smart_bridge and (smart or options.tracking_profile != "legacy"),
        relink=plan.get("relinkSettings", {"enabled": False}),
    )


def build_field(field, plan, options, pool, cancel, progress, cached=None, custom=None, prior=None):
    custom = _valid_custom(custom)
    times = plan["times"]
    source = plan["source"]
    smart_base = "smartTuning" in field
    if (
        prior
        and prior.get("recommended")
        and (custom is None or any(v.get("settings", {}).get("custom") == custom for v in prior["variants"]))
    ):
        return prior
    low, high = field.get("smartSizeRange", (0, 0))
    base = replace(
        options,
        cohort_mode="all_frames",
        enroll_all=True,
        size_filter=True,
        diameter_min=0.0,
        diameter_max=0.0,
        area_boundary="follow",
        pin_multiscale_base=True,
    )
    automatic_mother = smart_base and not field["smartTuning"].get("manual_overrides")
    if automatic_mother:
        selected = field["smartTuning"]["selected"]
        tuned = replace(base, **selected, smart_analysis=True)
    else:
        progress("原图校准智能检测")
        tuned, _ = tune_field(
            plan, replace(base, smart_analysis=True, diameter_min=low, diameter_max=high), cancel
        )
        tuned = replace(tuned, diameter_min=0.0, diameter_max=0.0)
    manual = replace(
        base,
        smart_analysis=False,
        candidate_mode="edge_circle",
        multiscale_base=None,
        sensitivity=1.0,
        segmentation_strategy="disk",
    )
    mother_report = field.get("trackingProfile") or dict(
        selected="legacy", recommended=None, reason="母项目使用原有追踪设置。"
    )
    actual = field["smartTuning"]["selected"] if smart_base else {}
    mother_opts = replace(
        base,
        **{
            **actual,
            "candidate_mode": field["candidateMode"],
            "segmentation_strategy": field["outlineMethod"],
            "area_boundary": field.get("areaBoundary", options.area_boundary),
            "tracking_profile": mother_report["selected"],
        },
    )
    variants = [
        dict(
            key="baseline",
            label="母项目原结果",
            smart=smart_base,
            profile=mother_report["selected"],
            settings=_settings(mother_opts, plan, mother_report, smart_base),
            description="原项目已保存的检测、编号及形态判定。",
        )
    ]
    groups = [("smart", True, tuned), ("manual", False, manual)]
    recommended = None
    if prior and prior.get("recommended"):
        variants = list(prior["variants"])
        groups = []
        recommended = prior["recommended"]
    if custom:
        chosen = tuned if custom["smart"] else manual
        mode = custom["candidate_mode"]
        strategy = custom["segmentation_strategy"]
        candidate = chosen.candidate_mode if mode == "auto_select" else mode
        chosen = replace(
            chosen,
            candidate_mode=candidate,
            multiscale_base=(chosen.multiscale_base or "edge_circle") if candidate == "multiscale" else None,
            segmentation_strategy=chosen.segmentation_strategy if strategy == "auto_select" else strategy,
            sensitivity=float(
                np.clip(
                    chosen.sensitivity * custom["sensitivity"] if custom["smart"] else custom["sensitivity"],
                    0.65,
                    1.5,
                )
            ),
        )
        groups.append(("custom", custom["smart"], chosen))
    for prefix, smart, chosen in groups:
        cancel()
        progress(("自选" if prefix == "custom" else "智能" if smart else "固定") + "检测与逐帧复核")
        sharing = cached is not None and automatic_mother and prefix == "smart"
        if sharing:
            detected, order = cached
        else:

            def job(t, raw_time):
                limits = {plan["locator"]: (0, 1)} if plan["availability"][t][plan["locator"]] is None else {}
                return detection.extract_frame, (source, plan["scene"], raw_time, t, None, limits, chosen)

            detected = [fr for _, fr in _collect(pool, times, job, cancel)]
            order = [_distinct(fr["objects"])[0] for fr in detected]
        for fr in detected:
            for j, o in enumerate(fr["objects"]):
                o["_review_index"] = j
        geometry_key = None

        def geometry_job(t, raw_time):
            fr = detected[t]
            obs = [fr["objects"][j] for j in order[t]]
            outline = (fr.get("selection") or {}).get("effective_outline") or chosen.segmentation_strategy
            return _geometry, (
                source,
                plan["scene"],
                raw_time,
                obs,
                outline,
                chosen.core,
                plan["channels"],
                plan["availability"][t],
                fr["exterior"],
            )

        geometry = _collect(pool, times, geometry_job, cancel)
        suggestion = recommend_profile(detected, plan, "recommended", cancel)
        profiles = (custom["tracking_profile"],) if prefix == "custom" else PROFILES
        for profile in profiles:
            cancel()
            selected = suggestion["selected"] if profile == "recommended" else profile
            use = replace(chosen, tracking_profile=profile)
            run_plan = dict(plan)
            progress(f"{prefix} · {TRACKING_PROFILES[profile]} · 跨帧关联")
            tracks = open_tracks(detected, run_plan, use, cancel)
            assigned = [{} for _ in times]
            for tr, ident in zip(tracks, run_plan["open_identity"], strict=True):
                guv = geometry.fixed_guv_id(field["key"], ident["number"])
                for t, o in tr.items():
                    assigned[t][o["_review_index"]] = [guv, bool(ident["provisional"])]
            frames = []
            for t, raw_time in enumerate(times):
                if set(assigned[t]) != set(order[t]):
                    raise ValueError("逐帧观测与追踪编号不一致，无法发布对比包")
                pairs = [assigned[t][j] for j in order[t]]
                fr = dict(sourceFrame=raw_time + 1)
                if geometry_key:
                    fr["assignments"] = pairs
                else:
                    fr["objects"] = [
                        [id_, x, y, d, keep, unc, poly, exact]
                        for (id_, unc), (x, y, d, keep, poly, exact) in zip(pairs, geometry[t], strict=True)
                    ]
                frames.append(fr)
            key = prefix + "_" + selected
            if prefix == "custom":
                key += "_" + hashlib.sha256(json.dumps(custom, sort_keys=True).encode()).hexdigest()[:10]
            decision = dict(
                run_plan["tracking_profile_report"],
                recommended=suggestion["selected"],
                recommendationReason=suggestion["reason"],
                evidence=suggestion["evidence"],
            )
            label = (
                ("自选参数" if prefix == "custom" else "智能检测" if smart else "固定检测")
                + " · "
                + TRACKING_PROFILES[selected]
            )
            entry = dict(
                key=key,
                label=label,
                smart=smart,
                profile=selected,
                settings=_settings(use, plan, decision, smart),
                description="逐帧使用定位原图，按所示参数检测并关联。",
                frames=frames,
            )
            if prefix == "custom":
                entry["settings"]["custom"] = custom
            if geometry_key:
                entry["geometryKey"] = geometry_key
            else:
                geometry_key = key
            variants.append(entry)
            if prefix == "smart" and selected == suggestion["selected"]:
                recommended = key
    return dict(variants=variants, recommended=recommended)


def build_for_project(
    path, sources, destination, progress=lambda *args: None, stopped=lambda: False, custom=None
):
    return _build_project(path, sources, destination, progress, stopped, custom, preview=False)


def build_preview_for_project(
    path, sources, destination, progress=lambda *args: None, stopped=lambda: False, custom=None
):
    return _build_project(path, sources, destination, progress, stopped, custom, preview=True)


def _build_project(path, sources, destination, progress, stopped, custom, *, preview):
    custom = _valid_custom(custom)
    src_path = Path(path)
    if src_path.is_file() and src_path.suffix.lower() == ".html":
        src_path = src_path.parent
    project = load_project(src_path)
    if project.study.get("previewOnly"):
        raise ValueError("请选择完整母项目，前三帧小试只能查看。")
    inputs = _attach(project, sources)
    destination = Path(destination).resolve()
    if destination.is_relative_to(project.root.resolve()):
        raise ValueError("请选择母项目以外的输出目录，以便独立保存对比结果")

    def cancel():
        if stopped():
            raise models.Cancelled("已取消任务")

    opts = models.Options(
        **{f.name: project.parameters[f.name] for f in fields(models.Options) if f.name in project.parameters}
    )
    source_keys = list(dict.fromkeys(f["file"] for f in project.fields))
    if len(source_keys) != len(inputs):
        raise ValueError("原图输入与已保存的视野清单不一致")
    lookup = dict(zip(source_keys, inputs))
    total = len(project.fields)
    out = {}
    prior = {} if preview else _prior_variants(project.root)
    for_pool = []
    for f in project.fields:
        cancel()
        progress(0, total, "核对母项目与原始定位图 · " + f["label"])
        for_pool.append(_restore_plan(project, f, lookup[f["file"]], cancel, limit=3 if preview else 0))
    chosen_fields = [dict(f, frames=f["frames"][:3]) for f in project.fields] if preview else project.fields
    from guvstudio.core.runtime import analysis_pool_size
    from guvstudio.core.workers import analysis_pool

    workers = min(opts.workers, max(len(plan["times"]) for plan in for_pool))
    workers = analysis_pool_size(workers, for_pool)
    with analysis_pool(workers, cancel, ProcessPoolExecutor, for_pool) as pool:
        for i, (f, plan) in enumerate(zip(chosen_fields, for_pool, strict=True)):
            out[f["key"]] = build_field(
                f,
                plan,
                opts,
                pool,
                cancel,
                lambda m: progress(i, total, f["label"] + " · " + m),
                custom=custom,
                prior=prior.get(f["key"]),
            )
    cancel()
    destination.mkdir(parents=True, exist_ok=True)
    tag = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    final = destination / (("GUV前三帧小试_" if preview else "GUV调参复核_") + tag)
    with staging.staged_directory(final, cancel) as stage:
        progress(total, total, "保存离线参数、逐帧结果与原图预览")

        def copy(src, dst):
            cancel()
            return shutil.copy2(src, dst)

        from guvstudio.project.offline import PART_DIR, prepare_offline
        from guvstudio.project.templates import VIEWER as templates

        if preview:
            (stage / "data").mkdir(parents=True)
            for name in ["参数与追踪复核.html", "track_compare.css", "track_compare.js", "ranking_rule.js", "reliable_tracks.js"]:
                copy(templates / name, stage / name)
            (stage / "index.html").write_text(
                '<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=参数与追踪复核.html"><a href="参数与追踪复核.html">打开前三帧小试</a>',
                "utf8",
            )
            study = dict(project.study, fields=chosen_fields, figures=[], previewOnly=True)
            (stage / "data/study.js").write_text(
                "window.GUV_STUDY="
                + json.dumps(study, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                + ";\n",
                "utf8",
            )
            for f in chosen_fields:
                folder = Path("frames") / f["key"]
                (stage / folder).mkdir(parents=True)
                for n, fr in enumerate(f["frames"], 1):
                    for c in fr["images"]:
                        name = f"{n:02}_c{c}.webp"
                        copy(project.root / folder / name, stage / folder / name)
        else:
            from guvstudio.project.files import copy_project

            copy_project(project.root, stage, cancel, skip={PART_DIR})
            shutil.copytree(templates, stage, dirs_exist_ok=True, copy_function=copy)
        prepare_offline(stage, cancel)
        smart_report = stage / "智能分析结果.html"
        if smart_report.is_file():
            html = smart_report.read_text("utf8")
            if 'href="参数与追踪复核.html"' not in html:
                smart_report.write_text(
                    html.replace("<nav>", '<nav><a href="参数与追踪复核.html">对比参数与逐帧追踪</a>', 1),
                    "utf8",
                )
        save_manifest(stage, out, project_id=final.name, preview_only=preview)
    remember_sources(project.study["study"], inputs)
    return final
