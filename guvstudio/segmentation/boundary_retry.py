"""Recheck a missing outer-edge measurement, without inventing a detection or replacing a valid size."""

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.core.runtime import completed_jobs
from guvstudio.imaging.sources import source_data, spatial_scale, tracking_channel
from guvstudio.segmentation.boundary import _refine
from guvstudio.segmentation.centers import measure_centers

LANDMARK = "原图强度边缘"


def _center(o):
    return np.array([o["x"], o["y"]], dtype=float)


def _seed(left, middle, right, scale):
    """Only short holes between independent measurements of the SAME landmark."""
    if middle.get("edge_status") != "粗轮廓待复核":
        return None
    if any(o.get("open_status") == "ambiguous" or "recovery_evidence" in o for o in (left, middle, right)):
        return None
    if any(o.get("edge_status") != LANDMARK or o.get("boundaryRetry") for o in (left, right)):
        return None
    r = (left["r"] + right["r"]) / 2
    if r * scale < 7 or abs(left["r"] - right["r"]) > 0.16 * r or abs(middle["r"] - r) > 0.38 * r:
        return None
    if any(np.linalg.norm(_center(o) - _center(middle)) > 0.30 * r for o in (left, right)):
        return None
    if np.linalg.norm((_center(left) + _center(right)) / 2 - _center(middle)) > 0.18 * r:
        return None
    # Rods and elongated or fragmented objects must never be converted into circles.
    for o in (left, right):
        poly = o.get("poly")
        if poly is None or len(poly) < 6:
            return None
        radii = np.linalg.norm(np.asarray(poly).reshape(-1, 2) - _center(o), axis=1)
        if np.percentile(abs(radii / o["r"] - 1), 90) > 0.15:
            return None
    return float(r)


def retry(raw, obj, radius, scale, unit):
    """Radius only starts the search. Both fits must find the same edge on current pixels."""
    center = (_center(obj) + 0.5) * scale - 0.5
    pad = int(np.ceil(1.40 * radius * scale)) + 14
    corner = np.maximum(0, np.floor(center).astype(int) - pad)
    x, y = corner
    image = raw[y : int(center[1]) + pad + 1, x : int(center[0]) + pad + 1].astype("float32")
    if not image.size or not np.isfinite(image).all():
        return None
    seed = dict(obj, x=obj["x"] - x / scale, y=obj["y"] - y / scale, r=radius, poly=None)
    fits = []
    # Native, then modest denoising for sparse rings. The second successful
    # scale checks reproducibility; only one measured polygon enters statistics.
    for sigma in (0, 0.65, 1.0):
        pixels = image if not sigma else cv2.GaussianBlur(image, (0, 0), sigma)
        fit = _refine(pixels, seed, scale, unit, False, "disk")
        if fit["edge_status"] != LANDMARK or fit["edge_support"] < 0.84:
            continue
        if abs(fit["r"] / radius - 1) > 0.12:
            continue
        fits.append((fit, sigma))
        if len(fits) == 2:
            break
    if len(fits) < 2:
        return None
    (first, sigma), (second, _) = fits
    difference = np.linalg.norm(first["poly"] - second["poly"], axis=1)
    if abs(first["r"] / second["r"] - 1) > 0.04 or np.percentile(difference, 90) * scale > max(1.6, 0.06 * radius * scale):
        return None
    poly = (first["poly"] + corner / scale).astype("float32")
    result = dict(obj, poly=poly, area=first["area"], d=first["d"], r=first["r"],
                  edge_status=LANDMARK, edge_support=first["edge_support"],
                  boundaryRetry=dict(method="native_outer", extraSigmaPx=sigma))
    result["centers"] = measure_centers(result, max(raw.shape), SIDE)
    return result


def _frame(source, scene, time, rows):
    raw = source_data(source).plane(scene, source.z, time, tracking_channel(source))
    scale = max(raw.shape) / SIDE
    return [(i, retry(raw, obj, r, scale, spatial_scale(source))) for i, obj, r in rows]


def retry_missing(pool, tracks, plan, cancel, limit):
    times = plan["times"]
    by_time = {}
    # Snapshot requests before measuring. Recovered edges cannot authorize another retry.
    for i, track in enumerate(tracks):
        cancel()
        for t, obj in track.items():
            if t - 1 not in track or t + 1 not in track or times[t + 1] - times[t - 1] != 2:
                continue
            r = _seed(track[t - 1], obj, track[t + 1], plan["size"] / SIDE)
            if r is not None:
                by_time.setdefault(t, []).append((i, obj, r))
    audit = dict(version=1, requested=sum(map(len, by_time.values())), measured=0)
    plan["localRecovery"]["boundaryRetry"] = audit
    jobs = ((t, (plan["source"], plan["scene"], times[t], rows), {}) for t, rows in sorted(by_time.items()))
    for t, results in completed_jobs(pool, limit, _frame, jobs, cancel):
        for i, result in results:
            if result is not None:
                tracks[i][t] = result
                audit["measured"] += 1
