"""Dense free-outline supplementation, using only synthetic phase-contrast images."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.segmentation import dense_outlines, free_outline


def _field(shape="ellipse", sign=1, count=12, halo=35):
    """A regular set of well-separated targets with a signed halo and camera noise."""
    image = np.full((360, 510), 1100, np.float32)
    centers = []
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    for k in range(count):
        x, y = 75 + 120 * (k % 4), 70 + 111 * (k // 4)
        centers.append((x, y))
        polarity = sign or (1 if k % 2 else -1)
        mask = np.zeros(image.shape, np.uint8)
        if shape == "twins":
            for delta in (-16, 16):
                cv2.circle(mask, (x + delta, y), 18, 1, -1)
        elif shape == "bent":
            cv2.ellipse(mask, (x, y + 27), (34, 34), 0, 218, 322, 1, 18)
        elif shape == "rod":
            cv2.line(mask, (x - 33, y), (x + 33, y), 1, 14)
            for delta in (-29, 29):
                cv2.circle(mask, (x + delta, y), 10, 1, -1)
        else:
            cv2.ellipse(mask, (x, y), (32, 11), 9 * k, 0, 360, 1, -1)
        image[cv2.dilate(mask, kernel) > 0] = 1100 + polarity * halo
        image[mask > 0] = 1100 - polarity * 50
    image = cv2.GaussianBlur(image, (0, 0), 1.1)
    image += np.random.default_rng(220).normal(0, 20, image.shape)
    return image, np.array(centers)


def _detect(raw, policy="quantity", **kwargs):
    return free_outline.detect(raw, 255, 0.25, 0.8, policy, lambda: None, **kwargs)[0]


class DenseOutlineTests(unittest.TestCase):
    def test_native_contours_survive_downsampling_and_use_physical_units(self):
        raw, centers = _field()
        initial = raw.copy()
        found = _detect(raw)
        np.testing.assert_array_equal(raw, initial)
        self.assertEqual(len(found), 12)
        nearby = set()
        for obj in found:
            self.assertTrue(obj["denseOutline"])
            self.assertEqual(obj["outlineKind"], "dense")
            self.assertIn("密集轮廓补检", obj["freeOutline"])
            native = (obj["poly"] + 0.5) * 2 - 0.5
            location = (np.array([obj["x"], obj["y"]]) + 0.5) * 2 - 0.5
            distances = np.linalg.norm(centers - location, axis=1)
            self.assertLess(distances.min(), 2)
            nearby.add(int(distances.argmin()))
            self.assertAlmostEqual(obj["area"], cv2.contourArea(native) * 0.25**2, places=4)
            self.assertAlmostEqual(obj["area"], np.pi * (obj["d"] / 2) ** 2)
            self.assertAlmostEqual(obj["area"], np.pi * 32 * 11 * 0.25**2, delta=8)
        self.assertEqual(len(nearby), len(centers))
        self.assertEqual(_detect(raw, minimum_diameter=15), [])

    def test_elongated_caps_and_bends_but_not_fused_lobes(self):
        for shape in ("rod", "bent"):
            with self.subTest(shape=shape):
                raw, _ = _field(shape)
                rows = _detect(raw)
                self.assertGreaterEqual(len(rows), 10)
                self.assertLessEqual(len(rows), 12)
                for obj in rows:
                    short, long = sorted(cv2.minAreaRect(obj["poly"])[1])
                    self.assertGreater(long, 2 * short)
        self.assertEqual(_detect(_field("twins")[0]), [])

    def test_sparse_ambiguous_or_missing_halos_do_not_trigger_additions(self):
        for options in (dict(count=4), dict(sign=0), dict(halo=0)):
            with self.subTest(options=options):
                raw, _ = _field(**options)
                self.assertFalse(any(obj.get("denseOutline") for obj in _detect(raw)))

    def test_both_polarities_without_duplicate_or_replaced_objects(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                raw, centers = _field(sign=sign)
                # Even if an existing segmentation is much smaller than the
                # proposed boundary, do not count its center a second time.
                old = np.array([[-2, -2], [2, -2], [2, 2], [-2, 2]], np.int32)
                saved = dict(poly=old + centers[0].astype(np.int32), xy=centers[0])
                known = [saved]
                for _ in range(2):
                    dense_outlines.append_dense(raw, known, 48, 15, 0.8, lambda: None)
                    self.assertIs(known[0], saved)
                    self.assertEqual(len(known), 12)
                    self.assertTrue(all(np.linalg.norm(o["xy"] - centers[0]) > 30 for o in known[1:]))

    def test_only_high_count_free_outline_runs_dense_search(self):
        raw, _ = _field(sign=-1)
        with patch.object(dense_outlines, "append_dense") as search:
            for policy in ("quality", "balanced"):
                _detect(raw, policy)
            search.assert_not_called()
            old = _detect(raw)
            search.assert_called_once()
        self.assertGreater(len(old), 0)
        updated = _detect(raw)
        self.assertEqual(len(old), len(updated))
        for start, final in zip(old, updated):
            np.testing.assert_array_equal(start["poly"], final["poly"])
            self.assertEqual(start["area"], final["area"])
            self.assertEqual(start["outlineKind"], final["outlineKind"])

    def test_cancel_stops_extra_search(self):
        def cancel():
            raise InterruptedError

        raw, _ = _field()
        with self.assertRaises(InterruptedError):
            dense_outlines.append_dense(raw, [], 48, 15, 0.8, cancel)


if __name__ == "__main__":
    unittest.main()
