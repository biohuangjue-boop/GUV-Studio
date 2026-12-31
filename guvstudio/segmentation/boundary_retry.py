"""Recheck a missing outer-edge measurement, without inventing a detection or replacing a valid size."""

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.core.runtime import completed_jobs
from guvstudio.imaging.sources import source_data, spatial_scale, tracking_channel
from guvstudio.segmentation.boundary import _longest_gap, _refine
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


def retry(raw, obj, radius, scale, unit, *, filled=False):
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
    # Retain the original temporal retry for bracketed gaps. In the filled-disk
    # pass use two radius-scaled filters, then verify the edge on unfiltered data.
    sigma_px = float(np.clip(0.05 * radius * scale, 0.85, 1.65))
    for sigma in ((sigma_px, 1.5 * sigma_px) if filled else (0, 0.65, 1.0)):
        pixels = image if not sigma else cv2.GaussianBlur(image, (0, 0), sigma)
        fit = _refine(pixels, seed, scale, unit, False, "disk")
        if fit["edge_status"] != LANDMARK or fit["edge_support"] < (0.70 if filled else 0.84):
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
    limit = max(2.5, 0.08 * radius * scale) if filled else max(1.6, 0.06 * radius * scale)
    if abs(first["r"] / second["r"] - 1) > 0.04 or np.percentile(difference, 90) * scale > limit:
        return None
    poly = (first["poly"] + corner / scale).astype("float32")
    result = dict(obj, poly=poly, area=first["area"], d=first["d"], r=first["r"],
                  edge_status=LANDMARK, edge_support=first["edge_support"],
                  boundaryRetry=dict(method="filled_outer" if filled else "native_outer", extraSigmaPx=sigma))
    result["centers"] = measure_centers(result, max(raw.shape), SIDE)
    return result


def _disk_evidence(raw, obj, scale):
    """Verify a filled disk on native pixels, independently of the smoothed fit scores."""
    center = (_center(obj) + 0.5) * scale - 0.5
    radius = obj["r"] * scale
    contour = (obj["poly"] + 0.5) * scale - 0.5
    radial = np.linalg.norm(contour - center, axis=1)
    if np.percentile(abs(radial / radius - 1), 90) > 0.15:
        return False
    # Use distinct native pixels, not repeated subpixel samples, for local contrast.
    width = np.clip(0.14 * radius, 2, 6)
    margin = 1.5 * width
    lo = np.floor(contour.min(0) - margin).astype(int)
    hi = np.ceil(contour.max(0) + margin).astype(int)
    if np.any(lo < 0) or np.any(hi >= raw.shape[::-1]):
        return False
    yy, xx = np.ogrid[lo[1]:hi[1]+1, lo[0]:hi[0]+1]
    x, y = xx - center[0], yy - center[1]
    pixels = raw[lo[1]:hi[1]+1, lo[0]:hi[0]+1]
    distance = np.hypot(x, y)
    ring = abs(distance - radius) < np.max(abs(radial - radius)) + margin
    iy, ix = np.nonzero(ring)
    turns = np.arctan2(y[iy, 0], x[0, ix]) / (2 * np.pi) % 1
    # _refine returns a uniform angular grid starting at the positive x axis.
    offset = distance[ring] - np.interp(turns * len(radial), np.arange(len(radial)), radial, period=len(radial))
    n = int(np.clip(2 * np.pi * radius / 8, 12, 36))
    bins = (turns * n).astype(int)
    values = pixels[ring].astype(float)

    def moments(mask):
        indices, v = bins[mask], values[mask]
        count = np.bincount(indices, minlength=n)
        denom = np.maximum(1, count)
        mean = np.bincount(indices, weights=v, minlength=n) / denom
        var = np.bincount(indices, weights=v * v, minlength=n) / denom - mean**2
        return count, mean, np.maximum(0, var) / denom

    ni, inside, vi = moments((offset < -0.5 * width) & (offset >= -margin))
    no, outside, vo = moments((offset > 0.5 * width) & (offset <= margin))
    drop = inside - outside
    contrast = np.median(drop)
    if contrast <= 0 or np.percentile(drop, 15) < 0.2 * contrast:
        return False
    # A bright exterior sector can continue into an adjacent object.
    if np.max(outside) > np.median(outside) + 0.70 * contrast:
        return False
    if np.mean(pixels[distance < 0.65 * radius]) < np.median(outside) + 0.5 * contrast:
        return False
    # A bright spot alone cannot establish that a disk is filled. Check substantial
    # sectors of its interior as well, independently of the fitted contour.
    core = (distance > 0.30 * radius) & (distance < 0.72 * radius)
    rows, cols = np.nonzero(core)
    angles = np.arctan2(y[rows, 0], x[0, cols]) / (2 * np.pi) % 1
    sectors = (angles * 24).astype(int)
    levels = np.bincount(sectors, weights=pixels[core], minlength=24) / np.maximum(
        1, np.bincount(sectors, minlength=24)
    )
    if np.percentile(levels, 10) < np.median(outside) + 0.3 * contrast:
        return False
    # Sector coverage is an engineering check, not a statistical significance test.
    good = (ni >= 4) & (no >= 4) & (drop >= np.maximum(0.25 * contrast, 2 * np.sqrt(vi + vo + 1)))
    return good.mean() >= 0.75 and _longest_gap(good) <= n / 8


def recheck_disks(raw, objects, scale, unit):
    """Second pass for missing, near-round, filled outer edges after identity assignment."""
    if not objects:
        return objects
    centers = np.array([_center(o) for o in objects])
    radii = np.array([o["r"] for o in objects])
    results = list(objects)
    for i, obj in enumerate(objects):
        if (obj.get("edge_status") != "粗轮廓待复核" or obj.get("open_status") == "ambiguous"
                or "freeOutline" in obj or "recovery_evidence" in obj or obj.get("contactSplit")
                or obj["r"] * scale < 10):
            continue
        radius = obj["r"]
        if obj.get("poly") is not None:
            rr = np.linalg.norm(np.asarray(obj["poly"]).reshape(-1, 2) - centers[i], axis=1)
            if not rr.size or np.percentile(abs(rr / radius - 1), 90) > 0.20:
                continue
        distances = np.linalg.norm(centers - centers[i], axis=1)
        distances[i] = np.inf
        if np.any((radii > 0.25 * radius) & (distances < 0.96 * (radius + radii))):
            continue
        fit = retry(raw, obj, radius, scale, unit, filled=True)
        if fit is not None and _disk_evidence(raw, fit, scale):
            results[i] = fit
    return results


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
            # A reproducible two-sided measurement has priority over a single
            # frame rescue. Never let either kind of rescue seed the next one.
            obj = obj.pop("_before_filled", obj)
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
