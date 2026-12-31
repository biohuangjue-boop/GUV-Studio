"""Native pixel sampling and per-object, per-channel observations."""

import re
from collections import defaultdict

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE, native_center, track_guv_id
from guvstudio.core.runtime import frame_concurrency, ordered_frames
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.brightfield import measurement_name
from guvstudio.imaging.sources import signal_unit, spatial_scale, spatial_unit
from guvstudio.measurement import region_signal
from guvstudio.measurement.morphology import attach as attach_morphology
from guvstudio.segmentation.centers import measure_centers
from guvstudio.segmentation.refinement import area_boundary_label, core_limit, selected_center
from guvstudio.tracking.enrollment import sample_indices


def circle_pixels(shape, x, y, r):
    h, w = shape
    x0, x1 = max(0, int(np.floor(x - r))), min(w, int(np.ceil(x + r)) + 1)
    y0, y1 = max(0, int(np.floor(y - r))), min(h, int(np.ceil(y + r)) + 1)
    xx, yy = np.arange(x0, x1) - x, np.arange(y0, y1) - y
    return np.s_[y0:y1, x0:x1], yy[:, None] ** 2 + xx**2 <= r * r


def reference_slots(tracks, plan, options):
    native = plan["size"]
    radius = options.csv_diameter / (2 * plan["source"].pixel_um)
    scaled_radius = radius * SIDE / native
    requested = options.csv_samples or (len(tracks) if options.enroll_all else options.samples)
    chosen = sample_indices(len(tracks), requested, options.sample_seed)
    selected = []
    for i in chosen:
        centers = {
            t: native_center(obj, native)
            for t, obj in tracks[i].items()
            if core_limit(obj, plan) >= scaled_radius
        }
        selected.append((track_guv_id(plan, i), centers))
    return selected + [(None, {})] * (requested - len(selected))


def reference_file(results, plan):
    folder = results / "参考格式CSV" / plan["file"]
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f#%]+', "_", plan["label"]).strip(" .")[:70].rstrip(" .")
    if not stem or re.fullmatch(r"(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?", stem, re.I):
        stem = f"视野{plan['scene'] + 1:02}"
    path = folder / f"{stem}.csv"
    suffix = 1
    while path.exists():
        suffix += 1
        path = folder / f"{stem}_{suffix}.csv"
    return path


def legacy_reference_channel(names, channels, pattern, preferred):
    matched = [c for c in channels if re.search(pattern, names[c], re.I)]
    return preferred if preferred in matched else (matched[0] if len(matched) == 1 else None)


GFP_NAME = r"\bE?GFP\b"
AT647_NAME = r"\bAt(?:to)?\s*647\b"


def fixed_circle_means(raw, slots, t, radius):
    means = {}
    for gui_id, locations in slots:
        if t in locations:
            x, y = locations[t]
            bounds, mask = circle_pixels(raw.shape, x, y, radius)
            if mask.any():
                means[gui_id] = f"{raw[bounds][mask].mean():.10g}"
    return means


def write_reference_frame(writer, slots, t, plan, options, at647, egfp):
    source_time = plan["times"][t]
    diameter = options.csv_diameter
    frame_values = (source_time + 1, plan["scene"] + 1, f"{np.pi * (diameter / 2) ** 2:.10g}")
    suffix = (f"{diameter:.10g}", options.csv_group)
    for id_, _ in slots:
        writer.writerow((id_, *frame_values, at647.get(id_), egfp.get(id_), *suffix))


def roi_aperture(obj, r, plan):
    if obj is None:
        return None, None, "追踪缺测"
    if r <= 0 or core_limit(obj, plan) < r:
        return None, None, "固定 ROI 超出轮廓"
    x, y = native_center(obj, plan["size"])
    bounds, mask = circle_pixels((plan["height"], plan["width"]), x, y, r * plan["size"] / SIDE)
    return (bounds, mask, "实测") if mask.any() else (None, None, "ROI 无像素")


