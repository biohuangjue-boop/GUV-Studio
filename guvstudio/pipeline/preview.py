"""Build previews and comparisons for the desktop interface."""

import cv2
import numpy as np
from PIL import Image

from guvstudio.core.geometry import SIDE
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.display import displayed, resize_plane
from guvstudio.imaging.sources import tracking_channel
from guvstudio.segmentation.boundary import AREA_BOUNDARIES, STRATEGIES
from guvstudio.segmentation.detection import resolve_seed
from guvstudio.segmentation.refinement import area_seed, refine_and_measure, selected_center
from guvstudio.tracking.enrollment import enrolled_indices


def _prepare_preview(source, options, scene):
    from guvstudio.records.submission import require_sources

    require_sources([source])
    options.validate()
    data = source_io.source_data(source)
    scene = data.scenes[0] if scene is None else scene
    t = (
        options.start_frame - 1
        if options.cohort_mode != "all_frames"
        else data.times(scene, source.z, tracking_channel(source))[0]
    )
    raw = data.plane(scene, source.z, t, tracking_channel(source))
    layer, shape, native = resize_plane(raw)
    selected, objects, report = resolve_seed(raw, source, options, lambda: None)
    h, w = shape
    pixels = displayed(layer[:h, :w], np.percentile(raw[::8, ::8], [2, 99.6]))
    return raw, pixels, objects, data.scene_name(scene), t + 1, selected, report


def preview_candidates(source, options, scene):
    return _prepare_preview(source, options, scene)[:5]


def draw_preview(raw, pixels, objects, source, strategy, center_method):
    img = cv2.cvtColor(pixels, cv2.COLOR_GRAY2RGB)
    sizes = centers = 0
    for item in refine_and_measure(raw, objects, source, strategy):
        valid = item["edge_status"].startswith("原图")
        sizes += valid
        color = (58, 236, 230) if valid else (255, 146, 61)
        poly = item.get("poly")
        if poly is not None:
            cv2.polylines(img, [np.rint(poly * 16).astype("int32")], True, color, 1, cv2.LINE_AA, 4)
        center = selected_center(item["centers"], center_method)
        if strategy == "best_circle" and valid:
            c = item["centers"]
            factor = SIDE / max(raw.shape)
            pt = (np.array([c["circle_x"], c["circle_y"]]) + 0.5) * factor - 0.5
            cv2.circle(
                img,
                tuple(np.rint(pt * 16).astype(int)),
                round(c["circle_radius_px"] * factor * 16),
                (230, 98, 255),
                1,
                cv2.LINE_AA,
                4,
            )
        if center["x"] is not None:
            point = (np.array([center["x"], center["y"]]) + 0.5) * SIDE / max(raw.shape) - 0.5
            cv2.drawMarker(
                img, tuple(np.rint(point).astype(int)), (255, 230, 55), cv2.MARKER_CROSS, 7, 1, cv2.LINE_AA
            )
            centers += 1
    return dict(image=Image.fromarray(img), sizes=sizes, centers=centers)


def compare_previews(source, options, scene=None):
    raw, pixels, candidates, label, frame, options, report = _prepare_preview(source, options, scene)
    indices = (
        range(len(candidates))
        if options.cohort_mode == "all_frames"
        else enrolled_indices(candidates, options)[0]
    )
    cohort = [candidates[i] for i in indices]
    views = {
        s: draw_preview(raw, pixels, cohort, source, s, options.center_method)
        for s in STRATEGIES
        if s != "auto_select"
    }
    # Area overrides start from the measured tracking outlines, just as in a full run.
    basis = refine_and_measure(raw, cohort, source, options.segmentation_strategy)
    seeds = [area_seed(obj) for obj in basis]
    area_views = {
        k: (
            views[k]
            if k == options.segmentation_strategy
            else draw_preview(raw, pixels, seeds, source, k, options.center_method)
        )
        for k in AREA_BOUNDARIES
        if k != "follow"
    }
    return dict(
        field=label,
        frame=frame,
        candidate_count=len(candidates),
        enrolled=len(cohort),
        selected=options.segmentation_strategy,
        center_method=options.center_method,
        candidate_mode=options.candidate_mode,
        selection_report=report,
        views=views,
        area_boundary=options.area_boundary,
        area_views=area_views,
    )


def preview(source, options, scene=None):
    raw, pixels, candidates, label, _, options, _report = _prepare_preview(source, options, scene)
    strategy = options.segmentation_strategy
    if options.area_boundary not in ("follow", strategy):
        candidates = [area_seed(o) for o in refine_and_measure(raw, candidates, source, strategy)]
        strategy = options.area_boundary
    view = draw_preview(raw, pixels, candidates, source, strategy, options.center_method)
    return cv2.cvtColor(np.asarray(view["image"]), cv2.COLOR_RGB2BGR), len(candidates), label
