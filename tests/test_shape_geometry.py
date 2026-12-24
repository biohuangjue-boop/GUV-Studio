import math
import unittest

import cv2
import numpy as np

from guvstudio.measurement.shape_geometry import NAMES, NOTES, UNITS, measure


class ShapeGeometryTests(unittest.TestCase):
    def test_schema_and_invalid_contours(self):
        self.assertEqual(len(NAMES), len(NOTES))
        self.assertEqual(len(NAMES), len(UNITS))
        self.assertEqual(len(NAMES), len(set(NAMES)))
        self.assertEqual(set(UNITS), {"length", "area", "ratio", "degree"})
        for raw in (
            None,
            [],
            [1, 2, 3],
            [[1, 1], [2, 3], [4]],
            [0, 1, 3, 1, 6, 1],
            [0, 1, 3, 1, math.nan, 5],
            [0, 0, 5, 5, 5, 0, 0, 5],
        ):
            with self.subTest(raw=raw):
                guides = []
                self.assertEqual(measure(raw, 42, guides=guides), [None] * len(NAMES))
                self.assertEqual(guides, [])
        for area in (None, 0, -1, math.inf, math.nan, "bad"):
            self.assertEqual(measure([0, 0, 6, 0, 0, 3], area), [None] * len(NAMES))

    def test_rectangle_calibration_and_axis_orientation(self):
        rect = np.array([[0, 0], [8, 0], [8, 4], [0, 4]], dtype=float)
        expected = [
            math.sqrt(20),
            2,
            math.sqrt(5),
            16 / math.sqrt(12),
            8 / math.sqrt(12),
            math.sqrt(0.75),
            0.5,
            0,
            8,
            1,
            12,
            1,
        ]
        # The area calibration rescales lengths by 1/2, leaving ratios unchanged.
        for angle in (0, 35, 90, 125, 160, 215):
            c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            rotated = rect @ np.array([[c, s], [-s, c]]) + [12000, 13400]
            expected[7] = angle % 180
            for points in (rotated, rotated[::-1], np.vstack([rotated, rotated[0]])):
                np.testing.assert_allclose(measure(points, 8), expected, atol=1e-5)
        actual = measure(rect.ravel().tolist(), 32)
        self.assertEqual(actual[8:12], [32, 1, 24, 1])
        self.assertAlmostEqual(actual[0], math.sqrt(80), places=5)

    def test_uniform_ellipse_and_nearly_round_direction(self):
        theta = np.linspace(0, math.tau, 1024, endpoint=False)
        for b in (3, 9.8, 10):
            points = np.column_stack([10 * np.cos(theta), b * np.sin(theta)])
            actual = measure(points, math.pi * 10 * b)
            np.testing.assert_allclose(actual[:5], [20, 2 * b, 10 / b, 20, 2 * b], atol=0.0001)
            self.assertAlmostEqual(actual[5], math.sqrt(1 - (b / 10) ** 2), places=5)
            if b > 9.5:
                self.assertIsNone(actual[7])
            else:
                self.assertAlmostEqual(actual[7], 0, places=4)

    def test_notch_changes_convexity_but_not_calipers(self):
        notched = [0, 0, 6, 0, 6, 4, 4, 4, 4, 2, 2, 2, 2, 4, 0, 4]
        actual = measure(notched, 20)
        self.assertAlmostEqual(actual[0], math.hypot(6, 4), places=5)
        self.assertEqual(actual[1], 4)
        np.testing.assert_allclose(actual[8:], [24, 20 / 24, 20, 20 / 24], atol=1e-6)

    def test_guides_use_absolute_positions_and_the_unsimplified_polygon(self):
        shape = np.array([[0, 0], [5, -0.1], [10, 0], [9, 5], [5, 4], [1, 5]], dtype=float)
        points = shape @ [[0.6, 0.8], [-0.8, 0.6]] + [305, 177]
        area = cv2.contourArea(shape.astype("f4")) * 0.25
        guides = []
        actual = measure(points.ravel().tolist(), area, guides=guides)
        self.assertEqual(actual, measure(points, area))
        preview, maximum, minimum = [np.array(row).reshape(-1, 2) for row in guides]
        self.assertLess(len(preview), len(points))
        for p in np.vstack([preview, maximum]):
            self.assertLess(np.linalg.norm(points - p, axis=1).min(), 1e-5)
        for i, line in enumerate((maximum, minimum)):
            self.assertEqual(line.shape, (2, 2))
            self.assertAlmostEqual(np.linalg.norm(line[1] - line[0]) * 0.5, actual[i], places=5)
        normal = (minimum[1] - minimum[0]) / np.linalg.norm(minimum[1] - minimum[0])
        tangent = normal[::-1] * [-1, 1]
        across, along = points @ normal, points @ tangent
        np.testing.assert_allclose(minimum @ normal, [across.min(), across.max()], atol=1e-5)
        np.testing.assert_allclose(minimum @ tangent, (along.min() + along.max()) / 2, atol=1e-5)

    def test_feret_matches_all_pairs_and_edge_projections(self):
        rng = np.random.default_rng(721)
        for j in range(75):
            p = rng.uniform(-30, 30, (48, 2)).astype(np.float32)
            if j % 2:
                p = np.rint(p)
            if j % 3 == 0:
                p = np.vstack((p, -p))  # Opposite parallel edges.
            hull = cv2.convexHull(p)
            h = hull.reshape(-1, 2).astype(float)
            edge = np.roll(h, -1, axis=0) - h
            normals = edge[:, ::-1] * [-1, 1] / np.linalg.norm(edge, axis=1)[:, None]
            width = np.ptp(h @ normals.T, axis=0).min()
            diameter = np.linalg.norm(h[:, None] - h, axis=-1).max()
            guides = []
            actual = measure(hull, cv2.contourArea(hull), guides=guides)
            np.testing.assert_allclose(actual[:2], [diameter, width], atol=1e-5)
            for line, expected in zip(guides[1:], [diameter, width], strict=True):
                self.assertAlmostEqual(math.dist(line[:2], line[2:]), expected, places=5)


if __name__ == "__main__":
    unittest.main()
