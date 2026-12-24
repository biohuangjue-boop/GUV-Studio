"""Re-identify scale-changing vesicles using the locator channel and observed edges."""

from functools import lru_cache

import cv2
import numpy as np

from guvstudio.segmentation.edge_circle import measure_edge
from guvstudio.tracking.recovery import correlation_search, near
from guvstudio.tracking.reidentification import DX, DY

SOURCE = "尺度自适应追踪"


def _xy(obj):
    return np.array([obj["x"], obj["y"]])


def _observed_edge(raw, xy, radius, polarity=None, *, blur_sigma=0):
    from guvstudio.tracking.temporal import _tracking_patch

    if radius < 4.5:
        return None
    patch = _tracking_patch(raw, xy, int(np.ceil(1.34 * radius)) + 5)
    if patch is None:
        return None
    im, corner = patch
    if blur_sigma:
        im = cv2.GaussianBlur(im, (0, 0), blur_sigma)
    edge = measure_edge(im, *(xy - corner), radius, polarity=polarity)
    if edge is None or edge[2] < 0.76:
        return None
    center, poly, support, sign = edge
    size = np.sqrt(cv2.contourArea(poly) / np.pi)
    return center + corner, size, (poly + corner).astype("float32"), sign, support


def _profile_edge(raw, obj, scale, unit, membrane, landmark):
    """Independent membrane-peak / intensity-profile landmark on a native plane."""
    from guvstudio.segmentation.boundary import _refine
    from guvstudio.segmentation.centers import measure_centers

    measured = _refine(raw, obj, scale, unit, membrane, landmark)
    name = measured["edge_status"]
    if name not in ("原图膜峰", "原图强度边缘") or measured["edge_support"] < 0.76:
        return None
    kind = "rim" if name == "原图膜峰" else "disk"
    if landmark != "auto" and kind != landmark:
        return None
    fit = measure_centers(measured, max(raw.shape), max(raw.shape) / scale)
    r = fit.get("circle_radius_px")
    if r is None or fit["circle_rmse_px"] > 0.065 * r:
        return None
    xy = np.array([fit["circle_x"], fit["circle_y"]])
    if np.linalg.norm(xy - ((_xy(obj) + 0.5) * scale - 0.5)) > 0.30 * r:
        return None
    poly = ((measured["poly"] + 0.5) * scale - 0.5).astype("float32")
    return xy, r, poly, kind, measured["edge_support"]


