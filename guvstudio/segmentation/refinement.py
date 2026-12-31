"""Measure native contours, choose common landmarks and compute centers."""

from collections import defaultdict

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE, native_center
from guvstudio.core.runtime import completed_jobs
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.sources import spatial_scale, tracking_channel
from guvstudio.segmentation.boundary import AREA_BOUNDARIES, STRATEGIES, refine_objects
from guvstudio.segmentation.centers import CENTER_METHODS, measure_centers


def refine_and_measure(raw, objects, source, strategy):
    native = max(raw.shape)
    refined = refine_objects(
        raw, objects, native, spatial_scale(source), source.membrane is not None, SIDE, strategy=strategy
    )
    brightfield = getattr(source, "brightfield", None)
    if (strategy == "disk" and not any("freeOutline" in obj for obj in refined)
            and (brightfield is None or brightfield != tracking_channel(source))):
        from guvstudio.segmentation.boundary_retry import recheck_disks

        prior = refined
        refined = recheck_disks(raw, prior, native / SIDE, spatial_scale(source))
        # Like an explicit area override, keep the original fixed-core aperture.
        # The whole contour and membrane zones use the newly measured boundary.
        plan = dict(size=native, width=raw.shape[1], height=raw.shape[0])
        for old, new in zip(prior, refined, strict=True):
            if old is not new:
                new["roi_core_limit"] = core_limit(old, plan)
                new["_before_filled"] = old
    for obj in refined:
        if "centers" not in obj:
            obj["centers"] = measure_centers(obj, native, SIDE)
    return refined


def selected_center(centers, method):
    return dict(
        x=centers[method + "_x"],
        y=centers[method + "_y"],
        method=CENTER_METHODS[method],
        status=centers[method + "_status"],
        residualPx=centers["circle_rmse_px"] if method == "circle" else None,
    )


def refine_frame(source, scene, time, observations, strategy):
    raw = source_io.source_data(source).plane(scene, source.z, time, tracking_channel(source))
    refined = refine_and_measure(raw, observations, source, strategy)
    if strategy == "free_outline":
        from guvstudio.segmentation.free_outline import outer_measurement

        for obj in refined:
            if obj.pop("_check_outer", False):
                obj["_outer"] = outer_measurement(raw, obj, max(raw.shape) / SIDE, spatial_scale(source))
    return refined


def refine_tracks(pool, tracks, plan, cancel, strategy, *, align_boundaries=True, limit=12, on_frame=None):
    by_frame = defaultdict(list)
    mixed = []
    if strategy == "free_outline":
        from guvstudio.segmentation.free_outline import aligned_outlines, needs_alignment
    for track_id, track in enumerate(tracks):
        # A change of detector can move the size measurement between membrane
        # flanks. Test a common landmark using each frame's own pixels.
        check_outer = align_boundaries and strategy == "free_outline" and needs_alignment(track.values())
        if check_outer:
            mixed.append(track)
        for t, observation in track.items():
            if check_outer:
                observation = dict(observation, _check_outer=True)
            by_frame[t].append((track_id, observation))
    if strategy in ("temporal", "profile"):
        from guvstudio.tracking.temporal import profile_outline, stable_outline

        prior = {}
        src = plan["source"]
        for n, (t, pairs) in enumerate(sorted(by_frame.items()), 1):
            cancel()
            raw = source_io.source_data(src).plane(
                plan["scene"], src.z, plan["times"][t], tracking_channel(src)
            )
            for i, obj in pairs:
                previous, state = prior.get(i, (-100, None))
                # Keep edge polarity across longer absences, reset spatial
                # priors to the new detection when the gap exceeds four frames.
                if state is not None and plan["times"][t] - previous > 4:
                    state = (
                        (state[0], None)
                        if strategy == "profile"
                        else (obj["r"] * plan["size"] / SIDE, np.zeros(2), state[2])
                    )
                if strategy == "profile":
                    refined, new_state = profile_outline(
                        raw, obj, plan["size"] / SIDE, spatial_scale(src), src.membrane is not None, state
                    )
                else:
                    refined, new_state = stable_outline(
                        raw, obj, plan["size"] / SIDE, spatial_scale(src), state
                    )
                refined["centers"] = measure_centers(refined, plan["size"], SIDE)
                tracks[i][t] = refined
                if new_state is not None:
                    prior[i] = (plan["times"][t], new_state)
            if on_frame:
                on_frame(n, len(by_frame), plan["times"][t] + 1)
        return

    def jobs():
        for t, pairs in by_frame.items():
            method = plan["outline_methods"][t] if strategy == "auto_select" else strategy
            args = (plan["source"], plan["scene"], plan["times"][t], [obj for _, obj in pairs], method)
            yield (t, [i for i, _ in pairs]), args, {}

    results = completed_jobs(pool, limit, refine_frame, jobs(), cancel)
    for n, ((t, ids), values) in enumerate(results, 1):
        for i, obj in zip(ids, values, strict=True):
            tracks[i][t] = obj
        if on_frame:
            on_frame(n, len(by_frame), plan["times"][t] + 1)
    for track in mixed:
        cancel()
        for obj in aligned_outlines(track.values()):
            obj["centers"] = measure_centers(obj, plan["size"], SIDE)


def area_seed(obj):
    # Keep identity evidence and the location. Geometry and QC for the newly
    # requested landmark must be measured afresh, including after a failed fit.
    seed = dict(obj)
    for key in (
        "centers",
        "edge_valid",
        "edge_status",
        "boundaryRetry",
        "_before_filled",
        "edge_support",
        "measured_outline",
        "outline_landmark",
        "pre_review_d",
        "review_reference",
        "review_scale",
        "review_score",
    ):
        seed.pop(key, None)
    return seed


def apply_area_boundary(pool, tracks, plan, cancel, boundary):
    for track in tracks:
        cancel()
        for t, obj in track.items():
            seed = area_seed(obj)
            seed["roi_core_limit"] = core_limit(obj, plan)
            track[t] = seed
    refine_tracks(pool, tracks, plan, cancel, boundary)


def core_limit(o, plan):
    if "roi_core_limit" in o:
        return o["roi_core_limit"]
    x, y = native_center(o, plan["size"])
    border = min(x, y, plan["width"] - 1 - x, plan["height"] - 1 - y) * SIDE / plan["size"]
    contour = o.get("poly")
    inner = o["r"] if contour is None else cv2.pointPolygonTest(contour, (o["x"], o["y"]), True)
    return min(inner, border)


def area_boundary_label(options):
    return (
        "逐帧优选的定位轮廓"
        if options.area_boundary == "follow"
        and options.cohort_mode == "all_frames"
        and options.segmentation_strategy == "auto_select"
        else STRATEGIES[options.segmentation_strategy]
        if options.area_boundary == "follow"
        else AREA_BOUNDARIES[options.area_boundary]
    )
