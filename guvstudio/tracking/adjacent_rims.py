"""Resolve two *new* measurements that touch but have separate centers.

A coincidence of extrapolated outlines is insufficient. Check a transverse
strip on the native locator image for an intervening crest and two darker
interiors. This rule never overrides an existing detection or a template.
"""

import cv2
import numpy as np

from guvstudio.core.disk_overlap import overlap_fraction

_ALONG = np.linspace(0, 1, 65, dtype=np.float32)
_ACROSS = np.linspace(-0.25, 0.25, 7, dtype=np.float32)


def separator(raw, p, q, r, s):
    """Number of parallel transects (out of seven) with a supported separator."""
    if raw is None:
        return 0
    p, q = np.float32(p), np.float32(q)
    delta = q - p
    d = np.linalg.norm(delta)
    if d < 1 or min(r, s) <= 0:
        return 0
    across = np.float32([-delta[1], delta[0]]) * min(r, s) / d
    grid = p + delta * _ALONG[None, :, None] + across * _ACROSS[:, None, None]
    raw_values = cv2.remap(raw, np.float32(grid), None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    low, high = np.percentile(raw_values, (2, 98))
    if not np.isfinite([low, high]).all() or high - low < 5:
        return 0
    rel = np.sqrt(np.clip((raw_values.astype("float32") - low) / (high - low) + 0.04, 0.04, 1.3))
    smooth = cv2.GaussianBlur(rel, (7, 3), 1.45, sigmaY=0.7)
    mid = r / (r + s)
    width = 0.31 * min(r, s) / d
    band = abs(_ALONG - mid) <= width
    a = np.median(smooth[:, _ALONG <= 0.50 * mid], axis=1)
    b = np.median(smooth[:, _ALONG >= 1 - 0.50 * (1 - mid)], axis=1)
    noise = np.median(abs(np.diff(smooth, n=2, axis=1)), axis=1)
    peak = smooth[:, band].max(axis=1)
    return int(np.count_nonzero(
        (peak - np.maximum(a, b) >= np.maximum(0.15, 5 * noise))
        & (peak >= smooth.max(axis=1) - 0.13)
    ))


def distinct(first, second, distance, frame, search):
    """Only distinct, independently observed arc fits can pass this exception."""
    u, v = first["r"], second["r"]
    if distance < max(1.10 * max(u, v), 0.73 * (u + v)) or min(u, v) < 0.42 * max(u, v):
        return False
    # Limit the fraction obscured on the smaller disk, not the average.
    # The independent "clear single" screen remains much stricter (6.5%).
    overlap = max(overlap_fraction(u, v, distance))
    if overlap > 0.18:
        return False
    proofs = [o.get("recovery_evidence", {}) for o in (first, second)]
    for e in proofs:
        if (
            not e.get("arcVersion") or e["edgeSupport"] < 0.65 or e["largestBlindArcDeg"] > 50
            or min(e["leftRimSimilarity"], e["rightRimSimilarity"]) < 0.80
            or min(e["leftContext"], e["rightContext"]) < 0.27
            or e["radiusResidual"] > 0.075
        ):
            return False
    scale = search.scale
    # Choose a reproducible sampling direction even when claim order changes.
    points = sorted((o["x"], o["y"], o["r"]) for o in (first, second))
    p, q = [(np.array(v[:2]) + 0.5) * scale - 0.5 for v in points]
    count = separator(search.raw(frame), p, q, points[0][2] * scale, points[1][2] * scale)
    if count < (7 if overlap > 0.12 else 5):
        return False
    for e in proofs:
        e["peripheralContact"] = True
        e["separatorOverlap"] = max(float(overlap), e.get("separatorOverlap", 0.0))
        e["separatorLines"] = min(count, e.get("separatorLines", 7))
    return True
