"""Link candidates, measure geometry and stream per-frame, per-channel rows."""

import csv
import re
from contextlib import nullcontext
from dataclasses import replace

import numpy as np

from guvstudio.core.geometry import REFERENCE_HEADERS, track_guv_id
from guvstudio.imaging import sources as source_io
from guvstudio.measurement.quantification import (
    AT647_NAME,
    GFP_NAME,
    measurement_rows,
    reference_file,
    reference_slots,
)
from guvstudio.pipeline.request import Execution
from guvstudio.reporting.tables import channel_count_rows, count_row
from guvstudio.segmentation.refinement import apply_area_boundary, refine_tracks
from guvstudio.tracking.sequences import track_field


def track_and_refine(job: Execution, item, label, pool, field_options, detected):
    req = job.request
    progress, cancel = job.progress, job.cancel
    timer, workers = job.timer, job.workers
    timer.begin("跨帧追踪", item["key"])
    progress(job.done, job.total, f"跨帧追踪与定量 · {label}")
    if job.is_open:
        item["outline_methods"] = [(f.get("selection") or {}).get("effective_outline") for f in detected]
        if req.compare or req.review or "localRecovery" in item:
            for fr in detected:
                for j, o in enumerate(fr["objects"]):
                    o["_review_index"] = j

    def tracking_frame(stage, ordinal, count, source_frame):
        if stage == "双向核对漂移轨迹":
            timer.begin(stage, item["key"])
        suffix = "" if source_frame is None else f" · 原始第 {source_frame} 帧"
        progress(ordinal, count, f"{stage} · {label}" + suffix)

    if req.review and not req.live:
        from guvstudio.tracking.motion_samples import prepare

        timer.begin("测量相邻帧运动", item["key"])
        prepare(
            detected,
            item,
            pool,
            workers,
            cancel,
            lambda n, count, t: tracking_frame("相邻帧运动", n, count, t),
        )
        timer.begin("跨帧追踪", item["key"])
        progress(0, len(detected), f"跨帧编号 · {label}")
    elif req.review:
        item["_motion_cache"] = {}
    if job.is_open and (req.strategy or {}).get("drift_tracking"):
        item["_drift_tracking"] = True
    tracks, initial, candidates = track_field(
        detected,
        item,
        field_options,
        cancel,
        lambda: progress(job.done, job.total, f"整段原图连续追踪 · {label}"),
        tracking_frame,
    )
    if job.is_open:
        if (req.review and not req.live and field_options.candidate_mode != "free_outline"
                and getattr(item["source"], "brightfield", None) != item.get("locator")):
            from guvstudio.tracking.rim_conflict import mark_seeds

            mark_seeds(tracks, item, cancel)
        # Preserve the selection measurement before fitting the area boundary.
        item["detected_diameters"] = {
            track_guv_id(item, i): {t: float(o["d"]) for t, o in tr.items()} for i, tr in enumerate(tracks)
        }
    recovered_counts = [sum("sequence_evidence" in obs for obs in tr.values()) for tr in tracks]
    tracking_summary = dict(
        enabled=field_options.sequence_tracking and not job.is_open,
        added=sum(recovered_counts),
        idsRecovered=sum(n > 0 for n in recovered_counts),
        located=sum(len(tr) for tr in tracks),
        possible=None if job.is_open else len(tracks) * len(detected),
    )
    timer.begin("原图轮廓测量", item["key"])
    progress(0, len(detected), f"原图轮廓测量 · {label}")
    refine_tracks(
        pool,
        tracks,
        item,
        cancel,
        field_options.segmentation_strategy,
        align_boundaries=field_options.area_boundary == "follow",
        limit=workers * 2,
        on_frame=lambda n, count, t: progress(n, count, f"原图轮廓测量 · {label} · 原始第 {t} 帧"),
    )
    if field_options.auto_review and field_options.segmentation_strategy == "best_circle":
        from guvstudio.segmentation.circle_size import audit_circle_sequence

        audit_circle_sequence(tracks, item, cancel)
    if job.preflight_capture is not None:
        job.preflight_capture(item, detected, tracks)
    if field_options.area_boundary not in ("follow", field_options.segmentation_strategy):
        progress(job.done, job.total, f"按所选边界测量面积 · {label}")
        apply_area_boundary(pool, tracks, item, cancel, field_options.area_boundary)
    landmark = field_options.area_boundary
    if landmark == "follow":
        landmark = field_options.segmentation_strategy
    if (landmark == "disk" and field_options.candidate_mode != "free_outline"
            and "localRecovery" in item and len(detected) >= 3
            and item.get("relinkSettings", {}).get("enabled")):
        from guvstudio.segmentation.boundary_retry import retry_missing

        progress(job.done, job.total, f"复查缺失的外缘尺寸 · {label}")
        retry_missing(pool, tracks, item, cancel, max(1, workers * 2))
    if field_options.auto_review:
        from guvstudio.tracking.auto_review import review

        timer.begin("自动复核", item["key"])
        progress(job.done, job.total, f"自动复核丢失与尺寸变化 · {label}")
        job.review_rows.extend(review(tracks, initial, candidates, detected, item, field_options, cancel))
    return tracks, tracking_summary, tracking_frame


