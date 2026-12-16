"""Fit circle size to native-image membrane observations."""

import cv2
import numpy as np

from guvstudio.segmentation.centers import measure_centers


def image_scale(before, after, old_xy, new_xy, radius, ratio):
    """Compare scale hypotheses independently of the fitted diameter in the new frame."""
    if radius < 5 or not 0.48 < ratio < 2.05:
        return None
    # Keep native sampling on small GUVs, cap the grid size on larger ones.
    half = min(30, max(7, int(np.ceil(radius * 1.18))))
    step = radius * 1.18 / half
    axis = np.arange(-half, half + 1, dtype="float32") * step
    dx, dy = np.meshgrid(axis, axis)
    mask = (dx * dx + dy * dy <= (1.15 * radius) ** 2).astype("float32")

    def sample(im, c, xx, yy):
        return cv2.remap(im, (c[0] + xx).astype("float32"), (c[1] + yy).astype("float32"), cv2.INTER_LINEAR)

    # Crop before conversion so repeated reviews never copy an entire native frame.
    def crop(im, c, extent):
        left, top = np.maximum(0, np.floor(c - extent).astype(int))
        right, bottom = np.minimum(im.shape[::-1], np.ceil(c + extent + 1).astype(int))
        return im[top:bottom, left:right].astype("float32"), c - [left, top]

    before, c = crop(before, np.asarray(old_xy), 1.3 * radius + 3)
    patch = sample(before, c, dx, dy)
    signal = (patch - (patch * mask).sum() / mask.sum()) * mask
    energy = float(np.sum(signal**2))
    if energy < mask.sum():
        return None
    factors = np.unique(
        np.r_[
            np.arange(max(0.55, min(0.82, ratio - 0.05)), min(1.9, max(1.19, ratio + 0.05)), 0.025),
            1.0,
            ratio,
        ]
    )
    reach = 3
    axis2 = np.arange(-half - reach, half + reach + 1, dtype="float32") * step
    ex, ey = np.meshgrid(axis2, axis2)
    after, c = crop(after, np.asarray(new_xy), factors.max() * max(axis2) + 3)
    scores = []
    for k in factors:
        area = sample(after, c, ex * k, ey * k)
        sm = cv2.matchTemplate(area, mask, cv2.TM_CCORR)
        var = cv2.matchTemplate(area * area, mask, cv2.TM_CCORR) - sm**2 / mask.sum()
        corr = cv2.matchTemplate(area, signal, cv2.TM_CCORR) / np.sqrt(energy * np.maximum(var, 1))
        y, x = np.unravel_index(corr.argmax(), corr.shape)
        scores.append(
            (float(corr[y, x]), float(k), np.asarray(new_xy) + np.array([x - reach, y - reach]) * step * k)
        )
    best = max(scores, key=lambda a: a[0])
    at_ratio = scores[int(np.argmin(abs(factors - ratio)))][0]
    return best, at_ratio


def guard_circle(raw, previous_raw, obj, prior, scale, unit, membrane):
    """Retest an abrupt jump against scale changes visible in the locating channel."""
    from guvstudio.segmentation.boundary import _refine

    if not obj["edge_status"].startswith("原图"):
        return obj
    c = obj["centers"]
    pc = prior["centers"]
    ratio = c["circle_radius_px"] / pc["circle_radius_px"]
    if abs(ratio - 1) < 0.08:
        return obj
    evidence = image_scale(
        previous_raw,
        raw,
        [pc["circle_x"], pc["circle_y"]],
        [c["circle_x"], c["circle_y"]],
        pc["circle_radius_px"],
        ratio,
    )
    if evidence is None:
        return obj
    (score, k, xy), direct = evidence
    if score < 0.89 or abs(k - ratio) < 0.065 or score - direct < 0.035:
        return obj
    # Anchor the search to the old physical landmark but fit the new image.
    r = pc["circle_radius_px"] * k / scale
    center = (xy + 0.5) / scale - 0.5
    seed = {**obj, "x": center[0], "y": center[1], "r": r, "poly": None}
    target = "rim" if "膜峰" in prior["edge_status"] else "disk"
    measured = _refine(raw, seed, scale, unit, membrane, target)
    fit = measure_centers(measured, max(raw.shape), max(raw.shape) / scale)
    note = dict(pre_review_d=obj["d"], review_scale=k, review_score=score)
    if (
        fit["circle_radius_px"] is not None
        and abs(fit["circle_radius_px"] / pc["circle_radius_px"] - k) < 0.05
        and np.linalg.norm(xy - [fit["circle_x"], fit["circle_y"]]) < max(2.0, 0.12 * r * scale)
    ):
        rad = fit["circle_radius_px"] * unit
        return {
            **measured,
            **note,
            "x": obj["x"],
            "y": obj["y"],
            "centers": fit,
            "d": 2 * rad,
            "area": np.pi * rad**2,
            "edge_status": measured["edge_status"] + " · 时序复测拟合圆",
        }
    uncertain = {**obj, **note, "edge_status": "缩放与圆尺寸冲突，待复核"}
    uncertain["centers"] = measure_centers(uncertain, max(raw.shape))
    return uncertain


