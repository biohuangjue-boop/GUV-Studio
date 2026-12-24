"""Localize a dense brightfield outline at the transition, not the outer halo."""

import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d

from guvstudio.segmentation.outline_profile import _normals, _sample_outline


def _smooth(x, sigma):
    return gaussian_filter1d(x, sigma, axis=0, mode="wrap")


def refine_transition(row, smooth, noise, minimum):
    """Follow a coherent signed gradient ridge near the measured contour.

    Only nearby peaks are eligible. Never use the absolute area observed on
    another channel, a reference mask or a preset radius as a fitting target.
    """
    poly = row["poly"]
    p = _sample_outline(poly)
    if len(p) < 32:
        return False
    normal = _normals(_smooth(p, 1.4))
    if cv2.contourArea(poly, oriented=True) > 0:
        normal *= -1
    # The signed transition between the dark and bright bands is more stable
    # than the outer edge of a halo. Sample on the full-resolution image.
    offsets = np.arange(-4, 4.01, 0.5)
    probes = np.float32(p[:, None] + normal[:, None] * offsets[None, :, None])
    z = cv2.remap(smooth, probes, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    g = _smooth(z[:, 4:] - z[:, :-4], 1.25)
    if np.median(g[:, 6]) < 0:
        g *= -1
    k = np.argmax(g, axis=1)
    ix = np.arange(len(p))
    middle = g[ix, k]
    valid = (k > 0) & (k < g.shape[1] - 1) & (middle > noise * 0.42)
    if valid.mean() < 0.82:
        return False
    # Quadratic peak estimate. Reject unstable arc segments instead of
    # extrapolating from their neighbours across a gap.
    u = np.clip(k, 1, g.shape[1] - 2)
    left, right = g[ix, u - 1], g[ix, u + 1]
    shift = (k - 6) * 0.5 + 0.25 * (right - left) / np.maximum(2 * middle - left - right, 1e-6)
    shift = np.where(valid, np.clip(shift, -2, 2), 0.0)
    step = _smooth(shift, 1.2)
    if np.mean(np.abs(step - shift) > 0.75) > 0.12:
        return False
    # Preserve high-curvature tips. Limit tangential smoothing to the raster
    # staircase, and veto folds, large changes and movement out of frame.
    refined = np.float32(_smooth(p + step[:, None] * normal, 0.55))
    segments = np.roll(refined, -1, axis=0) - refined
    along = np.roll(p, -1, axis=0) - p
    if (np.sum(segments * along, axis=1) < 0.08).any():
        return False
    x, y, w, h = cv2.boundingRect(refined)
    if min(x, y) < 1 or x + w >= smooth.shape[1] or y + h >= smooth.shape[0]:
        return False
    area = cv2.contourArea(refined)
    if not max(minimum, 0.84 * row["area"]) <= area <= 1.18 * row["area"]:
        return False
    if area < 0.71 * cv2.contourArea(cv2.convexHull(refined)):
        return False
    m = cv2.moments(refined)
    row.update(
        poly=refined,
        box=(x, y, x + w, y + h),
        area=area,
        xy=np.array([m["m10"], m["m01"]]) / area,
        measuredTransition=True,
    )
    return True


def refine_dense(raw, objects, noise, minimum, cancel):
    # A validated separating seam is shared by two neighboring masks.
    # Do not move either side independently onto the other cell.
    dense = [row for row in objects if row["kind"] == "dense" and row.get("conflictAction") != "split"]
    if not dense:
        return
    smooth = cv2.GaussianBlur(raw.astype(np.float32, copy=False), (0, 0), 0.9)
    for i, row in enumerate(dense):
        if i % 32 == 0:
            cancel()
        refine_transition(row, smooth, noise, minimum)
