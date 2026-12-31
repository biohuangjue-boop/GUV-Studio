"""Re-measure one reviewed outline on the native source and update the staged project."""

import math

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.imaging import sources as source_io
from guvstudio.measurement import morphology, region_policy, region_signal
from guvstudio.measurement.manual_edges import validate_outline
from guvstudio.measurement.quantification import circle_pixels, read_intensity
from guvstudio.measurement.validity import core_valid
from guvstudio.segmentation.centers import measure_centers
from guvstudio.segmentation.refinement import core_limit, selected_center
from guvstudio.selection.shape_quality import assess_frame


def _geometry(points, plan, circle):
    xy = validate_outline(points, (plan["height"], plan["width"]))
    moments = cv2.moments(xy.astype(np.float32))
    area = moments["m00"]
    if area < math.pi * 2**2:
        raise ValueError("轮廓太小，等效直径需至少 4 个原图像素。")
    center = np.round(np.array([moments["m10"], moments["m01"]]) / area, 4)
    ratio = SIDE / plan["size"]
    edge = "原图人工圆形" if circle else "原图人工自由轮廓"
    obj = dict(
        x=float((center[0] + 0.5) * ratio - 0.5),
        y=float((center[1] + 0.5) * ratio - 0.5),
        r=math.sqrt(area / math.pi) * ratio,
        poly=((xy + 0.5) * ratio - 0.5).astype(np.float32),
        edge_status=edge,
        freeOutline=edge,
    )
    centers = measure_centers(obj, plan["size"])
    if circle and centers["circle_radius_px"] is None:
        raise ValueError("圆形拟合不稳定，请重新画圆或改用自由轮廓。")
    return obj, centers, area, center


def _row(frame, track):
    return next((r for r in frame["objects"] if r[0] == track), None)


def _raw(plan, index, channel):
    source = plan["source"]
    status = plan["availability"][index][channel]
    if status:
        return None, status
    raw = source_io.source_data(source).plane(plan["scene"], source.z, plan["times"][index], channel)
    if raw.shape != (plan["height"], plan["width"]):
        raise ValueError("原图尺寸与当前项目不一致。")
    return raw, None


def _baseline(anchor, channel):
    if anchor is not None:
        signal = anchor[13][str(channel)]
        if core_valid(signal, anchor[3]) and signal[0]:
            return signal[0]
    return None


def _background(frame, name, primary):
    # Background is a frame/channel property, determined by original detection.
    # Do not recompute it from just this one GUV or import a different frame's P20.
    for row in frame["objects"]:
        if name in row[13]:
            return row[13][name][2]
    return frame.get("bg") if name == str(primary) else None


def _neighbourhood(rows, outside, scale, ratio):
    for row in rows:
        diameter = row[20] or row[4] or row[23]
        if diameter:
            yield dict(
                x=(row[1] + 0.5) * ratio - 0.5,
                y=(row[2] + 0.5) * ratio - 0.5,
                r=0.5 * diameter * ratio / scale,
            )
    for contour in outside:
        m = cv2.moments(np.asarray(contour, np.float32).reshape(-1, 2))
        if m["m00"] > 0:
            yield dict(x=m["m10"] / m["m00"], y=m["m01"] / m["m00"], r=math.sqrt(m["m00"] / math.pi))