def read_intensity(raw, aperture, bg, ref, status):
    # mean, median, background, difference, ratio, digital ceiling %, pixel count, status
    bounds, mask, roi_status = aperture
    if mask is None or status is not None:
        return [None, None, bg, None, None, None, 0, status or roi_status]
    pixel = raw[bounds][mask]
    val = float(np.mean(pixel))
    clipped = 100 * float(np.mean(pixel == np.iinfo(raw.dtype).max))
    ratio = val / ref if ref and clipped == 0 else None
    return [
        val,
        float(np.median(pixel)),
        bg,
        None if bg is None else val - bg,
        None if ratio is None else round(ratio, 6),
        round(clipped, 5),
        int(pixel.size),
        "达到编码上限" if clipped else "实测",
    ]


def _measure_plane(
    plan,
    options,
    t,
    source_time,
    availability,
    exterior,
    active,
    slots,
    reference_radius,
    egfp_ref,
    at647_ref,
):
    """Measure independent pixels and shapes without touching ID baselines or file handles."""
    source = plan["source"]
    data = source_io.source_data(source)
    channels = plan["channels"]
    is_open = options.cohort_mode == "all_frames"
    ref_writer = reference_radius is not None
    qualities = {}

    def check_shapes(raw):
        from guvstudio.selection.shape_quality import assess_frame

        marks = assess_frame(
            raw,
            [o for _, o, _, _ in active],
            plan["size"],
            spatial_scale(source),
            neighbours=plan.get("neighbours", ()),
            membrane_locator=getattr(source, "membrane", None) == plan.get("locator"),
            inspect_crossings=(
                getattr(source, "brightfield", None) != plan.get("locator")
                and getattr(options, "candidate_mode", None) != "free_outline"
            ),
        )
        qualities.update(zip((id_ for id_, _, _, _ in active), marks, strict=True))

    cache_shapes = bool(active and plan.get("shape_quality"))
    locator = plan.get("locator")
    if cache_shapes and locator not in channels:
        plane = None if availability[locator] else data.plane(plan["scene"], source.z, source_time, locator)
        check_shapes(plane)
    if is_open and ref_writer:
        # Each frame in the reference-format export has its own eligible IDs.
        requested = options.csv_samples or len(active)
        chosen = sample_indices(len(active), requested, options.sample_seed)
        slots = [
            (
                active[j][0],
                {t: native_center(active[j][1], plan["size"])}
                if core_limit(active[j][1], plan) * plan["size"] / SIDE >= reference_radius
                else {},
            )
            for j in chosen
        ]
        slots += [(None, {})] * (requested - len(slots))
    apertures = {id_: roi_aperture(o, r, plan) for id_, o, r, _ in active}
    stats = {id_: {} for id_, _, _, _ in active}
    gaps = {} if plan.get("adaptiveGap") else None
    zones = region_signal.apertures(
        active, plan, SIDE, options.region_widths, [o["poly"] for o in plan.get("neighbours", ())], gaps=gaps
    )
    regions = {key: {} for key in zones}
    refs = {}
    backgrounds = {}
    for c in channels:
        status = availability[c]
        raw = None if status else data.plane(plan["scene"], source.z, source_time, c)
        if cache_shapes and c == locator:
            check_shapes(raw)
        bg = None
        if raw is not None:
            if exterior is not None:
                samples = raw[::4, ::4][exterior]
                if samples.size >= 0.015 * exterior.size:
                    bg = float(np.percentile(samples, 20))
            if c in (egfp_ref, at647_ref):
                refs[c] = fixed_circle_means(raw, slots, t, reference_radius)
        backgrounds[c] = bg
        for id_, _, _, _ in active:
            stats[id_][str(c)] = read_intensity(raw, apertures[id_], bg, None, status)
            regions[id_][str(c)] = region_signal.measure(raw, zones[id_], bg, status)
    result = qualities, stats, refs, backgrounds, regions, slots if is_open and ref_writer else None
    return (*result, gaps) if gaps is not None else result


