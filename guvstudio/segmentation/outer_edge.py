"""Measure an explicitly requested exterior on independently detected closed shapes."""

import cv2
import numpy as np
from scipy.spatial import cKDTree

from guvstudio.segmentation.outline_profile import outer_measurement


def _wide_band(raw, obj, scale, unit, nearest):
    """A thick fluorescent band may be wider than the local normal search.

    Use only round, inner-edge detections. Require a single coherent bright
    ridge, then fit the falling flank on the original pixels, not its radius.
    """
    from guvstudio.segmentation.boundary import _refine

    if not obj["freeOutline"].startswith("原图闭合膜带内侧"):
        return None
    c = np.array([obj["x"], obj["y"]])
    r = obj["r"] * scale
    if r < 6 or r > 60 or nearest * scale < 1.4 * r:
        return None
    poly = np.asarray(obj["poly"]).reshape(-1, 2)
    radial = np.linalg.norm(poly - c, axis=1) * scale
    if np.percentile(abs(radial / r - 1), 90) > 0.23:
        return None
    p = (c + 0.5) * scale - 0.5
    reach = r + min(15.0, r)
    pad = int(np.ceil(reach)) + 6
    x, y = np.floor(p).astype(int) - pad
    if min(x, y) < 0 or x + 2 * pad >= raw.shape[1] or y + 2 * pad >= raw.shape[0]:
        return None
    patch = raw[y:y + 2 * pad + 1, x:x + 2 * pad + 1].astype("float32")
    blur = cv2.GaussianBlur(patch, (0, 0), 0.9)
    residual = patch - blur
    noise = max(1.0, 1.48 * float(np.median(abs(residual - np.median(residual)))))
    angles = np.arange(96) * np.pi / 48
    offsets = np.arange(0.65 * r, reach + 4, .5)
    grid = p - (x, y) + np.c_[np.cos(angles), np.sin(angles)][:, None] * offsets[None, :, None]
    v = cv2.remap(blur, grid.astype("float32"), None, cv2.INTER_LINEAR)
    peaks = v.argmax(axis=1)
    rows = np.arange(len(angles))
    strength = v[rows, peaks] - np.maximum(v[:, :3].mean(1), v[:, -3:].mean(1))
    drop = v[:, :-4] - v[:, 4:]
    fall = np.where(offsets[None, 2:-2] > offsets[peaks, None], drop, -np.inf).argmax(axis=1)
    radii = offsets[fall + 2]
    valid = (strength >= 4 * noise) & (drop[rows, fall] >= 3 * noise) & (radii < reach)
    if valid.mean() < 0.86:
        return None
    radius = float(np.median(radii[valid]))
    supported = valid & (abs(radii - radius) < max(2.0, radius * .15))
    if supported.mean() < .84 or np.min(supported.reshape(8, 12).sum(1)) < 6:
        return None
    if radius < 1.08 * r or radius * 1.1 >= nearest * scale:
        return None
    result = _refine(raw, dict(obj, r=radius / scale, poly=None), scale, unit, False, "disk")
    if result["edge_status"] != "原图强度边缘" or result["edge_support"] < .88:
        return None
    if abs(result["r"] * scale / radius - 1) > .065:
        return None
    result["edge_status"] = "原图闭合轮廓 · 宽亮带外缘"
    return result


def measure_closed(raw, objects, scale, unit, membrane):
    from guvstudio.segmentation.boundary import _refine

    centers = np.array([(o["x"], o["y"]) for o in objects])
    distances = cKDTree(centers).query(centers, k=2)[0][:, 1]
    measured = []
    for obj, nearest in zip(objects, distances, strict=True):
        if "freeOutline" not in obj:
            measured.append(_refine(raw, obj, scale, unit, membrane, "disk"))
            continue
        outer = outer_measurement(raw, obj, scale, unit)
        if not outer:
            outer = _wide_band(raw, obj, scale, unit, nearest)
        if outer:
            measured.append({**obj, **outer})
        else:
            measured.append(dict(obj, edge_status="闭合轮廓外侧梯度证据不足", edge_support=0.0))
    return measured
