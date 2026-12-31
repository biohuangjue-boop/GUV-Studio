"""Synthetic native-resolution checks for free outlines and weak membranes."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.core.models import Options
from guvstudio.segmentation import free_outline
from guvstudio.segmentation.detection import candidate_pool


def detect(raw, policy="quantity", **options):
    return free_outline.detect(raw, max(raw.shape), 1.0, 1.0, policy, lambda: None, **options)


def scene(amplitude):
    raw = np.zeros((280, 350), np.float32)
    cv2.ellipse(raw, (102, 130), (51, 33), 25, 0, 360, amplitude, 3)
    cv2.ellipse(raw, (235, 130), (36, 28), 0, 0, 360, 175, 3)
    noise = np.random.default_rng(532).normal(0, 7, raw.shape)
    return cv2.GaussianBlur(raw, (0, 0), 1.15) + noise + 20


def interrupted_membrane(seed=120):
    """A faint, tilted ellipse with three bright patches touching the rim."""
    x, y = np.meshgrid(np.arange(280) - 139, np.arange(260) - 127)
    c, s = np.cos(0.28), np.sin(0.28)
    radius = np.hypot((x * c + y * s) / 55, (x * s - y * c) / 42)
    raw = 20 * np.exp(-0.5 * ((radius - 1) * 48 / 1.3) ** 2) + 18 * (radius < 1)
    cv2.circle(raw, (97, 112), 11, 175, 3)
    cv2.circle(raw, (165, 85), 8, 155, 4)
    cv2.circle(raw, (129, 168), 8, 150, 3)
    noise = np.random.default_rng(seed).normal(26, 6, raw.shape)
    return np.float32(np.maximum(0, cv2.GaussianBlur(raw, (0, 0), 1.3) + noise))


class FreeOutlineTests(unittest.TestCase):
    def test_faint_ellipse_next_to_bright_ring(self):
        raw = scene(24)
        before = raw.copy()
        rows, _ = detect(raw)
        np.testing.assert_array_equal(raw, before)
        faint, bright = sorted(rows, key=lambda r: r["x"])
        self.assertTrue(faint["weakBoundary"])
        self.assertFalse(bright["weakBoundary"])
        self.assertAlmostEqual(faint["x"], 102, delta=2)
        self.assertAlmostEqual(faint["y"], 130, delta=2)
        self.assertGreater(np.ptp(faint["poly"][:, 0]), 1.15 * np.ptp(faint["poly"][:, 1]))
        self.assertFalse(any(o["weakBoundary"] for o in detect(raw, "quality")[0]))
        self.assertEqual(detect(raw, minimum_diameter=110)[0], [])

    def test_repeated_detection_does_not_duplicate_bright_outlines(self):
        for amplitude in (50, 90):
            with self.subTest(amplitude=amplitude):
                rows, _ = detect(scene(amplitude))
                self.assertEqual(len(rows), 2)
                self.assertFalse(any(o["weakBoundary"] for o in rows))

    def test_reject_background(self):
        for raw in (
            np.zeros((384, 512), np.uint16),
            np.random.default_rng(534).normal(70, 8, (512, 768)),
            np.linspace(0, 255, 256 * 512, dtype=np.float32).reshape(256, 512),
        ):
            self.assertEqual(detect(raw), ([], []))

    def test_fused_lobes_have_no_separate_membranes(self):
        mask = np.zeros((360, 420), np.uint8)
        for x, radius in [(130, 40), (178, 34)]:
            cv2.circle(mask, (x, 145), radius, 1, -1)
        curves, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        raw = cv2.drawContours(np.zeros_like(mask, np.float32), curves, -1, 200, 3)
        raw = cv2.GaussianBlur(raw, (0, 0), 1.15) + np.random.default_rng(1).normal(20, 3, mask.shape)
        rows, unresolved = detect(raw)
        self.assertEqual(len(rows), 0)
        self.assertEqual(len(unresolved), 1)

        # The old detector API still exposes diagnostics for direct callers.
        # A new analysis rejects the same lobes but does not export review boxes.
        options = Options(candidate_mode="free_outline", detection_policy="quantity", size_filter=True)
        _, observations, report = candidate_pool(raw, SimpleNamespace(pixel_um=1.0), options, lambda: None)
        self.assertEqual(observations, [])
        self.assertNotIn("contactRegions", report)

    def test_only_short_gaps_close(self):
        for end, expected in [(349, 1), (255, 0)]:
            with self.subTest(end=end):
                raw = np.zeros((360, 420), np.float32)
                cv2.ellipse(raw, (215, 151), (43, 35), 15, 0, end, 180, 2)
                noisy = cv2.GaussianBlur(raw, (0, 0), 1.15) + np.random.default_rng(21).normal(
                    20, 3, raw.shape
                )
                self.assertEqual(len(detect(noisy)[0]), expected)

    def test_bright_neighbors_do_not_hide_large_weak_membrane(self):
        for seed in (120, 121, 122):
            with self.subTest(seed=seed):
                raw = interrupted_membrane(seed)
                rows, _ = detect(raw)
                large = [o for o in rows if o["d"] > 55]
                self.assertEqual(len(large), 1)
                item = large[0]
                self.assertTrue(item["weakBoundary"])
                self.assertEqual(item["outlineKind"], "gradient")
                self.assertAlmostEqual(item["x"], 139, delta=4)
                self.assertAlmostEqual(item["y"], 127, delta=4)
                self.assertAlmostEqual(item["d"], 2 * np.sqrt(55 * 42), delta=7)
                self.assertGreater(np.ptp(item["poly"][:, 0]), 1.12 * np.ptp(item["poly"][:, 1]))

    def test_measurement_follows_growth_and_shrinkage_in_native_units(self):
        # The same observation seed is used in all three images. Contour
        # measurements must follow real movement of the edge in both directions.
        y, x = np.mgrid[-135:135, -150:150]
        theta = np.linspace(0, 2 * np.pi, 200, endpoint=False)
        seed = np.float32(np.c_[150 + 58 * np.cos(theta), 135 + 42 * np.sin(theta)])
        scale, unit = 2.0, 0.15
        obj = dict(poly=(seed + 0.5) / scale - 0.5, weakBoundary=True)
        diameters = []
        for a, b in [(65, 48), (73, 54), (61, 44)]:
            rr = np.hypot(x / a, y / b)
            signal = 130 * np.exp(-0.5 * ((rr - 1) * a / 1.5) ** 2) + 80 * (rr < 1)
            raw = cv2.GaussianBlur(signal, (0, 0), 1.2) + np.random.default_rng(33).normal(30, 3, rr.shape)
            original = raw.copy()
            item = free_outline.outer_measurement(raw, obj, scale, unit)
            np.testing.assert_array_equal(raw, original)
            self.assertIsNotNone(item)
            self.assertAlmostEqual(item["d"], 2 * np.sqrt(a * b) * unit, delta=4 * unit)
            self.assertAlmostEqual(item["area"], np.pi * (item["d"] / 2) ** 2, places=6)
            measured = (item["poly"] + 0.5) * scale - 0.5
            self.assertAlmostEqual(cv2.contourArea(measured) * unit**2, item["area"], places=3)
            diameters.append(item["d"])
        self.assertGreater(diameters[1], 1.08 * diameters[0])
        self.assertLess(diameters[2], 0.88 * diameters[1])
        self.assertIsNone(free_outline.outer_measurement(np.zeros_like(raw), obj, scale, unit))

    def test_alignment_detects_boundary_change_in_the_same_pass(self):
        rim = dict(outlineKind="rim", weakBoundary=True)
        gradient = dict(outlineKind="gradient", weakBoundary=True)
        self.assertFalse(free_outline.needs_alignment([rim, rim]))
        self.assertTrue(free_outline.needs_alignment([rim, gradient]))
        self.assertTrue(free_outline.needs_alignment([rim, dict(rim, weakBoundary=False)]))
        old = dict(freeOutline="原图闭合膜带内侧轮廓")
        self.assertFalse(free_outline.needs_alignment([old, old]))
        self.assertTrue(free_outline.needs_alignment([old, dict(freeOutline="原图闭合梯度轮廓")]))


if __name__ == "__main__":
    unittest.main()
