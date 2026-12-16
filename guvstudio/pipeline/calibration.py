"""Resolve one field from a verified trial, last calibration or new representative images."""

from dataclasses import replace

from guvstudio.imaging import sources as source_io
from guvstudio.imaging.sources import spatial_unit, tracking_channel
from guvstudio.pipeline.request import Execution
from guvstudio.segmentation.detection import resolve_seed


def configure_field(job: Execution, item, label, pool):
    req = job.request
    options = job.options
    progress, cancel = job.progress, job.cancel
    workers = job.workers
    source = item["source"]
    field_options = options
    seed_objects = None
    report = {"candidate": None, "outline": None}
    seed = item["seed_index"]
    if options.smart_analysis:
        from guvstudio.pipeline.smart_tuning import tune_field

        low, high = (req.reuse.detector_ranges or req.selection.ranges)[spatial_unit(source)]
        if item.get("bracketRecoveryEnabled"):
            item["bracketSizeRange"] = [low, high]
            item["bracketProgress"] = lambda frame: progress(
                job.done, job.total, f"双端原图补测 · {label} · 原始第 {frame} 帧"
            )

        def tuning_progress(message):
            progress(job.done, job.total, f"智能校准 · {label} · {message}")

        tuning_progress("核对本视野的代表帧和校准设置")
        tuning_options = replace(
            options, diameter_min=low, diameter_max=high, workers=workers if req.review else options.workers
        )
        key = (
            item["file"],
            item["locator"],
            item["width"],
            item["height"],
            source.pixel_um,
            source.membrane is not None,
        )
        saved = (req.reuse.field_calibrations or {}).get(item["key"])
        if saved and "verifyLocator" in saved:
            from guvstudio.pipeline.smart_tuning import _representative

            available = [
                t for t, row in zip(item["times"], item["availability"]) if row[item["locator"]] is None
            ]
            samples = (req.strategy or {}).get("keyframes") or [t + 1 for t in _representative(available)]
            same_inputs = (
                saved["verifyLocator"] == item["locator"]
                and saved["representative_frames"] == samples
                and all(t - 1 in available for t in samples)
                and saved.get("reuse", {}).get("decision") != "reused"
                and [saved["diameter_min"], saved["diameter_max"]] == [low, high]
                and saved["has_membrane_channel"] == (source.membrane is not None)
            )
            saved = {k: v for k, v in saved.items() if k != "verifyLocator"} if same_inputs else None
        if saved:
            # The parent images have already been verified. Keep the exact
            # detections when rebuilding a reviewed project with a new fit.
            allowed = {
                "candidate_mode",
                "multiscale_base",
                "sensitivity",
                "segmentation_strategy",
                "area_boundary",
                "center_method",
                "core",
                "smart_bridge",
            }
            tuned = replace(tuning_options, **{k: v for k, v in saved["selected"].items() if k in allowed})
            audit = dict(saved, replaySource=item["key"])
            tuning_progress("采用已复核的本视野参数")
        else:
            origin, prior = job.calibration_bank.get(key, (None, None))
            if prior is not None:
                prior = dict(prior, _same_field=prior.get("calibration_field") == item["key"])
            tuned, audit = tune_field(
                item,
                tuning_options,
                cancel,
                progress=tuning_progress,
                strategy=req.strategy,
                prior=prior,
                pool=pool if req.review and req.reuse.reuse_calibration else None,
                cache_exact=req.review and req.reuse.reuse_calibration,
            )
            reuse = audit.get("reuse", {})
            audit["calibration_field"] = item["key"]
            if origin:
                reuse["source"] = origin
            if reuse.get("decision") == "reused" and not audit.get("exactCache"):
                tuning_progress("核查通过，沿用" + origin + "的参数")
            if job.reuse_across_fields and reuse.get("decision") != "reused":
                if audit.get("empty") or audit.get("no_edge_evidence"):
                    job.calibration_bank.pop(key, None)
                else:
                    job.calibration_bank[key] = (item["label"], audit)
        # The requested range selects/calibrates the sample. Size
        # changes must not break a trajectory at either bound.
        field_options = replace(
            tuned,
            diameter_min=0.0,
            diameter_max=0.0,
            detection_policy=(req.strategy or {}).get("detection_policy", "balanced"),
        )
        if field_options.candidate_mode == "free_outline":
            field_options = replace(field_options, local_tracking=False)
        field_options.validate()
        item["smartTuning"] = audit
        item["smartSizeRange"] = list(req.selection.ranges[spatial_unit(source)])
    if not job.is_open and (
        options.size_filter
        or options.candidate_mode in ("auto_select", "multiscale")
        or options.segmentation_strategy == "auto_select"
    ):
        t0 = item["times"][seed]
        progress(job.done, job.total, f"入组帧自动优选 · {label} · 原始第 {t0 + 1} 帧")
        raw = source_io.source_data(source).plane(item["scene"], source.z, t0, tracking_channel(source))
        field_options, seed_objects, report = resolve_seed(
            raw, source, options, cancel, req.preview.candidate_pool
        )
        del raw
        cancel()

    return field_options, seed_objects, report
