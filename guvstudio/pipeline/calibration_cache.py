"""Local, bounded calibration results identified by the exact inputs to tune_field."""

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from guvstudio.project.registry import local_folder


def location(plan, options, manual, sampled, data, cancel, *, prior=None):
    source = plan["source"]
    locator = plan["locator"]
    settings = asdict(options)
    # These control scheduling, reporting, or steps after detector calibration.
    for name in ("workers", "frame_limit", "scene_limit", "region_widths", "tracking_profile"):
        settings.pop(name, None)
    meta = {
        "algorithm": "GUV-1.46-calibration-v1",
        "field": plan["key"],
        "scene": plan["scene"],
        "locator": locator,
        "channel": data.channel_names[locator],
        "z": source.z,
        "trackingDye": source.membrane,
        "pixelSize": source.pixel_um,
        "shape": [plan["height"], plan["width"]],
        "samples": sampled,
        "manual": manual,
        "settings": settings,
    }
    if prior is not None:
        # The prior changes both the challenger tests and which calibration wins.
        # Timing and replay annotations describe the run, not its evidence.
        annotations = {"seconds", "originalSeconds", "exactCache", "replaySource"}
        meta["prior"] = {key: value for key, value in prior.items() if key not in annotations}
    digest = hashlib.sha256(json.dumps(meta, sort_keys=True, ensure_ascii=True).encode())
    for t in sampled:
        cancel()
        plane = np.ascontiguousarray(data.plane(plan["scene"], source.z, t, locator))
        digest.update(str((plane.shape, plane.dtype.str)).encode("ascii"))
        digest.update(memoryview(plane).cast("B"))
    folder = local_folder("校准缓存")
    return folder / (digest.hexdigest() + ".json")


def read(path):
    try:
        if path.stat().st_size > 2_000_000:
            return None
        record = json.loads(path.read_bytes())
        body = record["audit"]
        if (
            hashlib.sha256(body.encode("utf8")).hexdigest() != record["sha256"]
            or record["input"] != path.stem
        ):
            return None
        return json.loads(body)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def write(path, audit):
    temporary = None
    try:
        body = json.dumps(audit, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        if len(body.encode("utf8")) > 900_000:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            json.dump(
                {
                    "input": path.stem,
                    "audit": body,
                    "sha256": hashlib.sha256(body.encode("utf8")).hexdigest(),
                },
                out,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        os.replace(temporary, path)
        # Multi-field acquisitions use one small record per field.
        entries = [(entry.stat(), entry) for entry in path.parent.glob("[0-9a-f]" * 64 + ".json")]
        entries.sort(key=lambda item: item[0].st_mtime_ns, reverse=True)
        retained_bytes = 0
        for index, (stat, entry) in enumerate(entries):
            retained_bytes += stat.st_size
            if index >= 512 or retained_bytes > 40 * 1024**2:
                entry.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
