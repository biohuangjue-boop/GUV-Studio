"""Native pixels of the membrane, interior and complete measured contour."""

import gzip
import hashlib
import json
from contextlib import ExitStack

import cv2
import numpy as np

from guvstudio.measurement.validity import region_valid

HEADERS = [
    zone + metric
    for zone in ("膜区", "内部", "全轮廓内")
    for metric in ("平均荧光（原始）", "平均荧光（扣背景）", "像素数", "达到编码上限(%)", "定量状态")
]
DEFAULT = (1.5, 1.5, 1.5)  # inward, outward, unused gap in native pixels


def normalize(widths=None):
    if widths is None:
        return DEFAULT
    if (
        not isinstance(widths, (list, tuple))
        or len(widths) != 3
        or any(type(x) not in (int, float) or not 0 <= x <= 20 or x * 2 != int(x * 2) for x in widths)
    ):
        raise ValueError("膜区内宽、外宽和间隔需为 0–20 的数值，步长 0.5 像素。")
    if widths[0] + widths[1] == 0:
        raise ValueError("膜区内宽和外宽不能同时为零。")
    return tuple(float(x) for x in widths)


def method(widths=None):
    inward, outward, gap = normalize(widths)
    return dict(
        version=3,
        inwardPx=inward,
        outwardPx=outward,
        gapPx=gap,
        interiorInsetPx=inward + gap,
        minimumPixels=9,
        minimumRetainedFraction=0.5,
        description=f"膜区沿实测轮廓向内 {inward:g}、向外 {outward:g} 个原图像素。"
        f"向内再留 {gap:g} 像素间隔，内部距轮廓超过 {inward + gap:g} 像素。"
        "这两区剔除与邻球及其膜区重合的像素。仅外侧膜带越界时，膜区留空，内部仍独立测量。"
        "全轮廓内取闭合轮廓上及以内的全部像素，"
        "包含内侧膜带、间隔和重叠部分，不含外侧膜带。各区原始平均荧光为像素强度之和除以像素数。"
        "扣背景时减去同帧同通道外部背景的第 20 百分位数（P20）。膜区均值不能直接表示膜上浓度。",
    )


METHOD = method()
WIDTH_HEADERS = ["膜区内宽(px)", "膜区外宽(px)", "内部间隔(px)"]
DELTA = "膜区减内部平均荧光差（原始）"


def saved_widths(field, frame=None, key=None):
    info = field.get("regionFluorescence") or {}
    if not info:
        return [None] * 3
    # 1.42 stored only a symmetric half width and a total inset.
    half = info.get("membraneHalfWidthPx", DEFAULT[0])
    inward = info.get("inwardPx", half)
    gap = info.get("gapPx", info.get("interiorInsetPx", 3) - inward)
    if frame is not None and key is not None:
        gap = frame.get("regionGaps", {}).get(key, gap)
    return [inward, info.get("outwardPx", half), gap]


def paired_difference(regions):
    # Only pair two valid regions of the very same observation and channel.
    if not region_valid(regions, 0) or not region_valid(regions, 5):
        return None
    return regions[0] - regions[5]


def _whole_mask(xy, origin, k, points, inside):
    """Anchor rounding and the memory guard to the contour, never the membrane padding."""
    # Local rounding can change exact half-pixel ties as the crop origin moves.
    # Use global native coordinates for this mask. Reuse the old fill when possible.
    w, h = np.ptp(xy.astype(np.int64), axis=0) + 3
    scale = 3 if w * h <= 1_000_000 else 1
    vertices = np.rint(xy.astype(np.float64) * scale).astype(np.int32)
    vertices -= np.asarray(origin, np.int32) * scale
    if scale == k and np.array_equal(points, vertices):
        return inside
    grid = np.zeros((inside.shape[0] * scale, inside.shape[1] * scale), np.uint8)
    cv2.fillPoly(grid, [vertices], 1)
    return grid[::scale, ::scale].astype(bool)


