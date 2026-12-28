"""Native geometry regression checks. Only synthetic images are used here."""

import unittest

import cv2
import numpy as np

from guvstudio.measurement.manual_edges import local_spike, snap, validate_outline


def circle(x=64, y=50, r=19):
    a = np.arange(96) * np.pi / 48
    return [x, y] + r * np.column_stack([np.cos(a), np.sin(a)])


def ring(x=64, y=50, r=19):
    yy, xx = np.mgrid[:120, :150]
    return np.exp(-((np.hypot(xx - x, yy - y) - r) ** 2) / 2)


class ManualEdges(unittest.TestCase):
    def test_bright_and_dark_rims_at_native_scale(self):
        for sign in (1, -1):
            noise = np.random.default_rng(98).normal(0, 30, (120, 150))
            raw = np.uint16(32000 + sign * 1500 * ring() + noise)
            original = raw.copy()
            points, support = snap(raw, circle(63, 51, 21), circle=True)
            radii = np.linalg.norm(np.asarray(points) - [64, 50], axis=1)
            self.assertLess(np.max(abs(radii - 19)), 0.4)
            self.assertGreater(support, 0.85)
            self.assertLessEqual(support, 1.0)
            np.testing.assert_array_equal(raw, original)

    def test_filled_disk_both_polarities_follow_step(self):
        y, x = np.mgrid[:120, :150]
        for sign in (1, -1):
            disk = np.float32((np.hypot(x - 64, y - 50) < 19) * sign)
            points, support = snap(disk, circle(63, 50, 18)[::-1])
            self.assertGreater(support, 0.85)
            self.assertAlmostEqual(cv2.contourArea(np.float32(points)) / (np.pi * 19**2), 1, delta=0.05)

    def test_free_shape_preserves_long_axis(self):
        y, x = np.mgrid[:120, :150]
        disk = np.uint8(180 * (np.hypot((x - 64) / 2, y - 50) < 14))
        seed = (circle(r=15.5) - [64, 50]) * [2, 1] + [64, 50]
        points, _ = snap(disk, seed)
        width, height = np.ptp(points, axis=0)
        self.assertAlmostEqual(width, 56, delta=1.5)
        self.assertAlmostEqual(height, 28, delta=1.5)

    def test_previous_translation_and_exposure_change(self):
        previous = ring()
        current = 1.5 + 0.36 * ring(67, 48, 19.8)
        points, support = snap(current, circle(), circle=True, previous=previous)
        np.testing.assert_allclose(np.mean(points, axis=0), [67, 48], atol=0.45)
        self.assertGreater(support, 0.85)
        self.assertAlmostEqual(np.sqrt(cv2.contourArea(np.float32(points)) / np.pi), 19.8, delta=0.4)

    def test_missing_target_is_not_copied_or_swapped_with_neighbour(self):
        for plane in (
            np.ones((120, 150)),
            np.random.default_rng(12).normal(200, 20, (120, 150)),
            np.indices((120, 150))[1],
            ring(105, 51),
        ):
            for previous in (ring(), None):
                with self.assertRaises(ValueError):
                    snap(plane, circle(), previous=previous)
        with self.assertRaises(ValueError):
            snap(ring(), circle(), previous=ring()[10:])

    def test_invalid_polygons_and_closure(self):
        p = [[1, 2], [9, 2], [9, 12], [1, 12]]
        np.testing.assert_array_equal(validate_outline(p + [p[0]], (30, 30)), p)
        for points in (
            [],
            p[:2],
            p[:1] + p[2:] + p[1:2],
            [[1, 2], [3, 2], [4, 2]],
            [[1, np.inf], *p[1:]],
            [[1, -1], *p[1:]],
            [[30, 2], *p[1:]],
        ):
            with self.assertRaises(ValueError):
                validate_outline(points, (30, 30))

    def test_spike_ignores_translation_and_uniform_growth_but_flags_a_local_tip(self):
        seed = circle(r=36)
        moved = circle(69, 57, 39)
        self.assertEqual(local_spike(seed.tolist(), moved), 0.0)
        # The tip straddles the start and end of the polygon.
        moved[[0, 1, -1], 0] += [10, 4, 4]
        original = moved.copy()
        self.assertGreater(local_spike(seed, moved.tolist()), 3.0)
        np.testing.assert_array_equal(moved, original)


if __name__ == "__main__":
    unittest.main()
