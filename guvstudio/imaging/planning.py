"""Resolve acquisition windows, channel availability and independent fields."""

from dataclasses import replace

import numpy as np

from guvstudio.imaging import sources as source_io
from guvstudio.imaging.czi import CziError
from guvstudio.imaging.sources import quant_channels, tracking_channel


def time_range(data, source, scene, options):
    locator_times = data.times(scene, source.z, tracking_channel(source))
    if not len(locator_times):
        raise CziError(f"{data.scene_name(scene)} 在所选 Z 层没有定位通道")
    start = options.start_frame - 1
    if options.cohort_mode != "all_frames" and start not in locator_times:
        raise CziError(
            f"{data.path.name} · {data.scene_name(scene)} 的定位通道在所选 Z 层缺少原始第 {options.start_frame} 帧"
        )
    times = set(locator_times)
    for channel in quant_channels(data, source):
        times.update(data.times(scene, source.z, channel))
    ordered = sorted(times)
    if options.cohort_mode == "reference":
        if not options.frame_limit or options.frame_limit >= len(ordered):
            return ordered
        idx = ordered.index(start)
        left = max(0, min(idx - (options.frame_limit - 1) // 2, len(ordered) - options.frame_limit))
        return ordered[left : left + options.frame_limit]
    if options.cohort_mode == "forward":
        ordered = [t for t in ordered if t >= start]
    return ordered[: options.frame_limit or None]


def channel_availability(data, scene, source, times, channels, locator):
    available = []
    key = next(
        ((scene, source.z, t, locator) for t in times if (scene, source.z, t, locator) in data.entries), None
    )
    if key is None:
        key = (scene, source.z, data.times(scene, source.z, locator)[0], locator)
    first = data.check_plane(key)
    for t in times:
        locate_key = (scene, source.z, t, locator)
        base = data.check_plane(locate_key) if locate_key in data.entries else first
        if (base.width, base.height) != (first.width, first.height):
            raise CziError(f"{data.scene_name(scene)} 的定位通道在处理期间尺寸发生变化")
        status = {}
        for c in channels:
            key = scene, source.z, t, c
            if key not in data.entries:
                status[c] = "通道缺帧"
                continue
            try:
                plane = data.check_plane(key)
            except CziError:
                status[c] = "通道图像格式不支持"
                continue
            status[c] = None if plane.geometry == base.geometry else "通道像素坐标未对齐"
        available.append(status)
    return first, available


def plans(
    sources,
    options,
    first_source_number=1,
    cancel=lambda: None,
    *,
    locator_frame_limit=0,
    strategy=None,
    cohort=None,
    on_field=None,
    verified_locators=None,
    prefer_stable_membrane=True,
):
    options.validate()
    if not sources:
        raise ValueError("请先添加图像或视频数据")
    out = []
    for number, original in enumerate(sources, first_source_number):
        source = original
        data = source_io.source_data(source)
        if source.pixel_um is not None and (not np.isfinite(source.pixel_um) or source.pixel_um <= 0):
            raise ValueError(f"{data.path.name} 的 XY 像素大小需为正数，或留空使用 px")
        if source.egfp not in data.channels or tracking_channel(source) not in data.channels:
            raise CziError(f"{data.path.name} 的主定量或定位通道不存在")
        channels = quant_channels(data, source)
        for ordinal, scene in enumerate(data.scenes[: options.scene_limit or None]):
            cancel()
            if on_field:
                on_field(len(out) + 1, data.scene_name(scene))
            locator_report = None
            key = f"{number:02}_{ordinal:02}"
            manual_frames = (strategy or {}).get("keyframes", [])
            window = None
            forward = bool(cohort and cohort["mode"] == "forward")
            start = None
            if forward:
                timeline = sorted({t for c in data.channels for t in data.times(scene, original.z, c)})
                if not timeline:
                    raise CziError(f"{data.scene_name(scene)} 没有原始帧")
                start = cohort["frames"].get(key, timeline[0] + 1) - 1
                if start not in timeline:
                    raise CziError(f"{data.scene_name(scene)} 缺少原始起始帧 {start + 1}")
                window = [t for t in timeline if t >= start][: locator_frame_limit or None]
                if any(t - 1 not in window for t in manual_frames):
                    raise ValueError(
                        f"{data.scene_name(scene)} 的校准帧须在本次从第 {start + 1} 帧开始的范围内"
                    )
            elif locator_frame_limit:
                from guvstudio.pipeline.smart_overrides import trial_window

                anchors = list(manual_frames)
                if cohort and cohort["mode"] in ("reference", "anchor", "since") and key in cohort["frames"]:
                    anchors.append(cohort["frames"][key])
                timeline = sorted({t for c in data.channels for t in data.times(scene, original.z, c)})
                window = trial_window(timeline, locator_frame_limit, anchors)
            saved_locator = (verified_locators or {}).get(key)
            if saved_locator and (
                original.locator_channel is None or saved_locator["selected"] == original.locator_channel
            ):
                loc = saved_locator["selected"]
                source = replace(
                    original,
                    locator_override=loc,
                    membrane=original.membrane if original.membrane == loc else None,
                )
                locator_report = saved_locator
            elif options.smart_analysis:
                from guvstudio.pipeline.smart_locator import choose

                source, locator_report = choose(
                    original,
                    data,
                    scene,
                    cancel,
                    frame_limit=locator_frame_limit,
                    prefer_stable_membrane=prefer_stable_membrane,
                    window=window,
                    keyframes=manual_frames,
                    required_time=start,
                )
            locator = tracking_channel(source)
            images = list(dict.fromkeys([*channels, locator]))
            bf = getattr(source, "brightfield", None)
            for extra in (bf, original.membrane):
                if extra is not None and extra not in images:
                    images.append(extra)
            times = window if window is not None else time_range(data, source, scene, options)
            seed = times.index(options.start_frame - 1) if options.cohort_mode == "reference" else 0
            first, availability = channel_availability(data, scene, source, times, images, locator)
            if forward and availability[0][locator]:
                raise CziError(f"起始帧 {start + 1} 缺少有效定位图")
            seconds = getattr(data, "seconds_by_scene", {}).get(scene, data.seconds)
            if options.interval:
                minutes = [options.interval * (t - times[0]) for t in times]
                time_source = "手动间隔"
            elif max(times) < len(seconds) and all(np.isfinite(seconds[t]) for t in times):
                minutes = [float((seconds[t] - seconds[times[0]]) / 60) for t in times]
                time_source = getattr(data, "time_label", "CZI 时间戳")
            else:
                minutes = [None] * len(times)
                time_source = "帧号"
            if time_source != "帧号" and any(a >= b for a, b in zip(minutes, minutes[1:])):
                minutes = [None] * len(times)
                time_source = "帧号"
            out.append(
                dict(
                    source=source,
                    scene=scene,
                    key=f"{number:02}_{ordinal:02}",
                    file=f"{number:02}",
                    label=data.scene_name(scene),
                    times=times,
                    minutes=minutes,
                    time_source=time_source,
                    size=max(first.width, first.height),
                    width=first.width,
                    height=first.height,
                    channels=channels,
                    images=images,
                    displayMembrane=original.membrane,
                    locator=locator,
                    availability=availability,
                    seed_index=seed,
                )
            )
            if forward:
                out[-1]["trackingStartFrame"] = start + 1
                out[-1]["beforeStart"] = [t for t in timeline if t < start]
            if locator_report is not None:
                out[-1]["smartLocator"] = locator_report
    return out
