"""Short raw-image windows for review. Local identities never enter the saved project."""

import base64
import hashlib
import json
import tempfile
import threading
from collections import OrderedDict
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path

from guvstudio.core import geometry, models
from guvstudio.imaging import planning
from guvstudio.imaging import sources as source_io
from guvstudio.measurement import region_signal
from guvstudio.pipeline import runner
from guvstudio.pipeline.smart import saved_relink_version
from guvstudio.pipeline.smart_overrides import normalize as normalize_strategy
from guvstudio.pipeline.smart_tuning import tune_field
from guvstudio.project.originals import _attach, _restore_plan
from guvstudio.review.calibration import DETECTION_KEYS, adjusted_calibration, same_detection
from guvstudio.segmentation import detection
from guvstudio.selection.postselection import load_project
from guvstudio.selection.relink_settings import normalize as relink_settings
from guvstudio.selection.track_control import bracket_enabled


def window_indices(times, frame, start):
    first = times.index(start) if start is not None else 0
    current = times.index(frame)
    if current < first:
        raise ValueError("当前帧早于所选起始帧。请切换到起始帧或之后的帧。")
    left = max(first, min(current - 1, len(times) - 3))
    return list(range(left, min(len(times), left + 3)))


class WindowPreview:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = threading.Lock()
        self.abort = None
        self.project = None
        self.cache = {}
        self.calibrations = {}
        self.candidates = OrderedDict()
        self.candidate_lock = threading.Lock()
        self.region_cache = {}
        self.locators = {}

    def candidate_pool(self, raw, source, options, check):
        # The detector returns mutable candidates which tracking annotates per run.
        # Cache only detector inputs; a different area boundary or ROI uses the same pixels.
        params = asdict(options)
        for k in (
            "segmentation_strategy",
            "area_boundary",
            "core",
            "region_widths",
            "tracking_profile",
            "workers",
            "smart_bridge",
        ):
            params.pop(k)
        pixels = hashlib.blake2b(raw.tobytes(), digest_size=16).digest()
        key = (
            pixels,
            raw.shape,
            raw.dtype.str,
            source.pixel_um,
            source.membrane,
            json.dumps(params, sort_keys=True),
        )
        with self.candidate_lock:
            cached = self.candidates.get(key)
        if cached is None:
            resolved, objects, report = detection.candidate_pool(raw, source, options, check)
            cached = (
                dict(
                    candidate_mode=resolved.candidate_mode,
                    multiscale_base=resolved.multiscale_base,
                    diameter=resolved.diameter,
                ),
                objects,
                report,
            )
            with self.candidate_lock:
                self.candidates[key] = cached
                if len(self.candidates) > 8:
                    self.candidates.popitem(last=False)
        check()
        changes, objects, report = cached
        return replace(options, **changes), deepcopy(objects), deepcopy(report)

    def cancel(self):
        with self.jobs:
            if self.abort:
                self.abort.set()

    def read(self, root, request):
        keys = {"field", "frame", "start", "strategy", "trackingFit", "relink", "regionWidths", "workers"}
        adaptive = False
        if isinstance(request, dict) and "adaptive" in request:
            keys.add("adaptive")
            adaptive = request["adaptive"]
            if type(adaptive) is not bool:
                raise ValueError("请指定是否自适应内部间隔。")
        if not isinstance(request, dict) or set(request) != keys:
            raise ValueError("局部预览参数不完整。")
        k = request["field"]
        t = request["frame"]
        start = request["start"]
        if (
            not isinstance(k, str)
            or type(t) is not int
            or t < 1
            or (start is not None and (type(start) is not int or start < 1))
        ):
            raise ValueError("视野或原始帧号无效。")
        fit = request["trackingFit"]
        if fit not in ("recommended", "conservative", "adaptive", "legacy"):
            raise ValueError("追踪匹配方式无效。")
        strategy = normalize_strategy(request["strategy"])
        links = relink_settings(request["relink"])
        widths = region_signal.normalize(request["regionWidths"])
        workers = models.validate_workers(request["workers"])
        event = threading.Event()
        with self.jobs:
            if self.abort:
                self.abort.set()
            self.abort = event

        def check():
            if event.is_set():
                raise models.Cancelled("预览已被新设置取代。")

        with self.lock:
            check()
            if self.project is None or self.project.root != root:
                self.project = load_project(root)
                self.cache.clear()
                self.calibrations.clear()
                self.candidates.clear()
                self.region_cache.clear()
                self.locators.clear()
            project = self.project
            f = next((v for v in project.fields if v["key"] == k), None)
            if f is None:
                raise ValueError("项目中没有此视野。")
            timeline = [fr["sourceFrame"] for fr in f["frames"]]
            if t not in timeline or (start is not None and start not in timeline):
                raise ValueError("该原始帧未包含在已保存的视野中。")
            indices = window_indices(timeline, t, start)
            inputs = _attach(project, None)
            source = dict(zip(dict.fromkeys(v["file"] for v in project.fields), inputs, strict=True))[
                f["file"]
            ]
            data = source_io.source_data(source)
            paths = getattr(data, "files", None) or [data.path]
            stamp = tuple((str(p), Path(p).stat().st_mtime_ns, Path(p).stat().st_size) for p in paths)
            scope = (k, start, stamp)
            signature = (*scope, tuple(indices), json.dumps([strategy, fit, links], sort_keys=True))
            if signature not in self.cache:
                cfg = project.study["simpleAnalysis"]
                saved = cfg.get("strategy") or {}
                plan = _restore_plan(project, f, source, check, verify_indices=indices)
                if strategy.get("keyframes") != saved.get("keyframes") or start != f.get(
                    "trackingStartFrame"
                ):
                    # Match full analysis when a different seed or calibration frame can change the locator.
                    from guvstudio.pipeline.smart_locator import choose

                    keys = tuple(strategy.get("keyframes", ()))
                    locator_key = (*scope, keys)
                    locator = self.locators.get(locator_key)
                    if locator is None:
                        available = [n - 1 for n in timeline if start is None or n >= start]
                        _, locator = choose(
                            source,
                            data,
                            plan["scene"],
                            check,
                            window=available if start is not None else None,
                            keyframes=keys,
                            required_time=None if start is None else start - 1,
                        )
                        if len(self.locators) >= 6:
                            self.locators.pop(next(iter(self.locators)))
                        self.locators[locator_key] = locator
                    ch = locator["selected"]
                    if ch != plan["locator"]:
                        inputs = list(dict.fromkeys([ch, *plan["channels"]]))
                        first, available = planning.channel_availability(
                            data, plan["scene"], source, plan["times"], inputs, ch
                        )
                        if (first.width, first.height) != (f["width"], f["height"]):
                            raise ValueError("新定位通道与项目图像尺寸不同。")
                        plan.update(
                            locator=ch,
                            source=replace(
                                source,
                                locator_override=ch,
                                membrane=source.membrane if source.membrane == ch else None,
                            ),
                            availability=available,
                        )
                    plan["smartLocator"] = locator
                source = plan["source"]
                options = runner.smart_options(min(workers, 3), fit, widths)
                limits = (cfg.get("detectorRanges") or project.study["smartAnalysis"]["ranges"])[
                    f["spatialUnit"]
                ]
                cal_key = (
                    *scope,
                    json.dumps({key: strategy.get(key) for key in DETECTION_KEYS}, sort_keys=True),
                )
                audit = self.calibrations.get(cal_key)
                if (
                    audit is None
                    and same_detection(saved, strategy)
                    and start == f.get("trackingStartFrame")
                    and plan["locator"] == f["locator"]
                ):
                    audit = f.get("smartTuning")
                if audit is None:
                    original = timeline.index(start) if start is not None else 0
                    cal = dict(
                        plan, times=plan["times"][original:], availability=plan["availability"][original:]
                    )
                    _, audit = tune_field(
                        cal,
                        replace(options, diameter_min=limits[0], diameter_max=limits[1]),
                        check,
                        strategy=strategy,
                        cache_exact=True,
                    )
                if len(self.calibrations) >= 6 and cal_key not in self.calibrations:
                    self.calibrations.pop(next(iter(self.calibrations)))
                self.calibrations[cal_key] = audit
                audit = adjusted_calibration(audit, strategy)
                plan.update(
                    times=[timeline[i] - 1 for i in indices],
                    minutes=[f["frames"][i].get("minute") for i in indices],
                    time_source=f.get("timeSource", "帧号"),
                    availability=[plan["availability"][i] for i in indices],
                    images=list(dict.fromkeys([plan["locator"], *plan["channels"]])),
                )
                plan.pop("trackingStartFrame", None)
                if start is not None:
                    plan["trackingStartFrame"] = timeline[indices[0]]

                def capture(field, stage):
                    images = {}
                    for i, fr in enumerate(field["frames"], 1):
                        file = stage / "frames" / k / f"{i:02}_c{field['locator']}.webp"
                        if file.is_file():
                            images[fr["sourceFrame"]] = base64.b64encode(file.read_bytes()).decode("ascii")
                    keep = (
                        "key",
                        "frames",
                        "locator",
                        "openIdentity",
                        "shapeQuality",
                        "circleSize",
                        "pixelScale",
                        "spatialUnit",
                        "signalUnit",
                        "channels",
                        "primary",
                        "native",
                        "width",
                        "height",
                        "outlineMethod",
                        "areaBoundary",
                    )
                    return dict(
                        field={name: field[name] for name in keep if name in field},
                        images=images,
                        side=geometry.SIDE,
                    )

                with tempfile.TemporaryDirectory(prefix="GUV_review_") as tmp:
                    from guvstudio.pipeline.request import Preview, ReuseState, RunRequest, Selection

                    request = RunRequest(
                        mode="review",
                        preview=Preview(plan=plan, result=capture, candidate_pool=self.candidate_pool),
                        selection=Selection(ranges={f["spatialUnit"]: limits}),
                        reuse=ReuseState(field_calibrations={k: audit}),
                        strategy=strategy,
                        relink=links,
                        relink_version=saved_relink_version(project.study),
                        local_recovery=bool(f.get("localRecovery"))
                        or strategy != saved
                        or bracket_enabled(links)
                        or project.study.get("previewOnly", False),
                    )
                    result = runner.run([source], options, tmp, stopped=event.is_set, request=request)
                check()
                if len(self.cache) >= 2:
                    self.cache.pop(next(iter(self.cache)))
                result.update(
                    widths=widths,
                    plan={
                        k: plan[k]
                        for k in (
                            "source",
                            "scene",
                            "times",
                            "channels",
                            "availability",
                            "width",
                            "height",
                            "size",
                        )
                    },
                )
                self.cache[signature] = result
            result = self.cache[signature]
            field = result["field"]
            if result["widths"] != widths or adaptive:
                region_key = (signature, t, widths, adaptive)
                if region_key not in self.region_cache:
                    plan = result["plan"]
                    j = plan["times"].index(t - 1)
                    frame = field["frames"][j]
                    rows = [list(o) for o in frame["objects"]]
                    gaps = {} if adaptive else None
                    zones = region_signal.apertures(
                        region_signal.saved_contours(rows),
                        plan,
                        geometry.SIDE,
                        widths,
                        frame.get("neighbourOutlines", ()),
                        gaps=gaps,
                    )
                    for o in rows:
                        o[25] = {}
                    for channel in plan["channels"]:
                        check()
                        status = plan["availability"][j][channel]
                        raw = None if status else data.plane(plan["scene"], source.z, t - 1, channel)
                        for o in rows:
                            signal = o[13].get(channel) or o[13].get(str(channel))
                            o[25][channel] = region_signal.measure(raw, zones.get(o[0]), signal[2], status)
                    self.region_cache[region_key] = dict(frame, objects=rows)
                    if gaps:
                        self.region_cache[region_key]["regionGaps"] = gaps
                    if len(self.region_cache) > 3:
                        self.region_cache.pop(next(iter(self.region_cache)))
                field = dict(
                    field,
                    frames=[
                        self.region_cache[region_key] if fr["sourceFrame"] == t else fr
                        for fr in field["frames"]
                    ],
                )
            return dict(field=field, image=result["images"].get(t), frame=t, side=result["side"])