def measure_frames(job: Execution, item, label, pool, field_options, detected, tracks, writer, multi_writer):
    req = job.request
    progress, cancel = job.progress, job.cancel
    timer, workers = job.timer, job.workers
    stage = job.stage
    source = item["source"]
    timer.begin("尺寸与荧光定量", item["key"])
    frames = []
    dataset_meta = source_io.source_data(source)
    item["shape_quality"] = job.is_open and (not req.live or req.preview.plan is not None)
    names = dataset_meta.channel_names
    legacy = (
        source.pixel_um
        and getattr(dataset_meta, "relative", True)
        and any(
            re.search(GFP_NAME, names[c], re.I) or re.search(AT647_NAME, names[c], re.I)
            for c in item["channels"]
        )
    )
    csv_path = reference_file(stage / "results", item) if legacy and not req.live else None
    slots = reference_slots(tracks, item, field_options) if legacy and not job.is_open else []
    policy = req.reuse.region_policy
    gap_results = None
    if req.review and not req.live and policy and any(policy.values()):
        from guvstudio.measurement.region_policy import prepare

        progress(0, len(detected), f"确定膜区取样范围 · {label}")
        widths = prepare(item, dataset_meta, tracks, detected[0], policy, field_options.region_widths)
        field_options = replace(field_options, region_widths=widths)
        if policy["adaptive"]:
            gap_results = {}
    with csv_path.open("x", encoding="utf-8", newline="") if csv_path else nullcontext() as reference_handle:
        reference_writer = csv.writer(reference_handle) if reference_handle else None
        if reference_writer:
            reference_writer.writerow(REFERENCE_HEADERS)
        measurements = measurement_rows(
            detected,
            tracks,
            item,
            replace(field_options, workers=workers),
            cancel,
            (reference_writer, slots),
            pool=pool if req.review and job.is_open else None,
            gap_results=gap_results,
        )
        if not req.live:
            progress(0, len(detected), f"逐帧定量 · {label}")
        for t, (rows, channel_rows, bg) in enumerate(measurements):
            objects = [o for o, _ in rows if o is not None]
            if not req.live:
                writer.writerows(values for _, values in rows)
                multi_writer.writerows(channel_rows)
            enrolled = len(objects) if job.is_open else len(tracks)

            source_time = item["times"][t]
            frame = dict(
                minute=item["minutes"][t],
                sourceFrame=source_time + 1,
                bg=bg[source.egfp],
                objects=objects,
                candidates=len(detected[t]["objects"]),
                images=[c for c in item["images"] if item["availability"][t][c] is None],
            )
            if getattr(dataset_meta, "kind", None) == "图片序列":
                frame["sourceFile"] = dataset_meta.files[source_time].name
            if detected[t].get("outsideCohort"):
                frame["neighbourOutlines"] = [
                    np.asarray(o["poly"], dtype="float32").ravel().tolist()
                    for o in detected[t]["outsideCohort"]
                ]
            if gap_results:
                frame["regionGaps"] = dict(gap_results)
            frames.append(frame)
            # Only the legacy analysis writes aggregate summaries at this stage.
            job.measured += sum(o[5] is not None for o in objects)
            if not job.options.smart_analysis and not req.live:
                job.channel_summaries.extend(channel_count_rows(item, t, channel_rows, enrolled))
                target = (
                    None
                    if job.is_open
                    else len(tracks)
                    if field_options.enroll_all
                    else field_options.samples
                )
                job.summaries.append(count_row(item, t, objects, target, enrolled))
            if not req.live:
                progress(t + 1, len(detected), f"逐帧定量 · {label} · 原始第 {source_time + 1} 帧")
    return frames, csv_path, slots
