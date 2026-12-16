"""Detect or replay full-frame candidates and optionally supplement short gaps."""

from guvstudio.core.runtime import completed_jobs
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.display import preview_bounds
from guvstudio.imaging.planning import channel_availability
from guvstudio.pipeline.request import Execution
from guvstudio.segmentation.detection import extract_frame


def extract_before_start(source, scene, raw_t, ordinal, folder, bounds, options, cached):
    """Record a real full-frame observation without assigning an identity before the anchor."""
    return extract_frame(
        source, scene, raw_t, ordinal, folder, bounds, options, archive=True, prior_frame=cached
    )


def detect_field(job: Execution, item, label, pool, field_options, seed_objects):
    req = job.request
    progress, cancel = job.progress, job.cancel
    workers = job.workers
    source = item["source"]
    timer, catalog, stage = job.timer, job.catalog, job.stage
    seed = item["seed_index"]
    version = None
    timer.begin("检测与预览图", item["key"])
    bounds = preview_bounds(item)
    folder = stage / "frames" / item["key"]
    folder.mkdir(parents=True)
    preview_args = {"cancel": cancel, "pool_builder": req.preview.candidate_pool} if req.live else {}
    prior = None
    if catalog:
        version, prior = catalog.start(job.project_name, item, field_options)
    if prior:
        progress(job.done, job.total, "读取候选库并核对定位原图 · " + label)
    if catalog and not job.options.frame_limit and item.get("beforeStart"):
        early = item["beforeStart"]
        _, availability = channel_availability(
            source_io.source_data(source), item["scene"], source, early, [item["locator"]], item["locator"]
        )
        from guvstudio.core.runtime import ordered_frames

        def earlier_jobs():
            for index, raw_t in enumerate(early):
                bounds0 = {item["locator"]: None} if availability[index][item["locator"]] is None else {}
                cached = catalog.load_frame(prior, raw_t + 1) if prior else None
                yield raw_t, (source, item["scene"], raw_t, 0, None, bounds0, field_options, cached)

        from itertools import batched

        earlier = ordered_frames(pool, workers, extract_before_start, earlier_jobs(), cancel)
        for group in batched(earlier, workers):
            times = [t for t, _ in group]
            catalog.snapshot(
                version, dict(item, times=times), [data[1] for _, data in group], cancel, before_start=True
            )
            progress(job.done, job.total, f"起始帧之前的候选入库 · {label} · 原始第 {times[-1] + 1} 帧")

    def extraction_jobs():
        for i, t in enumerate(item["times"]):
            args = (
                source,
                item["scene"],
                t,
                i,
                folder,
                {c: limit for c, limit in bounds.items() if item["availability"][i][c] is None},
                field_options,
                seed_objects if i == seed else None,
            )
            yield (
                i,
                args,
                dict(
                    archive=bool(catalog),
                    prior_frame=catalog.load_frame(prior, t + 1) if prior else None,
                    **preview_args,
                ),
            )

    detected = [None] * len(item["times"])
    for _, (i, detected_frame) in completed_jobs(pool, workers * 2, extract_frame, extraction_jobs(), cancel):
        detected[i] = detected_frame
        job.done += 1
        step = "复用初检候选" if detected_frame.get("fromCatalog") else "检测"
        progress(job.done, job.total, f"{step} · {label} · 原始第 {item['times'][i] + 1} 帧")
    recover_candidates(job, item, label, pool, field_options, detected, prior)
    if catalog:
        timer.begin("保存候选", item["key"])
        catalog.snapshot(version, item, detected, cancel)
    return detected, version


def recover_candidates(job: Execution, item, label, pool, field_options, detected, prior):
    req = job.request
    progress, cancel = job.progress, job.cancel
    workers = job.workers
    timer, catalog = job.timer, job.catalog
    if job.is_open and req.local_recovery and field_options.local_tracking:
        timer.begin("原图局部补找", item["key"])
        local = (
            catalog.restore_local(prior, detected, item["times"], require_position=req.review)
            if prior and not req.fresh_search and all(fr.get("fromCatalog") for fr in detected)
            else None
        )
        if local is not None:
            item["localRecovery"] = local
        else:
            from guvstudio.tracking.open_recovery import add_candidates

            add_candidates(
                detected,
                item,
                cancel,
                lambda frame: progress(job.done, job.total, f"原图局部补找 · {label} · 原始第 {frame} 帧"),
                pool=pool if req.review else None,
                workers=workers,
                position_progress=(
                    lambda frame: progress(
                        job.done, job.total, f"按已知位置补找 · {label} · 原始第 {frame} 帧"
                    )
                )
                if req.review
                else None,
            )
    elif (
        req.review
        and job.is_open
        and field_options.candidate_mode == "free_outline"
        and req.reuse.catalog_parent
    ):
        # This pass is opt-in. Preserve its evidence across changes to
        # measurement or tracking, without re-running it on a new field.
        from guvstudio.tracking.outline_recovery import VERSION as OUTLINE_RECOVERY
        from guvstudio.tracking.outline_recovery import recover

        old_field = next((f for f in req.reuse.catalog_parent.fields if f["key"] == item["key"]), {})
        recovering = (old_field.get("localRecovery") or {}).get("outlineSearch") == OUTLINE_RECOVERY
        if req.fresh_search or recovering:
            timer.begin("原图轮廓补检", item["key"])
            reuse = (
                prior
                and recovering
                and not req.fresh_search
                and all(fr.get("fromCatalog") for fr in detected)
            )
            saved = (
                catalog.restore_local(prior, detected, item["times"], outline_version=OUTLINE_RECOVERY)
                if reuse
                else None
            )
            if saved and saved.get("outlineSearch") == OUTLINE_RECOVERY:
                item["localRecovery"] = saved
            else:
                recover(
                    detected,
                    item,
                    field_options,
                    pool,
                    workers,
                    cancel,
                    lambda frame: progress(
                        job.done, job.total, f"原图轮廓补检 · {label} · 原始第 {frame} 帧"
                    ),
                )
