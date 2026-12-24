"""Choose a registered structural channel once per field, keeping signal identity separate."""

import math
from dataclasses import replace

import cv2
import numpy as np

from guvstudio.imaging.czi import CziError


def structure(raw):
    height, width = raw.shape
    scale = min(1.0, 640 / max(height, width))
    plane = cv2.resize(
        raw.astype("float32"),
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    valid = np.isfinite(plane)
    if not valid.any():
        return 0.0
    low, high = np.percentile(plane[valid], [0.5, 99.9])
    if high <= low:
        high = plane[valid].max()
    if high <= low:
        return 0.0
    gray = np.uint8(np.clip((np.where(valid, plane, low) - low) * (255.0 / (high - low)), 0, 255))
    smooth = cv2.GaussianBlur(gray, (5, 5), 1.1)
    edges = cv2.Canny(smooth, 28, 76)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    circles = []
    for c in contours:
        a = cv2.contourArea(c)
        if not 12 <= a <= gray.size * 0.45:
            continue
        p = cv2.arcLength(c, True)
        roundness = 4 * math.pi * a / max(p * p, 1)
        if roundness >= 0.55:
            circles.append(min(1.0, roundness))
    # Reward closed, smooth boundaries. Bound the effect of count so a noisy
    # channel with many small speckles does not win just by enumeration.
    if not circles:
        return 0.0
    noise = float(cv2.absdiff(gray, smooth).mean())
    return float(np.median(circles)) * min(1.0, 0.4 + 0.15 * math.log1p(len(circles))) / (1.0 + noise / 24.0)


def choose(
    source,
    data,
    scene,
    cancel,
    *,
    frame_limit=0,
    window=None,
    keyframes=(),
    required_time=None,
    prefer_stable_membrane=True,
):
    from guvstudio.imaging.brightfield import preferred_locator

    preferred = preferred_locator(source)
    fixed = getattr(source, "locator_channel", None)
    if fixed is not None and (type(fixed) is not int or fixed not in data.channels):
        raise CziError(f"{data.scene_name(scene)} 没有所指定的定位通道")
    order = [fixed] if fixed is not None else list(dict.fromkeys((preferred, source.egfp, *data.channels)))
    timelines = {c: list(data.times(scene, source.z, c)) for c in order}
    if frame_limit or window is not None:
        trial_times = (
            set(window) if window is not None else set(sorted(set().union(*timelines.values()))[:frame_limit])
        )
        timelines = {c: [t for t in times if t in trial_times] for c, times in timelines.items()}
    available = [c for c in order if timelines[c]]
    if not available:
        raise CziError(f"{data.scene_name(scene)} 的所选 Z 层没有图像")
    reference = None
    for c in dict.fromkeys((source.egfp, *available)):
        for t in (timelines[c] if c in timelines else list(data.times(scene, source.z, c)))[:1]:
            try:
                reference = data.check_plane((scene, source.z, t, c)).geometry
            except CziError:
                continue
            break
        if reference is not None:
            break
    rows = []
    max_frames = max(len(t) for t in timelines.values())
    for c in order:
        times = timelines[c]
        samples = (
            [k - 1 for k in keyframes if k - 1 in times]
            if keyframes
            else sorted({times[i] for i in (0, len(times) // 2, len(times) - 1)})
            if times
            else []
        )
        scores = []
        for t in samples:
            cancel()
            try:
                if data.check_plane((scene, source.z, t, c)).geometry != reference:
                    continue
                scores.append(structure(data.plane(scene, source.z, t, c)))
            except (CziError, OSError):
                continue
        coverage = len(times) / max_frames
        score = (float(np.mean(scores)) * coverage * len(scores) / len(samples)) if scores else 0.0
        rows.append(
            dict(
                channel=int(c),
                name=data.channel_names[c],
                frames=[t + 1 for t in samples],
                minimumStructure=round(min(scores), 5) if scores else 0.0,
                readable=len(scores),
                coverage=round(coverage, 5),
                score=round(score, 5),
            )
        )
    usable = [
        r
        for r in rows
        if r["readable"]
        and (required_time is None or required_time in timelines[r["channel"]])
        and (not keyframes or r["readable"] == len(keyframes))
    ]
    if not usable:
        if keyframes:
            raise CziError(
                f"{data.scene_name(scene)} 没有通道能在同一坐标下读取全部校准关键帧 {list(keyframes)}"
            )
        raise CziError(f"{data.scene_name(scene)} 没有与定量坐标匹配的可读定位图像")
    best = max(usable, key=lambda r: r["score"])
    # Keep the preferred structural channel when the observations give
    # similar support, including a flat field with no structural evidence.
    priority = next((r for r in usable if r["channel"] == preferred), None)
    if (
        priority
        and priority["score"] >= 0.88 * best["score"]
        and priority["coverage"] >= 0.8 * best["coverage"]
    ):
        best = priority
    stable_membrane = bool(
        prefer_stable_membrane
        and source.membrane is not None
        and priority
        and priority["coverage"] >= 0.95
        and priority["readable"] == len(priority["frames"])
        and priority["minimumStructure"] >= 0.12
    )
    if stable_membrane:
        best = priority
    picked = best["channel"]
    resolved = replace(
        source, locator_override=picked, membrane=source.membrane if source.membrane == picked else None
    )
    return resolved, dict(
        selected=picked,
        name=best["name"],
        requested=fixed if fixed is not None else preferred,
        fixed=fixed is not None,
        scores=rows,
        membranePreferred=stable_membrane,
        lowEvidence=best["score"] < 0.12,
        reason="使用开始页指定的定位通道。"
        if fixed is not None
        else "各代表帧均有可辨边界，采用指定膜通道定位，GFP 单独定量。"
        if stable_membrane
        else "明场结构清楚，用于定位和追踪。多通道图像的荧光从染料通道单独读取。"
        if picked == getattr(source, "brightfield", None) and best["score"] >= 0.12
        else "比较同坐标通道的可用帧覆盖和代表图像的闭合边缘，结构得分接近时保留原定位通道。",
    )
