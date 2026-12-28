"""Synthetic native-intensity tests, including known optical half heights and nulls."""

import json
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.measurement.membrane_profile import infer
from guvstudio.measurement.region_signal import PreviewContours, normalize


def fixture(
    radius=24,
    *,
    aspect=1,
    sigma=1.4,
    shift=0,
    peak=100,
    step=0,
    noise=0,
    seed=17,
    mode="full",
    ratio=1,
    margin=24,
    neighbour=None,
):
    n = int(radius * aspect + margin) * 2
    cx, cy = n / 2 + 0.22, n / 2 - 0.38
    y, x = np.indices((n, n))
    x, y = x - cx, y - cy
    d = radius - np.hypot(x / aspect, y)
    a = np.linspace(0, 2 * np.pi, 256, endpoint=False)
    xy = np.stack([cx + radius * aspect * np.cos(a), cy + radius * np.sin(a)], 1)
    if aspect != 1:
        # Independent signed Euclidean point-to-polygon reference for an ellipse.
        p = xy.astype("float32")
        d = np.array(
            [[cv2.pointPolygonTest(p, (float(i), float(j)), True) for i in range(n)] for j in range(n)]
        )
    strength = peak * np.exp(-0.5 * ((d - shift) / sigma) ** 2)
    if mode == "spot":
        strength *= np.abs(np.arctan2(y, x)) < 0.25
    if mode == "alternating":
        strength *= np.floor(np.arctan2(y, x) * 12 / np.pi).astype(int) % 2 == 0
    raw = 15 + step * (d > 0) + strength + np.random.default_rng(seed).normal(0, noise, d.shape)
    row = [None] * 24
    row[0] = "G1"
    row[10] = (xy + 0.5) / ratio - 0.5
    row[19] = float(np.pi * radius**2 * aspect)
    neighbours = [] if neighbour is None else [row[10] + np.array([neighbour / ratio, 0])]
    contours = PreviewContours([row], neighbours, dict(width=n, height=n, size=n), n / ratio)
    return raw, contours


class MembraneProfile(unittest.TestCase):
    def estimate(self, *args, expected=True, **kwargs):
        raw, contours = fixture(*args, **kwargs)
        initial = raw.copy()
        value = infer(raw, contours, "G1")
        self.assertTrue(np.array_equal(raw, initial))
        json.dumps(value, allow_nan=False)
        self.assertEqual(value["ok"], expected, value["reason"])
        if expected:
            self.assertEqual(list(normalize(value["widths"])), value["widths"])
            self.assertGreaterEqual(value["total"], 9)
            self.assertGreaterEqual(value["support"], 0.8 * value["total"])
            self.assertEqual(value["p"], max(value["pInside"], value["pOutside"]))
            self.assertLessEqual(value["p"], 0.01)
        else:
            self.assertIsNone(value["widths"])
            self.assertTrue(value["reason"])
        return value

    def test_native_scale_and_gaussian_half_heights(self):
        for r in (14, 24, 42, 80):
            for sigma in (1.0, 1.5, 2.0):
                with self.subTest(radius=r, sigma=sigma):
                    q = self.estimate(r, sigma=sigma, ratio=1.8, noise=2)
                    inward, outward, gap = q["widths"]
                    for value in (inward, outward):
                        self.assertAlmostEqual(value, sigma * np.sqrt(2 * np.log(2)), delta=0.5)
                    self.assertAlmostEqual(inward + gap, sigma * np.sqrt(2 * np.log(10)), delta=0.75)
                    self.assertAlmostEqual(q["peakPx"], 0, delta=0.5)

    def test_signed_shift_asymmetric_and_ellipse(self):
        for sign in (-1, 1):
            q = self.estimate(38, sigma=2, shift=sign, noise=2)
            self.assertAlmostEqual(q["peakPx"], sign, delta=0.5)
            self.assertGreater(sign * (q["widths"][0] - q["widths"][1]), 1)
        q = self.estimate(aspect=1.7, noise=3, step=27)
        self.assertAlmostEqual(q["inside"], 42, delta=2)
        self.assertAlmostEqual(q["outside"], 15, delta=2)
        self.assertLessEqual(abs(q["peakPx"]), 0.5)
        self.assertTrue(q["profile"][0]["x"] < 0 < q["profile"][-1]["x"])

    def test_brightness_bleach_and_insufficient_contrast(self):
        reference = self.estimate(noise=1)["widths"]
        for gain in (0.04, 0.25, 2, 100):
            q = self.estimate(peak=gain * 100, noise=gain)
            self.assertEqual(q["widths"], reference)
        self.estimate(noise=8, peak=5, expected=False)

    def test_near_gradient_contour_clamps_only_with_residual_rim_signal(self):
        self.assertFalse(self.estimate()["clamped"])
        for sign in (-1, 1):
            q = self.estimate(40, sigma=1.85, shift=sign * 2.5, noise=1)
            self.assertTrue(q["clamped"])
            self.assertIn("截断", q["reason"])
            self.assertGreaterEqual(q["contourFraction"], 0.30)
            edge = q["halfOuterPx" if sign > 0 else "halfInnerPx"]
            self.assertTrue(-1 <= edge < 0)
            self.assertEqual(q["widths"][1 if sign > 0 else 0], 0)
            # The crossing alone is nearby but too little signal reaches the contour.
            weak = self.estimate(40, sigma=1.0, shift=sign * 2, noise=1, expected=False)
            self.assertLess(weak["contourFraction"], 0.30)
            self.assertFalse(weak["clamped"])
            self.estimate(40, sigma=2.3, shift=sign * 4, noise=1, expected=False)

    def test_flat_noise_steps_and_local_spots(self):
        for step in (-10, 0, 130):
            for noise in (0, 6):
                for seed in (3, 123, 420, 789):
                    self.estimate(peak=0, step=step, noise=noise, seed=seed, expected=False)
        self.estimate(mode="spot", noise=2, expected=False)
        q = self.estimate(mode="alternating", noise=1, expected=False)
        self.assertGreater(q["total"], 0)
        self.assertLess(q["support"], q["total"])

    def test_small_edge_clipped_and_neighbour_contamination(self):
        self.estimate(radius=6, expected=False)
        self.estimate(margin=5, expected=False)
        self.estimate(neighbour=8, expected=False)
        self.estimate(neighbour=67)
        self.estimate(shift=4, expected=False)

    def test_dominant_peak_with_second_ring_on_either_side(self):
        first, contours = fixture(26, sigma=0.8, noise=1)
        for offset in (-4, 4):
            other, _ = fixture(26, sigma=0.7, peak=93, shift=offset)
            q = infer(first + other, contours, "G1")
            self.assertIn("多个强峰", q["reason"])
            self.assertFalse(q["ok"])
            self.assertIsNone(q["widths"])

    def test_missing_nonfinite_and_saturation(self):
        raw, contours = fixture()
        clipped = np.clip(raw * 5, 0, 255).astype(np.uint8)
        for img, key in [
            (None, "G1"),
            (raw, "other"),
            (raw[1:], "G1"),
            (raw * np.nan, "G1"),
            (clipped, "G1"),
        ]:
            q = infer(img, contours, key)
            json.dumps(q, allow_nan=False)
            self.assertFalse(q["ok"])
            self.assertIsNone(q["widths"])
        self.assertIn("编码上限", q["reason"])


if __name__ == "__main__":
    unittest.main()
