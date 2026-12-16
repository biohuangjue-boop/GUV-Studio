"""Convert raw image planes for the review viewer only."""

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.imaging import sources as source_io


def resize_plane(raw):
    h, w = raw.shape
    native = max(w, h)
    dims = (max(1, round(w * SIDE / native)), max(1, round(h * SIDE / native)))
    down = cv2.resize(
        raw.astype("float32"), dims, interpolation=cv2.INTER_AREA if native >= SIDE else cv2.INTER_LINEAR
    )
    layer = np.zeros((SIDE, SIDE), "float32")
    layer[: dims[1], : dims[0]] = down
    return layer, down.shape, native


def preview_bounds(plan):
    source = plan["source"]
    data = source_io.source_data(source)
    bounds = {}
    for c in plan["images"]:
        valid = [i for i, status in enumerate(plan["availability"]) if status[c] is None]
        if not valid:
            continue
        samples = []
        for i in sorted({valid[0], valid[len(valid) // 2], valid[-1]}):
            raw = data.plane(plan["scene"], source.z, plan["times"][i], c)
            samples.append(raw[::8, ::8].ravel())
        bounds[c] = np.percentile(np.concatenate(samples), [2, 99.6])
    return bounds


def displayed(image, bounds):
    low, high = bounds
    return np.uint8(255 * np.clip((image - low) / max(1, high - low), 0, 1) ** 0.67)
