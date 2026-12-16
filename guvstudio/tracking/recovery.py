"""Recover fixed-cohort observations from measured, locally matched image features."""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter

ANGLES = np.arange(72) * 2 * np.pi / 72
RAYS = np.column_stack((np.cos(ANGLES), np.sin(ANGLES))).astype("float32")


def center(obj):
    return (np.array([obj["x"], obj["y"]], dtype=float) - 0.5) / 2


def correlation_search(previous, current, old_xy, expected, radius, distance):
    """Masked zero-mean NCC, restricted to the vesicle and its immediate rim."""
    extent = max(4, int(np.ceil(radius * 1.17)))
    span = 2 * extent + 1
    rows, cols = np.ogrid[-extent : extent + 1, -extent : extent + 1]
    mask = (rows**2 + cols**2 <= extent**2).astype("float32")
    n = mask.sum()
    pattern = cv2.getRectSubPix(previous, (span, span), tuple(old_xy))
    template = (pattern - (mask * pattern).sum() / n) * mask
    energy = (template**2).sum()
    if energy < n * 2.5**2:
        return None
    search_span = span + 2 * distance
    patch = cv2.getRectSubPix(current, (search_span, search_span), tuple(expected))
    total = cv2.matchTemplate(patch, mask, cv2.TM_CCORR)
    variance = cv2.matchTemplate(patch * patch, mask, cv2.TM_CCORR) - total**2 / n
    scores = cv2.matchTemplate(patch, template, cv2.TM_CCORR) / np.sqrt(np.maximum(variance, 1) * energy)
    y, x = np.unravel_index(scores.argmax(), scores.shape)
    correlation = float(scores[y, x])
    if correlation < 0.72:
        return None
    yy, xx = np.ogrid[: scores.shape[0], : scores.shape[1]]
    other = (yy - y) ** 2 + (xx - x) ** 2 >= max(2.5, 0.47 * radius) ** 2
    if other.any() and np.max(scores[other]) > correlation - 0.055:
        return None
    return expected + np.array([x - distance, y - distance]), correlation


def frame_drift(previous, current):
    """Estimate field translation between consecutive observations."""
    p = previous - cv2.GaussianBlur(previous, (0, 0), 7)
    q = current - cv2.GaussianBlur(current, (0, 0), 7)
    window = cv2.createHanningWindow((p.shape[1], p.shape[0]), cv2.CV_32F)
    shift, score = cv2.phaseCorrelate(p, q, window)
    motion = np.linalg.norm(shift)
    if score <= 0.25 or motion >= 35:
        return None
    if motion > 1.8:
        # A disappearing target next to a look-alike can create a strong phase
        # peak in an otherwise empty field. Confirm drift in separated regions.
        transform = np.float32([[1, 0, shift[0]], [0, 1, shift[1]]])
        aligned = cv2.warpAffine(p, transform, (p.shape[1], p.shape[0]))
        confirmations = 0
        for r in range(3):
            for c in range(3):
                sub = np.s_[
                    r * p.shape[0] // 3 + 12 : (r + 1) * p.shape[0] // 3 - 12,
                    c * p.shape[1] // 3 + 12 : (c + 1) * p.shape[1] // 3 - 12,
                ]
                a, b = aligned[sub], q[sub]
                if np.mean(abs(a) > 2) < 0.025 or np.mean(abs(b) > 2) < 0.025:
                    continue
                correlation = np.mean(a * b) / max(1.0, np.sqrt(np.mean(a * a) * np.mean(b * b)))
                confirmations += int(correlation > 0.65)
        if confirmations < 3:
            return None
    return np.asarray(shift)