def _crop(obj, width, height, ratio, widths, *, neighbour=False, adaptive=False):
    inward, outward, gap = widths
    if not obj:
        return "追踪缺测"
    outline = obj.get("poly") if obj["edge_status"].startswith("原图") else obj.get("measured_outline")
    if outline is None:
        return "缺少实测轮廓"
    xy = (np.asarray(outline, dtype=np.float32).reshape(-1, 2) + 0.5) * ratio - 0.5
    if len(xy) < 3 or not np.isfinite(xy).all() or cv2.contourArea(xy) < 1:
        return "轮廓无效"
    left, top = xy.min(axis=0)
    right, bottom = xy.max(axis=0)
    clipped = left < outward or top < outward or right > width - 1 - outward or bottom > height - 1 - outward
    pad = int(np.ceil(outward)) + 1
    x, y = max(0, int(left) - pad), max(0, int(top) - pad)
    w, h = min(width, int(right) + pad + 1) - x, min(height, int(bottom) + pad + 1) - y
    if w <= 0 or h <= 0:
        return "轮廓超出原图"
    # Rasterise geometry only. Intensities are never interpolated or rescaled.
    k = 3 if w * h <= 1_000_000 else 1
    points = np.rint((xy - (x, y)) * k).astype(np.int32)
    grid = np.ones((h * k, w * k), np.uint8)
    cv2.polylines(grid, [points], True, 0)
    distance = cv2.distanceTransform(grid, cv2.DIST_L2, 5)[::k, ::k].copy()
    grid.fill(0)
    cv2.fillPoly(grid, [points], 1)
    inside = grid[::k, ::k].astype(bool)
    rim = ((distance <= inward * k) & inside) | ((distance <= outward * k) & ~inside)
    whole = None
    if not neighbour and left >= 0 and top >= 0 and right <= width - 1 and bottom <= height - 1:
        whole = _whole_mask(xy, (x, y), k, points, inside)
    deep = distance > (inward + gap) * k
    candidate = None
    # Only the unoccluded geometry can trigger a smaller buffer. Do not
    # chase overlapping neighbours, saturation, or an intensity fluctuation.
    if adaptive and whole is not None and gap > MIN_GAP and np.count_nonzero(inside & deep) < MIN_PIXELS:
        depth = distance[inside]
        if depth.size >= MIN_PIXELS:
            # The furthest possible half-pixel inset retaining nine native
            # pixels. Test on the unrounded distance map (strict >).
            ninth = np.partition(depth, -MIN_PIXELS)[-MIN_PIXELS]
            adjusted = min(gap - 0.5, (np.ceil(2 * float(ninth) / k) - 1) / 2 - inward)
            if adjusted >= MIN_GAP:
                candidate = (float(adjusted), inside & (distance > (inward + adjusted) * k))
    return (np.s_[y : y + h, x : x + w], rim, inside, deep, clipped, whole, candidate)


MIN_GAP = 1.0
MIN_PIXELS = METHOD["minimumPixels"]


def apertures(active, plan, detector_side, widths=None, neighbours=(), *, gaps=None):
    """Pass a writable gaps dict to enable adaptation and capture only changed gaps."""
    widths = normalize(widths)
    height, width = plan["height"], plan["width"]
    ratio = plan["size"] / detector_side
    crops = {
        key: _crop(obj, width, height, ratio, widths, adaptive=gaps is not None) for key, obj, _, _ in active
    }
    if not crops:
        return {}
    counts = np.zeros((height, width), np.uint16)
    for outline in neighbours:
        item = _crop({"edge_status": "原图", "poly": outline}, width, height, ratio, widths, neighbour=True)
        if not isinstance(item, str):
            bounds, rim, inside = item[:3]
            counts[bounds] += rim | inside
    for item in crops.values():
        if not isinstance(item, str):
            bounds, rim, inside = item[:3]
            counts[bounds] += rim | inside
    for key, item in crops.items():
        if gaps is not None:
            gaps.pop(key, None)
        if isinstance(item, str):
            continue
        bounds, rim, inside, deep, clipped, whole, candidate = item
        unique = counts[bounds] == 1
        if gaps is not None and candidate is not None:
            gap, adjusted = candidate
            n = np.count_nonzero(adjusted & unique)
            if n >= max(MIN_PIXELS, METHOD["minimumRetainedFraction"] * np.count_nonzero(adjusted)):
                gaps[key], deep = gap, adjusted
        masks = []
        for mask, incomplete, reason in (
            (rim, clipped, "膜区超出原图"),
            (inside & deep, whole is None, "轮廓超出原图"),
        ):
            if incomplete:
                masks.append((None, 0, reason))
                continue
            kept = mask & unique
            n = int(np.count_nonzero(kept))
            status = ""
            if n < METHOD["minimumPixels"]:
                status = "有效像素不足"
            elif n < METHOD["minimumRetainedFraction"] * np.count_nonzero(mask):
                status = "与邻球重叠过多"
            masks.append((kept, n, status))
        if whole is None:
            masks.append((None, 0, "轮廓超出原图"))
        else:
            n = int(np.count_nonzero(whole))
            masks.append((whole, n, "有效像素不足" if n < METHOD["minimumPixels"] else ""))
        crops[key] = (bounds, masks)
    return crops