def measurement_rows(frames, tracks, plan, options, cancel, reference, *, pool=None, gap_results=None):
    source = plan["source"]
    data = source_io.source_data(source)
    is_open = options.cohort_mode == "all_frames"
    anchor_times = [min(tr) if is_open else plan["seed_index"] for tr in tracks]
    sizes = [options.core * core_limit(tr[at], plan) for tr, at in zip(tracks, anchor_times)]
    per_frame = defaultdict(list)
    if is_open:
        for i, tr in enumerate(tracks):
            for t in tr:
                per_frame[t].append(i)
    baseline = {}
    scale = spatial_scale(source) * plan["size"] / SIDE
    channels = plan["channels"]
    ref_writer, slots = reference
    reference_radius = options.csv_diameter / (2 * source.pixel_um) if ref_writer else None
    egfp_ref = (
        legacy_reference_channel(data.channel_names, channels, GFP_NAME, source.egfp) if ref_writer else None
    )
    at647_ref = (
        legacy_reference_channel(data.channel_names, channels, AT647_NAME, source.membrane)
        if ref_writer
        else None
    )
    relative = getattr(data, "relative", True)
    intensity_unit = signal_unit(data, source)
    ids = [track_guv_id(plan, i) for i in range(len(tracks))]
    if relative and not is_open and plan["seed_index"] > 0:
        at = plan["seed_index"]
        for c in channels:
            if plan["availability"][at][c] is not None:
                continue
            raw = data.plane(plan["scene"], source.z, plan["times"][at], c)
            for id_, tr, r in zip(ids, tracks, sizes):
                value = read_intensity(raw, roi_aperture(tr[at], r, plan), None, None, None)
                if value[-1] == "实测" and value[0]:
                    baseline[id_, c] = value[0]
    context = {
        k: plan[k]
        for k in ("source", "scene", "size", "width", "height", "channels", "locator", "shape_quality")
        if k in plan
    }

    if gap_results is not None:
        context["adaptiveGap"] = True

    def inputs():
        for t, (frame, source_time) in enumerate(zip(frames, plan["times"])):
            cancel()
            indices = per_frame[t] if is_open else range(len(tracks))

            def sample_kind(i):
                if is_open:
                    if plan.get("trackingStartFrame"):
                        return "关键帧固定队列"
                    return "身份待定" if plan["open_identity"][i]["provisional"] else "逐帧全场"
                return "固定队列" if len(frames) > 1 else "单帧样本"

            active = [(ids[i], tracks[i].get(t), sizes[i], sample_kind(i)) for i in indices]
            current_context = context
            if frame.get("outsideCohort"):
                neighbours = [{k: o[k] for k in ("x", "y", "r", "poly")} for o in frame["outsideCohort"]]
                current_context = dict(context, neighbours=neighbours)
            yield (
                (t, source_time, indices, active),
                (
                    current_context,
                    options,
                    t,
                    source_time,
                    plan["availability"][t],
                    frame["exterior"],
                    active,
                    None if is_open else slots,
                    reference_radius,
                    egfp_ref,
                    at647_ref,
                ),
            )

    limit = frame_concurrency(plan, options.workers) if pool is not None else 1
    for (t, source_time, indices, active), result in ordered_frames(
        pool, limit, _measure_plane, inputs(), cancel
    ):
        if gap_results is not None:
            gap_results.clear()
            gap_results.update(result[6])
        qualities, stats, refs, backgrounds, regions, current_slots = result[:6]
        if current_slots is not None:
            slots = current_slots
        # F/F0 uses the original ID's anchor only. Saturated and missing values
        # cannot establish an anchor even if their frame was the first to finish.
        if relative:
            anchor_ids = {ids[i] for i in indices if anchor_times[i] == t}
            for id_, values in stats.items():
                for c in channels:
                    measured = values[str(c)]
                    if measured[-1] != "实测":
                        continue
                    if id_ in anchor_ids and measured[0]:
                        baseline[id_, c] = measured[0]
                        measured[4] = 1.0
                    elif baseline.get((id_, c)):
                        measured[4] = round(measured[0] / baseline[id_, c], 6)
        if ref_writer:
            write_reference_frame(
                ref_writer, slots, t, plan, options, refs.get(at647_ref, {}), refs.get(egfp_ref, {})
            )
        rows = []
        multiple = []
        stamp = [plan["file"], data.path.name, plan["label"], t + 1, source_time + 1, plan["minutes"][t]]
        for id_, o, r, kind in active:
            mean, med, bg, net, ratio, pct, pixels, status = stats[id_][str(source.egfp)]
            center = [round(v, 4) for v in native_center(o, plan["size"])] if o else [None, None]
            edge = o["edge_status"] if o else "追踪缺测"
            support = o["edge_support"] if o else None
            size_ok = edge.startswith("原图")
            diameter = round(o["d"], 5) if size_ok else None
            area = round(o["area"], 5) if size_ok else None
            provisional = round(o["d"], 5) if o and not size_ok else None
            method = o["source"] if o else "追踪缺测"
            if o and o.get("boundaryRetry"):
                method += " · 亮盘外缘复测" if o["boundaryRetry"].get("method") == "filled_outer" else " · 外缘复测"
            if o and o.get("weakBoundary"):
                method += " · 弱边缘补检"
            if o and o.get("contactSplit"):
                method += " · 黏连分离"
            if o and "recovery_evidence" in o and "原图局部补找" not in method:
                method += " · 原图局部补找"
            centers = o["centers"] if o else measure_centers(None, plan["size"])
            measured_center = selected_center(centers, options.center_method)
            circle = (
                [centers["circle_x"], centers["circle_y"], centers["circle_radius_px"]]
                if centers["circle_radius_px"] is not None
                else None
            )
            poly = o.get("poly") if o else None
            outline = poly if size_ok else (o.get("measured_outline") if o else None)
            contour_area = contour_diameter = landmark = extra_outline = None
            if outline is not None:
                a = cv2.contourArea(np.asarray(outline, dtype=np.float32)) * scale**2
                contour_area = round(a, 5)
                contour_diameter = round(2 * np.sqrt(a / np.pi), 5)
                landmark = edge if size_ok else o["outline_landmark"]
                if not size_ok:
                    extra_outline = np.asarray(outline, dtype=np.float32).ravel().tolist()
            p = (
                [
                    id_,
                    *center,
                    round(r * scale, 5),
                    diameter,
                    mean,
                    net,
                    ratio,
                    kind,
                    method,
                    None if poly is None else np.asarray(poly, dtype=np.float32).ravel().tolist(),
                    area,
                    pct,
                    stats[id_],
                    edge,
                    support,
                    provisional,
                    measured_center,
                    circle,
                    contour_area,
                    contour_diameter,
                    extra_outline,
                    landmark,
                ]
                if o
                else None
            )
            cols = [
                *stamp,
                id_,
                kind,
                method,
                *center,
                diameter,
                area,
                round(r * scale, 5),
                pixels,
                mean,
                med,
                bg,
                net,
                ratio,
                pct,
                status,
                spatial_unit(source),
                intensity_unit,
                edge,
                support,
                provisional,
                measured_center["method"],
                measured_center["x"],
                measured_center["y"],
                measured_center["status"],
                centers["centroid_x"],
                centers["centroid_y"],
                centers["centroid_status"],
                centers["circle_x"],
                centers["circle_y"],
                centers["circle_radius_px"],
                centers["circle_rmse_px"],
                centers["circle_status"],
                contour_area,
                contour_diameter,
                landmark,
                area_boundary_label(options),
            ]
            if is_open:
                detection_diameter = plan["detected_diameters"][id_][t]
                p.append(detection_diameter)
                cols.append(detection_diameter)
                if plan.get("shape_quality"):
                    p.append(qualities[id_])
            if p is not None:
                p.extend([None] * (25 - len(p)))
                p.append(regions[id_])
                attach_morphology(p)
            rows.append((p, cols))
            for c in channels:
                multiple.append(
                    [
                        *stamp,
                        id_,
                        c + 1,
                        measurement_name(data, source, c),
                        *stats[id_][str(c)],
                        intensity_unit,
                        *regions[id_][str(c)],
                    ]
                )
        yield rows, multiple, backgrounds