def remeasure(plan, field, index, track, points, *, core, widths, circle=False):
    """Return a new observation without changing stored geometry, IDs or the input planes."""
    widths = region_signal.normalize(widths)
    frame = field["frames"][index]
    old = _row(frame, track)
    first, anchor = next(
        ((i, row) for i, fr in enumerate(field["frames"]) if (row := _row(fr, track)) is not None),
        (index, None),
    )
    if anchor is None and track not in field.get("manualTrackIds", ()):
        raise ValueError("请选择项目内已有的单球编号。")
    obj, centers, native_area, center = _geometry(points, plan, circle)
    primary = field["primary"]
    unit = float(field["pixelScale"])
    ratio = SIDE / plan["size"]
    diameter = round(2 * math.sqrt(native_area / math.pi) * unit, 5)
    area = round(native_area * unit**2, 5)
    if area <= 0 or diameter <= 0:
        raise ValueError("标定后尺寸过小，无法保存有效读数。")
    # Keep the originally fixed aperture even for a repair to the anchor. A
    # smaller edited outline must fail the aperture check, never shrink the ROI.
    radius = anchor[3] if anchor else None
    if not radius or radius <= 0:
        radius = round(max(0, core_limit(obj, plan)) * core * unit / ratio, 5)
    if radius <= 0 or core_limit(obj, plan) < radius * ratio / unit:
        roi = (None, None, "固定 ROI 超出轮廓")
    else:
        # Do not round-trip the native circle via the 976 px display grid: this
        # can lose integer-coordinate pixels lying exactly on the boundary.
        bounds, mask = circle_pixels((plan["height"], plan["width"]), *center, radius / unit)
        roi = (bounds, mask, "实测") if mask.any() else (None, None, "ROI 无像素")
    neighbours = [r for r in frame["objects"] if r[0] != track]
    outside = frame.get("neighbourOutlines", ())
    poly = obj["poly"].ravel().tolist()
    # Use the same stored contour coordinates as subsequent membrane-width previews.
    proxy = [None] * 22
    proxy[0], proxy[10], proxy[19] = track, poly, area
    zones = region_signal.PreviewContours([proxy, *neighbours], outside, plan, SIDE).aperture(
        track, widths, gaps=region_policy.gap_map(field, frame)
    )
    locator = plan["locator"]
    plane, _ = _raw(plan, index, locator)
    if plane is None:
        raise ValueError("本帧缺少定位原图，不能只根据预览图定量。")
    quality = assess_frame(
        plane, [obj], plan["size"], unit, neighbours=list(_neighbourhood(neighbours, outside, unit, ratio)),
        membrane_locator=getattr(plan.get("source"), "membrane", None) == locator,
        inspect_crossings=(
            getattr(plan.get("source"), "brightfield", None) != locator and field.get("candidateMode") != "free_outline"
        ),
    )[0]
    stats, regions = {}, {}
    for c in plan["channels"]:
        raw, status = (plane, None) if c == locator else _raw(plan, index, c)
        name = str(c)
        bg = _background(frame, name, primary)
        ref = _baseline(anchor, c) if first < index and field.get("relative", True) else None
        signal = read_intensity(raw, roi, bg, ref, status)
        if index <= first and field.get("relative", True) and core_valid(signal, radius) and signal[0]:
            signal[4] = 1.0
        stats[name] = signal
        regions[name] = region_signal.measure(raw, zones, bg, status)
    measured = selected_center(centers, "circle" if circle else "centroid")
    fit = (
        [centers["circle_x"], centers["circle_y"], centers["circle_radius_px"]]
        if centers["circle_radius_px"] is not None
        else None
    )
    provenance = ("人工修正" if old else "人工补画") + (" · 圆形" if circle else " · 自由轮廓")
    signal = stats[str(primary)]
    edge = obj["edge_status"]
    row = [
        track,
        *[round(float(v), 4) for v in center],
        radius,
        diameter,
        signal[0],
        signal[3],
        signal[4],
        (old or anchor)[8] if anchor else "人工新增",
        provenance,
        poly,
        area,
        signal[5],
        stats,
        edge,
        quality.get("edgeCoverage"),
        None,
        measured,
        fit,
        area,
        diameter,
        None,
        edge,
        diameter,
        quality,
        regions,
    ]
    morphology.attach(row)
    return row


def refresh_track(field, track):
    """Rebase core F/F0 in-place on the first observation, never on first valid signal."""
    baseline = None
    for frame in field["frames"]:
        row = _row(frame, track)
        if row is None:
            continue
        if baseline is None:
            baseline = {c: _baseline(row, c) for c in row[13]} if field.get("relative", True) else {}
        for name, signal in row[13].items():
            ref = baseline.get(name)
            signal[4] = round(signal[0] / ref, 6) if ref and core_valid(signal, row[3]) else None
        row[7] = row[13][str(field["primary"])][4]


def refresh_neighbours(plan, field, index, track, *, widths, previous=None):
    """Update overlapping regions after a replacement, addition or removal, not distant tracks."""
    widths = region_signal.normalize(widths)
    frame = field["frames"][index]
    rows = frame["objects"]
    if not rows or (len(rows) == 1 and rows[0][0] == track):
        return set()
    contours = region_signal.PreviewContours(rows, frame.get("neighbourOutlines", ()), plan, SIDE)
    bounds = contours.bounds
    relevant = np.zeros(len(rows), dtype=bool)
    pad = 2 * (math.ceil(widths[1]) + 3)
    x, y, r, b = bounds[: len(rows)].T
    for row in (previous, _row(frame, track)):
        if not row or row[19] is None:
            continue
        left, top, right, bottom = region_signal.PreviewContours([row], (), plan, SIDE).bounds[0]
        relevant |= (x <= right + pad) & (y <= bottom + pad) & (r >= left - pad) & (b >= top - pad)
    nearby = [rows[j] for j in np.flatnonzero(relevant) if rows[j][0] != track]
    if not nearby:
        return set()
    gaps = region_policy.gap_map(field, frame)
    zones = {r[0]: contours.aperture(r[0], widths, gaps=gaps) for r in nearby}
    changed = set()
    for c in plan["channels"]:
        raw, status = _raw(plan, index, c)
        name = str(c)
        for row in nearby:
            values = region_signal.measure(raw, zones[row[0]], row[13][name][2], status)
            if row[25][name] != values:
                row[25][name] = values
                if len(row) > 26 and isinstance(row[26], dict):
                    row[26].pop(name, None)
                changed.add(row[0])
    return changed


