"""Relative fluorescence evidence for a small circle. No measurement or identity edits."""

import cv2
import numpy as np

_PHI = np.float32(np.arange(48) * np.pi / 24)
_UNIT = np.stack([np.cos(_PHI), np.sin(_PHI)], axis=1)
_GRID = _UNIT[:, None] * np.linspace(0.06, 1.62, 40, dtype=np.float32)[None, :, None]


def sample(image, point, radius):
    """Summarize a putative rim in native pixels; never use absolute intensity."""
    if image is None or radius <= 0 or not np.isfinite([*point, radius]).all():
        return None
    grid = np.float32(_GRID * radius + point)
    values = cv2.remap(
        image, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    ).astype("float32")
    low, high = np.percentile(values, [2, 98])
    if high <= low or not np.isfinite(values).all():
        return None
    rel = np.sqrt(np.clip((values - low) / (high - low) + 0.04, 0.04, 1.3))
    smooth = cv2.GaussianBlur(np.vstack([rel[-4:], rel, rel[:4]]), (7, 5), 1.4, sigmaY=1.0)[4:-4]
    center, exterior = smooth[:, :10].mean(1), smooth[:, -5:].mean(1)
    prominence = smooth[:, 15:29].max(1) - np.maximum(center, exterior)
    half = min(8, max(4, round(30 / radius)))
    inner, outer = smooth[:, 14 - half:29 - half], smooth[:, 14 + half:29 + half]
    crest = (smooth[:, 14:29] - np.maximum(inner, outer)).max(1)
    return dict(
        band=float(np.mean(prominence > 0.08)),
        ridge=float(np.mean(crest > 0.07)),
        drop=float(np.mean((inner - outer).max(1) > 0.14)),
        rise=float(np.mean((outer - inner).max(1) > 0.14)),
        centerContrast=float(np.median(center - exterior)),
        falloff=float(np.median(center - smooth[:, 13:18].mean(1))),
    )
