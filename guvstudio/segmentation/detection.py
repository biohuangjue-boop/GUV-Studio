"""Build the full per-frame candidate pool independently of review filters."""

from dataclasses import replace

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.core.models import Options
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.display import displayed, resize_plane
from guvstudio.imaging.sources import spatial_scale, spatial_unit, tracking_channel
from guvstudio.segmentation.boundary import STRATEGIES
from guvstudio.segmentation.segment import CANDIDATE_MODES, detect, detect_diameter_pools
from guvstudio.tracking.enrollment import enrolled_indices


def objects_for_diameters(layer, shape, scale, options, membrane, floors):
    h, w = shape
    image = layer[:h, :w] if options.candidate_mode == "edge_circle" else layer
    lowest = min(floors)

    def interior(objects):
        return [
            o
            for o in objects
            if o["poly"].min() >= 1 and o["poly"][:, 0].max() < w - 2 and o["poly"][:, 1].max() < h - 2
        ]

    if len(floors) == 1:
        objects = detect(
            [image],
            scale,
            lowest,
            options.sensitivity,
            membrane=membrane,
            candidate_mode=options.candidate_mode,
        )
        return {lowest: interior(objects)}
    pools = detect_diameter_pools(
        [image], scale, floors, options.sensitivity, membrane=membrane, candidate_mode=options.candidate_mode
    )
    broad = interior(pools[lowest])
    return {f: broad if objects is pools[lowest] else interior(objects) for f, objects in pools.items()}


def objects_for(layer, shape, scale, options, membrane):
    return objects_for_diameters(layer, shape, scale, options, membrane, (options.diameter,))[
        options.diameter
    ]


def detect_resolved(raw, source, options, cancel):
    if options.candidate_mode == "free_outline":
        from guvstudio.segmentation.free_outline import detect as detect_outline

        return detect_outline(
            raw,
            SIDE,
            spatial_scale(source),
            options.sensitivity,
            options.detection_policy,
            cancel,
            minimum_diameter=options.diameter,
        )[0]
    layer, shape, native = resize_plane(raw)
    base = (
        replace(options, candidate_mode=options.multiscale_base)
        if options.candidate_mode == "multiscale"
        else options
    )
    objects = objects_for(
        layer, shape, spatial_scale(source) * native / SIDE, base, source.membrane is not None
    )
    if options.candidate_mode == "multiscale":
        from guvstudio.segmentation.multiscale import extend_candidates

        objects, _ = extend_candidates(raw, objects, SIDE, spatial_scale(source), options, cancel)
    return objects


def expanded_size_pool(raw, source, options, objects, cancel):
    from guvstudio.selection.diameter_preview import combine_pools

    cancel()
    small = detect_resolved(raw, source, replace(options, diameter=0.1), cancel)
    return combine_pools(objects, small)


def candidate_pool(raw, source, options, cancel):
    if options.size_filter:
        from guvstudio.selection.diameter_preview import BASE_DIAMETER

        options = replace(options, diameter=BASE_DIAMETER)
    report = {"candidate": None, "outline": None}
    if options.candidate_mode == "free_outline":
        from guvstudio.segmentation.free_outline import detect as detect_outline

        objects, regions = detect_outline(
            raw,
            SIDE,
            spatial_scale(source),
            options.sensitivity,
            options.detection_policy,
            cancel,
            minimum_diameter=0.0 if options.size_filter else options.diameter,
        )
        if options.segmentation_strategy in ("auto", "auto_select"):
            options = replace(options, segmentation_strategy="free_outline")
        return options, objects, {**report, "contactRegions": regions}
    pinned_multiscale = (
        (options.smart_analysis or options.pin_multiscale_base)
        and options.candidate_mode == "multiscale"
        and options.multiscale_base is not None
    )
    if options.candidate_mode in ("auto_select", "multiscale") and not pinned_multiscale:
        from guvstudio.segmentation.auto_strategy import choose_candidate_mode

        # A previous fixed-sample target can anchor old numbers, but must not
        # change which objects are detected in independent full-field frames.
        scoring = (
            replace(options, samples=Options.samples) if options.cohort_mode == "all_frames" else options
        )
        mode, report["candidate"], objects = choose_candidate_mode(raw, source, scoring, cancel)
        if options.candidate_mode == "multiscale":
            from time import perf_counter

            from guvstudio.segmentation.multiscale import extend_candidates

            started = perf_counter()
            options = replace(options, multiscale_base=mode)
            objects, counts = extend_candidates(raw, objects, SIDE, spatial_scale(source), options, cancel)
            seconds = perf_counter() - started
            details = report["candidate"]
            details["multiscale"] = dict(**counts, seconds=round(seconds, 4))
            details["total_seconds"] = round(details["total_seconds"] + seconds, 4)
            details["reason"] += (
                f" 多尺度找球保留基准候选 {counts['base']} 个；原图核对后，"
                f"细尺度补入 {counts['fine']} 个，粗尺度补入 {counts['coarse']} 个。"
            )
        else:
            options = replace(options, candidate_mode=mode)
        if options.size_filter:
            objects = expanded_size_pool(raw, source, options, objects, cancel)
    elif options.size_filter:
        from guvstudio.segmentation.multiscale import extend_diameter_pools
        from guvstudio.selection.diameter_preview import combine_pools

        cancel()
        layer, shape, native = resize_plane(raw)
        unit = spatial_scale(source)
        base = replace(options, candidate_mode=options.multiscale_base) if pinned_multiscale else options
        pools = objects_for_diameters(
            layer, shape, unit * native / SIDE, base, source.membrane is not None, (BASE_DIAMETER, 0.1)
        )
        if pinned_multiscale:
            pools = extend_diameter_pools(raw, pools, SIDE, unit, options, cancel)
        objects = combine_pools(pools[BASE_DIAMETER], pools[0.1])
    else:
        objects = detect_resolved(raw, source, options, cancel)
    return options, objects, report