def measure(raw, aperture, bg, status, *, saved_pair=None):
    # Version 1.42 stored its two default regions before rounding the display contour.
    # Preserve those exact values when returning to the default widths.
    # An older exterior-band failure could mask a complete interior. Re-evaluate that
    # case on explicit remeasurement, while keeping all previously valid legacy pairs.
    if saved_pair is not None and saved_pair[9] == "膜区超出原图":
        saved_pair = None
    result = saved_pair[:10] if saved_pair is not None else []
    if raw is None or isinstance(aperture, str):
        reason = status or (aperture if isinstance(aperture, str) else "通道缺测")
        return result + [None, None, 0, None, reason] * (1 if result else 3)
    bounds, masks = aperture
    limit = np.iinfo(raw.dtype).max
    for mask, n, reason in masks[2 if result else 0 :]:
        if reason:
            result.extend([None, None, n, None, reason])
            continue
        pixels = raw[bounds][mask]
        clipped = int(np.count_nonzero(pixels == limit))
        mean = None if clipped else float(pixels.mean())
        result.extend(
            [
                mean,
                None if mean is None or bg is None else mean - bg,
                n,
                round(100 * clipped / n, 5),
                "达到编码上限" if clipped else "实测",
            ]
        )
    return result


def from_observation(row, channel):
    regions = row[25] if len(row) > 25 and isinstance(row[25], dict) else {}
    values = regions.get(str(channel))
    if not isinstance(values, (list, tuple)) or len(values) not in (10, len(HEADERS)):
        return [None, None, None, None, "未保存分区读数"] * 3
    result = list(values)
    if len(result) == 10:
        result.extend([None, None, None, None, "未保存全轮廓读数"])
    # Do not rewrite stored measurements, even when a legacy record is inconsistent.
    for first in (0, 5, 10):
        if not region_valid(result, first):
            result[first : first + 2] = [None, None]
            if result[first + 4] == "实测":
                result[first + 4] = "饱和或取样信息不足"
    return result


CACHE_FILE = "previous-regions.jsonl.gz"


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _available_cache(project, widths, policy=None):
    from guvstudio.measurement.region_policy import normalize as normalized_policy

    previous = project.study["simpleAnalysis"].get("previousRegions")
    if not isinstance(previous, dict) or previous.get("widths") != list(widths):
        return None
    if normalized_policy(previous.get("regionPolicy")) != normalized_policy(policy):
        return None
    path = project.root / "data" / CACHE_FILE
    try:
        if path.is_file() and not path.is_symlink() and previous.get("sha256") == _digest(path):
            return path
    except OSError:
        pass
    return None


