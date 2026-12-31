"""Local evidence on a noisy fluorescent rim, independent of object membership.

These fits are search landmarks, not the user's size measurement. A robust
first harmonic re-centres the search. Only directly observed angular sectors
can support the fit. The field never needs to be rescaled or intensity matched.
"""

from dataclasses import dataclass

import cv2
import numpy as np

_ANGLES = np.arange(72) * np.pi / 36
_DIR = np.float32(np.c_[np.cos(_ANGLES), np.sin(_ANGLES)])
_DESIGN = np.c_[_DIR, np.ones(len(_DIR))]
_ROW = np.arange(len(_DIR))
_BINS = np.linspace(-1, 1, 37, dtype=np.float32)
_RADII = np.linspace(0.50, 1.50, 41, dtype=np.float32)


@dataclass
class Arc:
    center: np.ndarray
    radius: float
    coverage: float
    longest: int
    contrast: float
    snr: float
    sectors: np.ndarray
    profile: np.ndarray
    context: np.ndarray
    surroundings: np.ndarray
    outline: np.ndarray

    def supported(self, *, reference=False):
        # A complete ring is not necessary. The exposure being restored must
        # still show an edge on >=60% of rays and no blind arc larger than 60°.
        if reference:
            return self.coverage >= 0.52 and self.longest <= 15 and self.contrast >= 0.05 and self.snr >= 2.15
        return self.coverage >= 0.60 and self.longest <= 12 and self.contrast >= 0.059 and self.snr >= 2.35


