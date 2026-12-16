"""Build an interactive three-frame preview using the production measurements."""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import replace
from hashlib import blake2b
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

import numpy as np
from PIL import Image

from guvstudio.core import geometry, models
from guvstudio.imaging import sources as source_io
from guvstudio.pipeline import runner
from guvstudio.segmentation import detection


class PreviewCache:
    """Keep two windows of pre-filter detections, scoped to one open dialog."""

    def __init__(self):
        self.pools = OrderedDict()
        self.lock = Lock()

    def candidates(self, raw, source, options, cancel):
        from guvstudio.selection.diameter_preview import BASE_DIAMETER

        cancel()
        pixels = np.ascontiguousarray(raw)
        key = (
            blake2b(memoryview(pixels).cast("B"), digest_size=16).digest(),
            pixels.shape,
            pixels.dtype.str,
            source.pixel_um,
            source.membrane is not None,
            options.candidate_mode,
            options.multiscale_base,
            options.sensitivity,
            options.size_filter,
            options.detection_policy if options.candidate_mode == "free_outline" else None,
            BASE_DIAMETER if options.size_filter else options.diameter,
            models.Options.samples if options.cohort_mode == "all_frames" else options.samples,
        )
        with self.lock:
            saved = self.pools.get(key)
            if saved is not None:
                self.pools.move_to_end(key)
        if saved is None:
            effective, objects, report = detection.candidate_pool(raw, source, options, cancel)
            cancel()
            # The production pipeline may annotate observations and reports after
            # enrollment. Cache an independent snapshot before that step.
            saved = (
                effective.candidate_mode,
                effective.multiscale_base,
                effective.diameter,
                deepcopy(objects),
                deepcopy(report),
            )
            with self.lock:
                self.pools[key] = saved
                self.pools.move_to_end(key)
                if len(self.pools) > 6:
                    self.pools.popitem(last=False)
            return effective, objects, report
        mode, base, diameter, objects, report = saved
        method = options.segmentation_strategy
        if mode == "free_outline" and method in ("auto", "auto_select"):
            method = "free_outline"
        return (
            replace(
                options,
                candidate_mode=mode,
                multiscale_base=base,
                diameter=diameter,
                segmentation_strategy=method,
            ),
            deepcopy(objects),
            deepcopy(report),
        )


def compute(
    source, options, source_number=1, progress=lambda *args: None, stopped=lambda: False, *, cache=None
):
    """Return independent image and contour data, leaving no preview in the output folder."""
    if stopped():
        raise models.Cancelled("已取消预览")
    options.validate()
    short = replace(options, scene_limit=1, frame_limit=min(3, options.frame_limit or 3))
    localization = []

    def capture(plan, frames, tracks):
        localization.extend({} for _ in frames)
        for index, track in enumerate(tracks):
            guv = geometry.track_guv_id(plan, index)
            for t, obj in track.items():
                poly = obj.get("poly")
                if poly is not None:
                    localization[t][guv] = poly.flatten().astype(float).round(2).tolist()

    def collect(field, stage):
        scale = geometry.SIDE / field["native"]
        size = tuple(max(1, round(field[key] * scale)) for key in ("width", "height"))
        frames = []
        for t, frame in enumerate(field["frames"]):
            if stopped():
                raise models.Cancelled("已取消预览")
            image = None
            if field["locator"] in frame["images"]:
                file = stage / "frames" / field["key"] / f"{t + 1:02}_c{field['locator']}.webp"
                with Image.open(file) as saved:
                    image = saved.crop((0, 0, *size)).convert("L")
            objects = []
            for obj in frame["objects"]:
                center = obj[17]
                measured_center = None
                if center["x"] is not None and center["y"] is not None:
                    measured_center = tuple((center[k] + 0.5) * scale - 0.5 for k in ("x", "y"))
                objects.append(
                    dict(
                        id=obj[0],
                        x=(obj[1] + 0.5) * scale - 0.5,
                        y=(obj[2] + 0.5) * scale - 0.5,
                        outline=localization[t].get(obj[0]),
                        area_outline=(obj[21] or obj[10]) if obj[19] is not None else None,
                        area=obj[19],
                        diameter=obj[20],
                        core_radius=obj[3] * scale / field["pixelScale"],
                        intensity=obj[5],
                        uncertain=obj[8] == "身份待定",
                        center=measured_center,
                    )
                )
            counts = field["openFrameCounts"][t] if field["openFrameCounts"] else {}
            frames.append(
                dict(
                    number=frame["sourceFrame"],
                    image=image,
                    objects=objects,
                    candidates=frame["candidates"],
                    located=len(objects),
                    measurable=sum(o["area"] is not None for o in objects),
                    duplicates=counts.get("duplicates"),
                    provisional=counts.get("provisional"),
                )
            )
        return dict(
            frames=frames,
            width=size[0],
            height=size[1],
            unit=field["spatialUnit"],
            signal_unit=field["signalUnit"],
            primary=field["egfpLabel"],
            channel=source_io.source_data(source).channel_names[field["locator"]],
            seed=field["seedFrame"],
            label=field["label"],
            cohort=len(field["cohort"]),
            mode=field["cohortMode"],
        )

    with TemporaryDirectory(prefix="GUV_preview_") as tmp:
        from guvstudio.pipeline.request import Preview, RunRequest

        preview = Preview(result=collect, candidate_pool=cache.candidates if cache is not None else None)
        return runner.run(
            [source],
            short,
            Path(tmp),
            progress,
            stopped,
            first_source_number=source_number,
            preflight_capture=capture,
            preview_window=True,
            request=RunRequest(preview=preview),
        )