def audit_circle_sequence(tracks, plan, cancel):
    from functools import lru_cache

    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale, tracking_channel

    source = plan["source"]

    @lru_cache(maxsize=5)
    def raw(t):
        return source_io.source_data(source).plane(
            plan["scene"], source.z, plan["times"][t], tracking_channel(source)
        )

    latest = {}
    for t in range(len(plan["times"])):
        cancel()
        for i, track in enumerate(tracks):
            o = track.get(t)
            if o is None or not o["edge_status"].startswith("原图"):
                continue
            last = latest.get(i)
            if last is not None and plan["times"][t] - plan["times"][last] <= 4:
                prior = track[last]
                if abs(o["d"] / prior["d"] - 1) >= 0.08:
                    o = guard_circle(
                        raw(t),
                        raw(last),
                        o,
                        prior,
                        plan["size"] / 976,
                        spatial_scale(source),
                        source.membrane is not None,
                    )
                    track[t] = o
                    if "pre_review_d" in o:
                        o["review_reference"] = last
            if o["edge_status"].startswith("原图"):
                latest[i] = t


def best_circle(raw, obj, scale, unit, membrane):
    from guvstudio.segmentation.boundary import _refine
    from guvstudio.segmentation.edge_circle import refine_edge

    # Prefer the fluorescent ridge when the locating channel contains a ring.
    # Each fallback still needs distributed boundary evidence from this image.
    outline = None

    def accept(candidate):
        nonlocal outline
        c = measure_centers(candidate, max(raw.shape), max(raw.shape) / scale)
        if outline is None and c["centroid_status"] == "已测":
            outline = candidate
        r = c["circle_radius_px"]
        if r is None:
            return None
        x, y = c["circle_x"], c["circle_y"]
        if x - r < 0 or y - r < 0 or x + r >= raw.shape[1] or y + r >= raw.shape[0]:
            return None
        return {
            **candidate,
            "d": 2 * r * unit,
            "area": np.pi * (r * unit) ** 2,
            "edge_status": candidate["edge_status"] + " · 最佳拟合圆",
            "centers": c,
        }

    first = _refine(raw, obj, scale, unit, membrane, "auto")
    measured = accept(first)
    if measured is not None:
        return measured
    alternatives = []
    for factor in (1.0, 0.87, 1.13):
        c = accept(refine_edge(raw, {**obj, "r": obj["r"] * factor}, scale, unit))
        if c is not None:
            fit = c["centers"]
            score = (
                fit["circle_rmse_px"] / fit["circle_radius_px"]
                + 0.12 * (1 - c["edge_support"])
                + 0.1 * abs(factor - 1)
            )
            alternatives.append((score, c))
    if alternatives:
        return min(alternatives, key=lambda pair: pair[0])[1]
    missing = {**obj, "edge_status": "拟合圆证据不足", "edge_support": first.get("edge_support")}
    if outline is None and obj.get("native_edge_support", 0) >= 0.70:
        candidate = {
            **obj,
            "edge_status": obj["native_edge_landmark"],
            "edge_support": obj["native_edge_support"],
        }
        if measure_centers(candidate, max(raw.shape), max(raw.shape) / scale)["centroid_status"] == "已测":
            outline = candidate
    if outline is not None:
        missing.update(measured_outline=outline["poly"], outline_landmark=outline["edge_status"])
    return missing