def _panel(raw, xy, radius, step, blur_sigma=0.0):
    # Resample only the local region. A common sampling step allows a larger
    # target to be compared against the same reference at several scales.
    half = int(np.ceil(2.35 * radius / step)) + 4
    axis = np.arange(-half, half + 1, dtype="float32") * step
    left, top = np.maximum(0, np.floor(xy + axis[0] - 2).astype(int))
    right, bottom = np.minimum(raw.shape[::-1], np.ceil(xy + axis[-1] + 3).astype(int))
    if right <= left or bottom <= top:
        return None
    crop = raw[top:bottom, left:right].astype("float32")
    if blur_sigma:
        crop = cv2.GaussianBlur(crop, (0, 0), blur_sigma)
    xx, yy = np.meshgrid(axis + float(xy[0] - left), axis + float(xy[1] - top))
    im = cv2.remap(
        crop, xx.astype("float32"), yy.astype("float32"), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    lo, hi = np.percentile(im, [1, 99.3])
    if hi <= lo:
        return None
    im -= float(lo)
    im *= float(255 / (hi - lo))
    return np.clip(im, 0, 255), np.array([half, half], dtype=float)


def _match(reference, current, radius, factor, reach):
    src, old = reference
    dst, expected = current
    extent = int(np.ceil(1.22 * radius * factor)) + 2
    axis = np.arange(-extent, extent + 1, dtype="float32") / factor
    xx, yy = np.meshgrid(axis + float(old[0]), axis + float(old[1]))
    template = cv2.remap(src, xx.astype("float32"), yy.astype("float32"), cv2.INTER_LINEAR)
    return correlation_search(
        template, dst, np.array([extent, extent], float), expected, radius * factor, reach
    )


def _texture(raw, xy, radius):
    # Removing the mean at each radius removes the common circular outline.
    extent = int(np.ceil(1.09 * radius)) + 3
    x, y = np.maximum(0, np.floor(xy - extent).astype(int))
    right, bottom = np.minimum(raw.shape[::-1], np.ceil(xy + extent + 1).astype(int))
    patch = raw[y:bottom, x:right].astype("float32")
    pattern = cv2.remap(
        patch,
        np.float32(float(xy[0] - x) + radius * DX),
        np.float32(float(xy[1] - y) + radius * DY),
        cv2.INTER_LINEAR,
    )
    centered = pattern - pattern.mean()
    # Thin membranes move slightly relative to the fitted edge when the
    # lumen grows. The inner pattern is less sensitive to that change and
    # to the rim of a neighboring vesicle.
    core = pattern[:9]
    signature = core - core.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(signature)
    if norm <= max(1e-5, 0.09 * np.linalg.norm(centered)):
        return None
    return signature.ravel() / norm


def scale_tracking(frames, tracks, plan, options, cancel):
    from guvstudio.imaging import sources as source_io
    from guvstudio.imaging.sources import spatial_scale, tracking_channel

    if len(frames) < 2 or not tracks:
        return
    scale = plan["size"] / 976
    src = plan["source"]
    unit = spatial_scale(src)
    times = plan["times"]
    elapsed = [abs(t - times[0]) for t in times]

    @lru_cache(maxsize=3)
    def raw(t):
        return source_io.source_data(src).plane(plan["scene"], src.z, times[t], tracking_channel(src))

    @lru_cache(maxsize=256)
    def anchor(i, t):
        obj = tracks[i][t]
        point = (_xy(obj) + 0.5) * scale - 0.5
        rad = obj["r"] * scale
        last_landmark = obj.get("_scale_polarity")
        if isinstance(last_landmark, str):
            found = _profile_edge(raw(t), obj, scale, unit, src.membrane is not None, last_landmark)
        else:
            found = _observed_edge(raw(t), point, rad, last_landmark)
        if found is None and rad >= 5:
            # Coarse detections can be eccentric or have picked a different
            # ridge. Establish the reference landmark on its own raw plane.
            found = _profile_edge(
                raw(t),
                obj,
                scale,
                unit,
                src.membrane is not None,
                last_landmark if isinstance(last_landmark, str) else "auto",
            )
            if found is None and not isinstance(last_landmark, str):
                from guvstudio.segmentation.circle_size import best_circle

                fit = best_circle(raw(t), obj, scale, unit, src.membrane is not None)
                circle = fit.get("centers") or {}
                if circle.get("circle_radius_px") is not None:
                    xy = np.array([circle["circle_x"], circle["circle_y"]])
                    found = _observed_edge(raw(t), xy, circle["circle_radius_px"], last_landmark)
                    if found is None:
                        x, y = (xy + 0.5) / scale - 0.5
                        recentered = dict(x=x, y=y, r=circle["circle_radius_px"] / scale, poly=None)
                        found = _profile_edge(
                            raw(t), recentered, scale, unit, src.membrane is not None, "auto"
                        )
        if found is None:
            return None
        center, radius, _, sign, _ = found
        step = max(1.0, radius / 17)
        panel = _panel(raw(t), center, radius, step)
        if panel is None:
            return None
        return center, radius, sign, step, panel, _texture(raw(t), center, radius)

    @lru_cache(maxsize=256)
    def gradual_change(i, past, sign):
        # Use a robust rate over the preceding observations, not a minimum
        # radius jump per frame. Compare the same edge polarity throughout.
        recent = [q for q in past if elapsed[past[-1]] - elapsed[q] <= 20]
        if len(recent) < 4 or elapsed[recent[-1]] - elapsed[recent[0]] < 5:
            return False
        chosen = np.linspace(0, len(recent) - 1, min(7, len(recent))).round().astype(int)
        observations = []
        for k in chosen:
            q = recent[k]
            obs = anchor(i, q)
            if obs is not None and obs[2] == sign:
                observations.append((elapsed[q], np.log(obs[1])))
            elif isinstance(sign, str):
                original = tracks[i][q]
                matched = _profile_edge(raw(q), original, scale, unit, src.membrane is not None, sign)
                if matched is None and obs is not None:
                    x, y = (obs[0] + 0.5) / scale - 0.5
                    seed = dict(x=x, y=y, r=obs[1] / scale, poly=None)
                    matched = _profile_edge(raw(q), seed, scale, unit, src.membrane is not None, sign)
                if matched is not None:
                    observations.append((elapsed[q], np.log(matched[1])))
        if len(observations) < 4:
            return False
        t0, radii = np.array(observations).T
        slopes = [
            (radii[b] - radii[a]) / (t0[b] - t0[a])
            for b in range(len(t0))
            for a in range(b)
            if t0[b] - t0[a] >= 3
        ]
        if not slopes:
            return False
        slope = np.median(slopes)
        residual = radii - slope * (t0 - t0[0])
        return (
            abs(slope) * (t0[-1] - t0[0]) >= 0.035
            and np.mean(np.sign(slopes) == np.sign(slope)) >= 0.72
            and np.median(abs(residual - np.median(residual))) <= 0.025
        )

    history = [[] for _ in tracks]
    fixed = [None] * len(tracks)
    drift = np.zeros((len(frames), 2))
    for t in range(1, len(frames)):
        cancel()
        shifts = [_xy(tr[t]) - _xy(tr[t - 1]) for tr in tracks if t in tr and t - 1 in tr]
        drift[t] = drift[t - 1] + (scale * np.median(shifts, axis=0) if len(shifts) >= 3 else 0)
    for t in range(1, len(frames)):
        cancel()
        occupied = [tr[t] for tr in tracks if t in tr]
        proposed = []
        for i, tr in enumerate(tracks):
            past = history[i]
            if t - 1 in tr:
                past.append(t - 1)
                del past[:-21]
                if tr[t - 1]["source"] != SOURCE:
                    fixed[i] = t - 1
            if t in tr or not past or frames[t]["reg"] is None:
                continue
            ref = past[-1]
            age = elapsed[t] - elapsed[ref]
            expected = (_xy(tr[ref]) + 0.5) * scale - 0.5 + drift[t] - drift[ref]
            rad = tr[ref]["r"] * scale
            # Detecting the membrane is mandatory after a long interruption.
            local = [
                o
                for o in frames[t]["objects"]
                if np.linalg.norm((_xy(o) + 0.5) * scale - 0.5 - expected)
                < max(5.0, rad * (1.55 if age > 3 else 0.73))
            ]
            if age > 6 and not local:
                continue
            if any(np.linalg.norm((_xy(o) + 0.5) * scale - 0.5 - expected) < 0.35 * rad for o in occupied):
                continue
            base = anchor(i, ref)
            if base is None:
                continue
            old, r, sign, step, panel, texture = base
            expected += old - ((_xy(tr[ref]) + 0.5) * scale - 0.5)
            trend = 0.0
            if len(past) >= 2:
                recent = past[-4:]
                rates = [
                    np.log(tr[b]["r"] / tr[a]["r"]) / (elapsed[b] - elapsed[a])
                    for a, b in zip(recent, recent[1:])
                ]
                trend = float(np.clip(np.median(rates), -0.10, 0.10))
            prediction = float(np.exp(np.clip(trend * age, -0.85, 0.85)))
            # Detections supply a location and an initial scale; the template
            # and the raw-image edge must independently support each hypothesis.
            seeds = [((_xy(o) + 0.5) * scale - 0.5, o["r"] * scale / r) for o in local]
            if age <= 6:
                seeds.append((expected, prediction))
            matches = []
            for guess, ratio in seeds:
                if not 0.38 <= ratio <= 2.65:
                    continue
                if age > 3:
                    # A twin might score just below the forward correlation
                    # cutoff or be just outside the primary search boundary.
                    # Neither is sufficient evidence for choosing its neighbor.
                    ambiguous = any(
                        0.74 * ratio * r <= o["r"] * scale <= 1.35 * ratio * r
                        and np.linalg.norm((_xy(o) + 0.5) * scale - 0.5 - guess) > 0.55 * ratio * r
                        and np.linalg.norm((_xy(o) + 0.5) * scale - 0.5 - expected)
                        < 2.65 * max(rad, ratio * r)
                        and not any(near(o, known) for known in occupied)
                        for o in frames[t]["objects"]
                    )
                    if ambiguous:
                        continue
                factors = ratio * np.array([0.88, 0.94, 1.0, 1.065, 1.14])
                target = _panel(raw(t), guess, r * max(1.0, ratio), step)
                if target is None:
                    continue
                reach = max(2, int(np.ceil(0.35 * r / step)))
                best = None
                for factor in factors:
                    m = _match(panel, target, r / step, factor, reach)
                    if m is not None and (best is None or m[1] > best[0]):
                        best = m[1], guess + (m[0] - target[1]) * step, factor
                if best is None or best[0] < 0.89:
                    continue
                score, location, k = best
                if isinstance(sign, str):
                    px, py = (location + 0.5) / scale - 0.5
                    seed = dict(x=px, y=py, r=k * r / scale, poly=None)
                    fit = _profile_edge(raw(t), seed, scale, unit, src.membrane is not None, sign)
                else:
                    fit = _observed_edge(raw(t), location, k * r, sign)
                if fit is None:
                    continue
                xy, new_r, poly, _, support = fit
                actual = new_r / r
                if (
                    np.linalg.norm(xy - location) > max(1.7, 0.14 * new_r)
                    or abs(np.log(actual / k)) > 0.11
                    or 2 * new_r * unit < options.diameter
                ):
                    continue
                reverse_panel = _panel(raw(t), xy, new_r, step)
                if reverse_panel is None:
                    continue
                back = _match(reverse_panel, panel, new_r / step, 1 / actual, reach)
                if (
                    back is None
                    or back[1] < 0.89
                    or np.linalg.norm(back[0] - panel[1]) * step > max(1.6, 0.12 * r)
                ):
                    continue
                # For a resumed chain compare the non-radial features with the
                # last anchor from ordinary tracking, so templates cannot drift
                # from one uniformly circular object onto its neighbor.
                key = anchor(i, fixed[i])
                fresh = _texture(raw(t), xy, new_r)
                similarity = (
                    None if key is None or key[-1] is None or fresh is None else float(key[-1] @ fresh)
                )
                if (similarity is not None and similarity < 0.62) or (
                    age > 3 and (similarity is None or similarity < 0.80)
                ):
                    continue
                if similarity is None and t - fixed[i] > 3:
                    if (
                        key is None
                        or np.linalg.norm(xy - (key[0] + drift[t] - drift[fixed[i]])) > 0.35 * key[1]
                    ):
                        continue
                if (
                    ref == fixed[i]
                    and abs(np.log(actual)) < 0.045
                    and abs(trend) < 0.02
                    and not gradual_change(i, tuple(past), sign)
                ):
                    continue
                if age > 3:
                    if t + 1 >= len(frames) or frames[t + 1]["reg"] is None:
                        continue
                    future = [
                        o
                        for o in frames[t + 1]["objects"]
                        if np.linalg.norm((_xy(o) + 0.5) * scale - 0.5 - (xy + drift[t + 1] - drift[t]))
                        < max(5.0, 0.48 * new_r)
                        and 0.76 < o["r"] * scale / new_r < 1.32
                    ]
                    if len(future) != 1:
                        continue
                    if any(
                        t + 1 in other and near(future[0], other[t + 1])
                        for j, other in enumerate(tracks)
                        if i != j
                    ):
                        continue
                    following = (_xy(future[0]) + 0.5) * scale - 0.5
                    next_tex = _texture(raw(t + 1), following, future[0]["r"] * scale)
                    if next_tex is None or float(next_tex @ fresh) < 0.68:
                        continue
                x, y = (xy + 0.5) / scale - 0.5
                obj = dict(
                    x=x,
                    y=y,
                    r=new_r / scale,
                    d=2 * new_r * unit,
                    area=cv2.contourArea(poly) * unit**2,
                    poly=((poly + 0.5) / scale - 0.5).astype("float32"),
                    source=SOURCE,
                    _scale_polarity=sign,
                    native_edge_support=float(support),
                    native_edge_landmark={
                        "rim": "原图膜峰",
                        "disk": "原图强度边缘",
                        -1: "原图梯度（向外变暗）",
                        1: "原图梯度（向外变亮）",
                    }[sign],
                    quality=100 * min(score, back[1]),
                    scale_tracking_evidence=(times[ref] + 1, float(actual), float(min(1.0, score, back[1]))),
                )
                if not any(near(obj, other) for other in occupied):
                    matches.append((obj["quality"], obj))
            if not matches:
                continue
            matches.sort(key=lambda m: m[0], reverse=True)
            quality, obj = matches[0]
            if any(not near(obj, other) and quality - s < 7 for s, other in matches[1:]):
                continue
            proposed.append((i, obj))
        for i, obj in proposed:
            if not any(k != i and near(obj, p) for k, p in proposed):
                tracks[i][t] = obj