def _polar(image, center, samples):
    grid = np.float32(center + _DIR[:, None] * samples[None, :, None])
    return cv2.remap(image, grid, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _unit(pattern):
    return pattern / (np.linalg.norm(pattern) + 1e-7)


def _local_image(image, point, radius):
    if image is None or radius < 8 or not np.isfinite([*point, radius]).all():
        return None
    if min(*point, *(np.array(image.shape[::-1]) - point - 1)) < 1.04 * radius:
        return None
    pad = int(1.58 * radius) + 4
    x, y = corner = np.maximum(np.rint(point).astype(int) - pad, 0)
    patch = image[y : y + 2 * pad + 1, x : x + 2 * pad + 1].astype("float32")
    if not patch.size or not np.isfinite(patch).all():
        return None
    low, high = np.percentile(patch[::2, ::2], [2, 99.5])
    if high - low < 5:
        return None
    # A few saturated puncta must not dominate a sparse rim. Only crop-local
    # search pixels are transformed; raw intensities are never written back.
    patch = np.sqrt(np.clip((patch - float(low)) / float(high - low), 0, 1))
    return cv2.GaussianBlur(patch, (0, 0), max(0.83, radius * 0.038)), corner


def _surroundings(image, center, radius):
    # Subtract the shared radial profile and slowly varying illumination.
    # A broad edge alone can make similar-size GUVs look interchangeable.
    outer = _polar(image, center, radius * np.linspace(0.85, 2.20, 37, dtype=np.float32))
    z = np.sqrt(np.maximum(0.0, outer.astype("float32")))
    z = cv2.GaussianBlur(np.vstack((z[-8:], z, z[:8])), (7, 5), 1.5, sigmaY=1.1)
    z = z - np.median(z, axis=0, keepdims=True)
    detail = z - cv2.GaussianBlur(z, (15, 15), 4.0)
    detail = detail[8:-8, 2:-2]
    return _unit(np.tanh(detail / max(0.01, 1.8 * float(np.abs(detail).mean()))))


def _profile_score(signal, ridge):
    if ridge:
        # A membrane peak needs local contrast on both sides. A solid bright
        # disk can match the outside drop but cannot satisfy this test.
        return signal[:, 37:74] - np.maximum(signal[:, :37], signal[:, 74:])
    return signal[:, :37] - signal[:, 37:]


def fit(image, point, radius, *, ridge=False):
    """Fit a falling exterior edge or the crest of a resolved fluorescent band.

    A crest is a second locator, never a substitution for the user's chosen
    measurement boundary. Do not compare profiles across the two edge models.
    """
    if ridge and radius < 12:
        return None
    local = _local_image(image, point, radius)
    if local is None:
        return None
    smooth, corner = local
    seed = point - corner
    center = seed.copy()
    size = radius
    delta = max(0.129, 2.28 / radius) if ridge else max(0.062, 1.05 / radius)
    for i, band in enumerate((0.31, 0.20, 0.13)):
        offsets = _BINS * band
        bands = (offsets - delta, offsets, offsets + delta) if ridge else (offsets - delta, offsets + delta)
        radial = size + radius * np.concatenate(bands)
        drop = _profile_score(_polar(smooth, center, radial), ridge)
        penalty = 0.07 if ridge else (0.065 if not i else 0.052)
        pick = (drop - penalty * _BINS**2).argmax(axis=1)
        dr = offsets[pick]
        spread = 0.14 if ridge else 0.12
        weights = np.clip((drop[_ROW, pick] - 0.014) / spread, 0, 1) * ((pick > 0) & (pick < 36))
        if weights.sum() < 10:
            return None
        # Reject large radial residuals instead of following a brighter neighbor.
        for _ in range(2):
            step = np.linalg.lstsq(_DESIGN * weights[:, None], dr * weights, rcond=None)[0]
            weights /= 1 + ((dr - _DESIGN @ step) / (0.105 if not i else 0.07)) ** 2
        center = center + radius * step[:2]
        size += radius * step[2]
        if np.linalg.norm(center - seed) > 0.32 * radius or abs(size / radius - 1) > 0.20:
            return None

    origin = center + corner
    if min(*origin, *(np.array(image.shape[::-1]) - origin - 1)) < 1.04 * size:
        return None
    v = _polar(smooth, center, size * _RADII)
    noise = float(np.median(abs(v[:, 3:] - v[:, :-3])))
    if ridge:
        width = min(9, max(5, int(round(90 / size))))
        steep = v[:, 16:25] - np.maximum(v[:, 16 - width:25 - width], v[:, 16 + width:25 + width])
        drop = steep[:, 3:6].max(axis=1)
        good = (drop > max(0.04, 1.30 * noise)) & (drop > 0.64 * steep.max(axis=1))
    else:
        drop = v[:, 17] - v[:, 23]
        steep = v[:, 13:22] - v[:, 19:28]
        good = (drop > max(0.045, 1.42 * noise)) & (drop > 0.68 * steep.max(axis=1))
    j = np.flatnonzero(good)
    if j.size < 36:
        return None
    longest = int(np.diff(np.r_[j, j[0] + len(_DIR)]).max() - 1)
    contrast = float(np.median(drop))
    derivative = np.clip(v[:, 7:29] - v[:, 12:34], -0.18, 0.18)
    sectors = derivative.reshape(12, 6, -1).mean(1)
    sectors /= np.linalg.norm(sectors, axis=1, keepdims=True) + 1e-7
    profile = _unit(np.diff(np.median(v, axis=0)[7:34]))
    # Remove the common round shape. A similar-size neighbor can have the same
    # radial signature, but should not inherit the local angular detail.
    detail = cv2.GaussianBlur(np.vstack((v[-5:], v, v[:5])), (3, 7), 1.45)[5:-5, 5:35]
    context = _unit(np.clip(detail - np.median(detail, axis=0, keepdims=True), -0.18, 0.18))
    # Continuous seed for downstream segmentation; do not count missing angles
    # as support. This never fills a missing time point by interpolation.
    dr = (steep.argmax(axis=1)[good] - 4) * 0.025
    radial = size * (1 + np.interp(_ANGLES, _ANGLES[good], dr, period=2 * np.pi))
    outline = np.float32(origin + _DIR * radial[:, None])
    return Arc(origin, float(size), float(good.mean()), longest, contrast, contrast / max(noise, 0.01),
               sectors, profile, context, _surroundings(image, origin, size), outline)


def compare(target, end):
    scores = (target.sectors * end.sectors).sum(axis=1)
    radial = float(target.profile @ end.profile)
    similarity = float(0.7 * np.median(scores) + 0.3 * radial)
    return min(1.0, similarity), radial, int((scores > 0.50).sum()), float((target.context * end.context).sum())