def radial_contour(image, xy, radius, plan, min_diameter):
    """Measure the outer falling edge along rays, requiring distributed angular support."""
    radii = np.arange(max(1.4, 0.72 * radius), 1.32 * radius + 0.22, 0.22, dtype="float32")
    if len(radii) < 5:
        return None
    delta = np.clip(0.12 * radius, 0.7, 1.4)

    def ring_samples(rs):
        xs = (xy[0] + rs[:, None] * RAYS[:, 0]).astype("float32")
        ys = (xy[1] + rs[:, None] * RAYS[:, 1]).astype("float32")
        return cv2.remap(image, xs, ys, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    edge = ring_samples(radii - delta) - ring_samples(radii + delta)
    edge = gaussian_filter1d(edge, 0.8, axis=1, mode="wrap")
    # The radius prior breaks ties between nearby ridges. The current image must
    # still supply an edge on both sides of the vesicle and in every quadrant.
    indices = np.argmax(edge - 0.45 * abs(radii[:, None] - radius), axis=0)
    strength = edge[indices, np.arange(len(RAYS))]
    supported = (strength > 3.0) & (indices > 0) & (indices < len(radii) - 1)
    if supported.mean() < 0.68 or supported.reshape(4, -1).mean(axis=1).min() < 0.30:
        return None
    measured = radii[indices]
    good = np.flatnonzero(supported)
    filled = np.interp(np.arange(len(RAYS)), good, measured[good], period=len(RAYS))
    radial = gaussian_filter1d(median_filter(filled, size=3, mode="wrap"), 1.3, mode="wrap")
    if np.percentile(abs(radial - np.median(radial)), 75) > max(0.19 * radius, 1.0):
        return None
    poly = (2 * (xy + radial[:, None] * RAYS) + 0.5).astype("float32")
    side = 2 * image.shape[1]
    width, height = (plan[k] * side / plan["size"] for k in ("width", "height"))
    if poly.min() < 1 or poly[:, 0].max() >= width - 2 or poly[:, 1].max() >= height - 2:
        return None
    area = cv2.contourArea(poly)
    r = float(np.sqrt(area / np.pi))
    scale = (plan["source"].pixel_um or 1.0) * plan["size"] / side
    if 2 * r * scale < min_diameter or not 0.79 < r / (2 * radius) < 1.24:
        return None
    return dict(
        x=float(2 * xy[0] + 0.5),
        y=float(2 * xy[1] + 0.5),
        r=r,
        d=2 * r * scale,
        area=area * scale**2,
        poly=poly,
        source="图像匹配寻回",
        quality=float(np.median(strength)),
    )


def near(a, b):
    return np.hypot(a["x"] - b["x"], a["y"] - b["y"]) < 0.75 * min(a["r"], b["r"])


def recover_tracks(frames, tracks, plan, options, cancel):
    """Add independently measured observations to existing IDs, retaining missing values on ambiguity."""
    if len(frames) < 2 or not tracks:
        return
    # Keep a bounded history of images. Even very long stacks only need a
    # handful of frames to test forward and reverse patch matches.
    history = {}
    original = [set(track) for track in tracks]
    offsets = {0: np.zeros(2)}
    last = [0] * len(tracks)
    trusted = [0] * len(tracks)
    for t, frame in enumerate(frames):
        cancel()
        image = frame["reg"]
        if image is None:
            continue
        image = image.astype("float32")
        history[t] = image
        if not t:
            continue
        previous = history.get(t - 1)
        shift = frame_drift(previous, image) if previous is not None else None
        offsets[t] = offsets.get(t - 1, np.zeros(2)) + (shift if shift is not None else 0)
        occupied = [tr[t] for tr in tracks if t in tr]
        proposals = []
        for i, hits in enumerate(tracks):
            if t in original[i]:
                last[i] = trusted[i] = t
                continue
            old = last[i]
            gap = t - old
            if gap > 5 or old not in history:
                continue
            anchor = hits[old]
            xy = center(anchor)
            radius = anchor["r"] / 2
            if radius < 2.7:
                continue
            expected = xy + offsets[t] - offsets[old]
            reach = max(3, min(8, int(np.ceil(0.50 * radius + 1))))
            result = correlation_search(history[old], image, xy, expected, radius, reach)
            if result is None:
                continue
            candidate, score = result
            if gap > 1 and (score < 0.84 or np.linalg.norm(candidate - expected) > 0.40 * radius + 1):
                continue
            reverse = correlation_search(image, history[old], candidate, xy, radius, reach)
            if reverse is None or np.linalg.norm(reverse[0] - xy) > 1.6:
                continue
            # A chain of local matches also has to resemble an earlier
            # observation. This limits progressive motion onto a neighboring rim.
            check = trusted[i]
            if old != check and check in history:
                anchor_check = correlation_search(
                    history[check], image, center(hits[check]), candidate, hits[check]["r"] / 2, 2
                )
                if anchor_check is None or np.linalg.norm(anchor_check[0] - candidate) > 1.6:
                    continue
            close = [
                o for o in frame["objects"] if np.linalg.norm(center(o) - candidate) < max(2.0, 0.45 * radius)
            ]
            if len(close) > 1:
                continue
            measured = None
            if close:
                o = close[0]
                if 0.80 < o["r"] / anchor["r"] < 1.25 and np.linalg.norm(center(o) - candidate) < max(
                    1.6, 0.27 * radius
                ):
                    measured = {**o, "source": "图像匹配寻回"}
            elif options.fit_membrane and plan["source"].membrane is not None:
                measured = radial_contour(image, candidate, radius, plan, options.diameter)
            if measured is not None and not any(near(measured, o) for o in occupied):
                proposals.append((i, measured))
        for i, obj in proposals:
            if any(i != j and near(obj, other) for j, other in proposals):
                continue
            tracks[i][t] = obj
            last[i] = t
            if t - trusted[i] >= 9:
                trusted[i] = t
        for index in list(history):
            if index < t - 10:
                del history[index]
