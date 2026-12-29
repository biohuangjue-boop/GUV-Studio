"""Fixed-scale local image evidence when per-detection patch scaling is unreliable."""

from math import hypot
from statistics import median

import cv2
import numpy as np

from guvstudio.core.runtime import tracking_plane
from guvstudio.tracking.local_rim_bridge import _fit, _tile


def _frame(raw, x, y, unit):
    """One scale across a proposed connection; don't rescale by a noisy detection."""
    if raw is None or raw.ndim != 2:
        return None
    h, w = raw.shape
    bounds = (67 - x / unit, 67 - y / unit, 67 + (w - 1 - x) / unit, 67 + (h - 1 - y) / unit)
    image = _tile(raw, x, y, unit)
    if image is None:
        return None
    fit = _fit(image, 24, bounds)
    if fit is None:
        return None
    support, u, v, r, polarity = fit
    if hypot(u - 67, v - 67) > 7.2 or not 18.8 <= r <= 29.2:
        return None
    patch = cv2.getRectSubPix(image, (57, 57), (float(u), float(v)))
    patch = cv2.GaussianBlur(patch.astype("float32"), (0, 0), 1.6)
    patch -= patch.mean()
    norm = float(np.linalg.norm(patch))
    if norm <= 0.01:
        return None
    return patch / norm, support, r, polarity


def verify(plan, indices, motion, a, b, minimum, check):
    """Independent evidence over the entire interval. Never writes contour coordinates."""
    if min(a.diameter, b.diameter) < 14:
        return None
    unit = (a.diameter + b.diameter) / 96
    channel = plan["locator"]
    first, last = a.frame, b.frame
    evidence = []
    for n in range(first, last + 1):
        check()
        if n not in indices or plan["availability"][indices[n]].get(channel):
            return None
        delta = (n - first) / (last - first)
        x, y = (
            (a.xy[i] - motion.drift[first][i]) * (1 - delta)
            + (b.xy[i] - motion.drift[last][i]) * delta
            + motion.drift[n][i]
            for i in (0, 1)
        )
        try:
            image = tracking_plane(plan, indices[n], channel)
        except (OSError, ValueError, KeyError, IndexError):
            return None
        item = _frame(image, x, y, unit)
        if item is None:
            # One weak intermediate frame may be left unsupported on a long run.
            # It never becomes a measurement, even when both segments are joined.
            if n in (first, last) or last - first < 5 or len(evidence) < n - first:
                return None
            continue
        evidence.append((n, *item))
    frames, patches, supports, radii, signs = zip(*evidence)
    if len(set(signs)) != 1 or min(radii) < 0.81 * max(radii) or median(supports) < 0.83:
        return None
    similarities = [float((x * y).sum()) for x, y in zip(patches, patches[1:])]
    if min(similarities) < max(0.60, minimum) or median(similarities) < max(0.74, minimum):
        return None
    return dict(
        method="continuous_rim",
        similarity=round(min(1.0, min(similarities)), 5),
        rimSupport=round(min(supports), 5),
        verifiedFrames=list(frames),
    )