def _snapshot(project, stage, check):
    """Retain one previous set of measurements, never an image or a second full study."""
    settings = project.study["simpleAnalysis"]
    settings.pop("previousRegions", None)
    if not all(f.get("regionFluorescence") for f in project.fields):
        return
    widths = normalize(settings.get("regionWidths"))
    target = stage / "data" / CACHE_FILE
    with gzip.open(target, "wt", encoding="utf8", compresslevel=1, newline="") as cache:
        for field in project.fields:
            for frame in field["frames"]:
                check()
                values = [[o[0], o[25]] for o in frame["objects"]]
                line = [field["key"], frame["sourceFrame"], values]
                if frame.get("regionGaps"):
                    line.append(frame["regionGaps"])
                cache.write(
                    json.dumps(line, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
                )
    settings["previousRegions"] = dict(widths=list(widths), sha256=_digest(target))
    if settings.get("regionPolicy"):
        settings["previousRegions"].update(
            regionPolicy=settings["regionPolicy"],
            regions={f["key"]: f["regionFluorescence"] for f in project.fields},
        )


def _restore(cache, field, frame):
    # Bound decompression per frame and match the complete ordered identity list.
    rows = frame["objects"]
    channels = {str(c["id"]) for c in field["channels"]}
    limit = 1024 + len(rows) * (512 + len(channels) * 1024)
    key, t, values, *extra = json.loads(cache.readline(limit))
    if key != field["key"] or t != frame["sourceFrame"] or len(rows) != len(values):
        raise ValueError("缓存帧与当前视野不匹配，未改动原项目。")
    frame.pop("regionGaps", None)
    if extra:
        if len(extra) != 1 or not isinstance(extra[0], dict) or extra[0].keys() - {o[0] for o in rows}:
            raise ValueError("缓存的自适应间隔与当前帧不匹配。")
        frame["regionGaps"] = extra[0]
    for o, (name, signals) in zip(rows, values, strict=True):
        if (
            name != o[0]
            or set(signals) != channels
            or any(not isinstance(v, list) or len(v) not in (10, len(HEADERS)) for v in signals.values())
        ):
            raise ValueError("缓存中的编号或通道与当前帧不匹配，未改动原项目。")
        # A pre-v3 cache has no whole-contour data. The current observation
        # has the same geometry and signal plane, regardless of membrane widths.
        for channel, values in signals.items():
            if len(values) == 10:
                values.extend(from_observation(o, channel)[10:])
        o[25] = signals


def saved_contours(rows):
    active = []
    for o in rows:
        outline = (o[21] if o[21] is not None else o[10]) if o[19] is not None else None
        active.append((o[0], dict(edge_status="原图", poly=outline), 0, None))
    return active


class PreviewContours:
    """Index native contour bounds once, then rasterise only neighbours of the selected GUV."""

    def __init__(self, rows, neighbours, plan, side):
        self.plan, self.side = plan, side
        self.objects = saved_contours(rows)
        self.objects.extend((None, {"edge_status": "原图", "poly": p}, 0, None) for p in neighbours)
        self.index = {key: i for i, (key, *_) in enumerate(self.objects) if key is not None}
        self.bounds = np.full((len(self.objects), 4), np.nan)
        for i, (_, obj, _, _) in enumerate(self.objects):
            if obj["poly"] is None:
                continue
            xy = (np.asarray(obj["poly"], np.float32).reshape(-1, 2) + 0.5) * (plan["size"] / side) - 0.5
            if len(xy):
                self.bounds[i] = [*xy.min(axis=0), *xy.max(axis=0)]

    def aperture(self, key, widths, *, gaps=None):
        i = self.index[key]
        selected = self.objects[i]
        # Each crop adds ceil(outward)+1 pixels plus integer rounding on both sides.
        pad = 2 * (np.ceil(widths[1]) + 3)
        left, top, right, bottom = self.bounds[i]
        x, y, r, b = self.bounds.T
        nearby = np.flatnonzero(
            (x <= right + pad) & (y <= bottom + pad) & (r >= left - pad) & (b >= top - pad)
        )
        neighbours = [self.objects[j][1]["poly"] for j in nearby if j != i]
        return apertures([selected], self.plan, self.side, widths, neighbours, gaps=gaps)[key]


def remeasure(project, stage, widths, progress, check, *, policy=None, sources=None):
    """Update a private staged copy from saved contours. Never run the tracker."""
    import csv

    from guvstudio.imaging import sources as source_io
    from guvstudio.measurement import region_policy
    from guvstudio.project.originals import _attach, _restore_plan
    from guvstudio.reporting.tables import CHANNEL_HEADERS
    from guvstudio.review.region_calibration import field_reference

    widths = normalize(widths)
    policy = region_policy.normalize(policy)
    old = project.study["simpleAnalysis"]
    previous = _available_cache(project, widths, policy)
    cached = (old.get("previousRegions") or {}).get("regions", {}) if previous else {}
    if previous is None:
        try:
            sources = _attach(project, sources)
        except (ValueError, OSError) as exc:
            raise ValueError("调整膜区需要原图。请在原分析电脑恢复原图路径，或重新载入原图分析。") from exc
        inputs = dict(zip(dict.fromkeys(f["file"] for f in project.fields), sources, strict=True))
    path = stage / "results" / "多通道荧光实测.csv"
    total = sum(len(f["frames"]) for f in project.fields)
    done = 0
    progress(0, total, "保留上一组分区读数")
    _snapshot(project, stage, check)
    with ExitStack() as stack:
        cache = stack.enter_context(gzip.open(previous, "rb")) if previous else None
        src = stack.enter_context(
            (project.root / "results" / path.name).open(encoding="utf-8-sig", newline="")
        )
        dst = stack.enter_context(path.open("w", encoding="utf-8-sig", newline=""))
        reader = csv.reader(src)
        writer = csv.writer(dst)
        header = next(reader)
        if len(header) not in (18, 28, 18 + len(HEADERS)):
            raise ValueError("多通道荧光表的列与当前版本不兼容，请重新分析原图。")
        # Preserve the source-specific frame label. Each row carries its own intensity unit.
        writer.writerow([*header[:9], *CHANNEL_HEADERS[9:]])
        for index, field in enumerate(project.fields, 1):
            check()
            legacy = (field.get("regionFluorescence") or {}).get("version") == 1
            title = f"视野 {index}/{len(project.fields)} · {field['label']}"
            info = cached.get(field["key"], method(widths))
            if not cache:
                progress(done, total, f"{title} · 核对原图和已保存轮廓")
                plan = _restore_plan(project, field, inputs[field["file"]], check)
                source = plan["source"]
                data = source_io.source_data(source)
                evidence = None
                if policy["channelName"]:
                    progress(done, total, f"{title} · 首帧校准膜区 · {policy['channelName']}")
                    prior = (field.get("regionFluorescence") or {}).get("calibration")
                    if prior and prior.get("channelName") == policy["channelName"] and prior.get("ok"):
                        evidence = prior
                    else:
                        evidence = field_reference(
                            plan, data, 0, field["frames"][0], policy["channelName"], widths
                        )
                info = region_policy.describe(evidence["widths"] if evidence else widths, policy, evidence)
            for t, frame in enumerate(field["frames"]):
                check()
                action = "恢复上一组分区读数" if cache else "重测分区荧光"
                progress(done, total, f"{title} · {action} · 第 {t + 1}/{len(field['frames'])} 帧")
                rows = frame["objects"]
                if cache:
                    _restore(cache, field, frame)
                else:
                    region_policy.settle(frame, plan, t, data, info, legacy=legacy, check=check)
                records = {(o[0], int(c) + 1): v for o in rows for c, v in o[25].items()}
                for _ in range(len(records)):
                    row = next(reader, None)
                    if not row or int(row[4]) != frame["sourceFrame"] or (row[6], int(row[7])) not in records:
                        raise ValueError("原有多通道明细和已保存轨迹不对应，已停止分区重测。")
                    writer.writerow([*row[:18], *records.pop((row[6], int(row[7])))])
                done += 1
            field["regionFluorescence"] = info
        if next(reader, None) is not None or (cache and cache.read(1)):
            raise ValueError("原有分区明细中存在无法匹配的帧。")
    progress(
        total, total, "已恢复上一组分区读数" if previous else "已按保存的轮廓重测膜区、内部和全轮廓内平均荧光"
    )