def eligible_pool(objects, options):
    if options.size_filter:
        from guvstudio.selection.diameter_preview import filter_candidates

        return filter_candidates(objects, options.diameter_min, options.diameter_max)
    return objects


def resolve_seed(raw, source, options, cancel, pool_builder=None):
    """Resolve choices for a reference frame or an independently analyzed open frame."""
    options, pool, report = (pool_builder or candidate_pool)(raw, source, options, cancel)
    objects = eligible_pool(pool, options)
    if options.segmentation_strategy == "auto_select":
        from guvstudio.segmentation.outline_selection import choose_outline

        cohort = (
            objects
            if options.cohort_mode == "all_frames"
            else [objects[i] for i in enrolled_indices(objects, options)[0]]
        )
        method, report["outline"] = choose_outline(raw, cohort, source, cancel)
        options = replace(options, segmentation_strategy=method)
    for kind, labels in (("candidate", CANDIDATE_MODES), ("outline", STRATEGIES)):
        decision = report[kind]
        if decision:
            decision["selected_label"] = labels[decision["selected"]]
            if "multiscale" in decision:
                decision["selected_label"] = "多尺度找球（基准" + decision["selected_label"] + "）"
            for key, metrics in decision["modes"].items():
                metrics["label"] = labels[key]
    return options, objects, report


def target_frame_candidates(source, options, scene, source_time, cancel=lambda: None):
    data = source_io.source_data(source)
    scene = data.scenes[0] if scene is None else scene
    options = replace(options, size_filter=True)
    locator = tracking_channel(source)
    raw = data.plane(scene, source.z, source_time, locator)
    if options.cohort_mode == "all_frames" or source_time == options.start_frame - 1:
        _, objects, _ = candidate_pool(raw, source, options, cancel)
    else:
        seedraw = data.plane(scene, source.z, options.start_frame - 1, locator)
        resolved, _, _ = candidate_pool(seedraw, source, options, cancel)
        objects = detect_resolved(raw, source, resolved, cancel)
        objects = expanded_size_pool(raw, source, resolved, objects, cancel)
    return raw, objects, spatial_unit(source)


def extract_frame(
    source,
    scene,
    time,
    ordinal,
    folder,
    bounds,
    options,
    seed_objects=None,
    cancel=lambda: None,
    pool_builder=None,
    archive=False,
    prior_frame=None,
):
    data = source_io.source_data(source)
    locator = tracking_channel(source)
    raw_locator = data.plane(scene, source.z, time, locator) if locator in bounds else None
    objects = []
    frame_report = None
    chosen = options
    provenance = {}
    if archive:
        from guvstudio.project.candidate_catalog import raw_digest

        digest = raw_digest(raw_locator)
        provenance = dict(rawDigest=digest, fromCatalog=prior_frame is not None and prior_frame[0] == digest)
    if raw_locator is not None:
        layer, shape, native = resize_plane(raw_locator)
        if provenance.get("fromCatalog"):
            objects, frame_report = prior_frame[1:]
        elif seed_objects is not None:
            objects = seed_objects
        elif options.cohort_mode == "all_frames":
            chosen, objects, frame_report = resolve_seed(raw_locator, source, options, cancel, pool_builder)
            frame_report["effective_candidate"] = chosen.candidate_mode
            frame_report["base"] = chosen.multiscale_base
            frame_report["effective_outline"] = chosen.segmentation_strategy
        else:
            objects = detect_resolved(raw_locator, source, options, cancel)
            if options.size_filter:
                objects = expanded_size_pool(raw_locator, source, options, objects, cancel)
        if (
            options.smart_analysis
            and options.cohort_mode == "all_frames"
            and options.candidate_mode != "free_outline"
            and (options.detection_policy != "quantity" or not provenance.get("fromCatalog"))
        ):
            from guvstudio.segmentation.contact_search import inspect

            objects, regions = inspect(raw_locator, objects, SIDE, spatial_scale(source), chosen, cancel)
            if regions:
                frame_report = frame_report or {}
                frame_report["contactRegions"] = regions
    for channel, limit in bounds.items() if folder is not None else ():
        image = layer if channel == locator else resize_plane(data.plane(scene, source.z, time, channel))[0]
        ok, encoded = cv2.imencode(".webp", displayed(image, limit), [cv2.IMWRITE_WEBP_QUALITY, 76])
        if not ok:
            raise IOError("无法保存视野预览")
        (folder / f"{ordinal + 1:02}_c{channel}.webp").write_bytes(encoded.tobytes())
    if raw_locator is None:
        return ordinal, dict(objects=objects, reg=None, exterior=None, **provenance)
    reg = cv2.resize(layer, (488, 488), interpolation=cv2.INTER_AREA)
    reg = np.uint8(np.clip(46 * np.log1p(cv2.GaussianBlur(reg, (0, 0), 0.9) / 22), 0, 255))
    excluded = np.zeros((SIDE, SIDE), "uint8")
    for obj in objects:
        cv2.fillPoly(excluded, [np.round(obj["poly"]).astype("int32")], 1)
    excluded = cv2.dilate(excluded, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13)))
    step = 4
    h, w = raw_locator.shape
    yi = np.rint((np.arange(0, h, step) + 0.5) * SIDE / native - 0.5).astype(int).clip(0, SIDE - 1)
    xi = np.rint((np.arange(0, w, step) + 0.5) * SIDE / native - 0.5).astype(int).clip(0, SIDE - 1)
    exterior = excluded[np.ix_(yi, xi)] == 0
    return ordinal, dict(objects=objects, reg=reg, exterior=exterior, selection=frame_report, **provenance)