def _detail(field, stamp, row, old):
    # Untouched geometry can still have a new F/F0 after editing the first frame.
    if old and not any(str(x).startswith("原图人工") for x in (row[14], old[24])):
        old[19] = row[7]
        return old
    manual = str(row[14]).startswith("原图人工")
    ratio = SIDE / field["native"]
    obj = dict(
        x=(row[1] + 0.5) * ratio - 0.5,
        y=(row[2] + 0.5) * ratio - 0.5,
        poly=row[10],
        edge_status=row[14],
        edge_support=row[15],
    )
    if manual or "自由" in str(row[14]):
        obj["freeOutline"] = row[14]
    centers = measure_centers(obj, field["native"])
    chosen = row[17]
    signal = row[13][str(field["primary"])]
    return [
        *stamp,
        row[0],
        row[8],
        row[9],
        row[1],
        row[2],
        row[4],
        row[11],
        row[3],
        signal[6],
        *signal[:6],
        signal[7],
        field["spatialUnit"],
        field["signalUnit"],
        *row[14:17],
        chosen["method"],
        chosen["x"],
        chosen["y"],
        chosen["status"],
        centers["centroid_x"],
        centers["centroid_y"],
        centers["centroid_status"],
        *(row[18] or (None, None, None)),
        centers["circle_rmse_px"],
        centers["circle_status"],
        row[19],
        row[20],
        row[22],
        row[14] if manual else field["areaBoundaryLabel"],
        row[23],
    ]


def _write_frame(writer, field, changed, index, original, channels, columns, check, extra=0):
    frame = field["frames"][index]
    old = {(r[6], int(r[7]) - 1 if channels else None): r for r in original}
    if len(old) != len(original):
        raise ValueError("实测表包含重复编号，未保存本次修改。")
    source_name = original[0][1] if original else field["source"].split(" · ")[0]
    stamp = [field["file"], source_name, field["label"], index + 1, frame["sourceFrame"], frame["minute"]]
    names = {c["id"]: c["name"] for c in field["channels"]} if channels else {None: None}
    for row in frame["objects"]:
        for c, name in names.items():
            prior = old.pop((row[0], c), None)
            if row[0] not in changed:
                if not prior:
                    raise ValueError("实测表与已有编号不对应，未保存本次修改。")
                writer.writerow(prior)
            elif channels:
                prefix = prior[:9] if prior else [*stamp, row[0], c + 1, name]
                writer.writerow(
                    [
                        *prefix,
                        *row[13][str(c)],
                        field["signalUnit"],
                        *row[25][str(c)],
                        *(prior[columns:] if prior else [None] * extra),
                    ]
                )
            else:
                detail = _detail(field, stamp, row, prior)
                if detail is not prior:
                    detail.extend(prior[columns:] if prior else [None] * extra)
                writer.writerow(detail)
    if any(key[0] not in changed for key in old):
        raise ValueError("实测表存在未知编号，未保存本次修改。")
    check()


def rewrite_tables(root, field, changed_ids, check, *, fields=()):
    """Stream only staged raw tables. Insert missing observations in their own frame."""
    import csv
    from itertools import groupby
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    from guvstudio.reporting.tables import CHANNEL_HEADERS, DETAIL_HEADERS

    changed = set(changed_ids)
    order = {f["key"]: position for position, f in enumerate(fields)}
    directory = Path(root) / "results"
    for filename, channels, columns in (
        ("逐帧GUV实测明细.csv", False, len(DETAIL_HEADERS) + 1),
        ("多通道荧光实测.csv", True, len(CHANNEL_HEADERS)),
    ):
        path = directory / filename
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"项目缺少可更新的 {filename}，请使用完整复核项目。")
        tmp = NamedTemporaryFile("w", encoding="utf-8-sig", newline="", dir=directory, delete=False)
        try:
            with tmp, path.open(encoding="utf-8-sig", newline="") as source:
                reader, writer = csv.reader(source), csv.writer(tmp)
                header = next(reader, [])
                if len(header) < columns or header[6] != "GUV 编号":
                    raise ValueError(f"{filename} 为旧版或列不完整，请使用当前版本生成复核项目。")
                writer.writerow(header)
                frames = field["frames"]
                next_index = 0

                def emit(stop, original=()):
                    nonlocal next_index
                    while next_index < stop:
                        rows = original if next_index == stop - 1 else ()
                        _write_frame(
                            writer,
                            field,
                            changed,
                            next_index,
                            rows,
                            channels,
                            columns,
                            check,
                            len(header) - columns,
                        )
                        next_index += 1

                for (key, number), rows in groupby(
                    reader, key=lambda r: (r[6].rsplit("_G", 1)[0], int(r[3]))
                ):
                    check()
                    if key != field["key"]:
                        # A completely empty field had no rows to mark its place.
                        # Insert its first manual observation before the next field.
                        if next_index or (order and order[key] > order[field["key"]]):
                            emit(len(frames))
                        writer.writerows(rows)
                        continue
                    prior = list(rows)
                    if not next_index < number <= len(frames) or any(
                        int(r[4]) != frames[number - 1]["sourceFrame"] for r in prior
                    ):
                        raise ValueError(f"{filename} 与帧序不匹配。")
                    emit(number, prior)
                emit(len(frames))
            Path(tmp.name).replace(path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
