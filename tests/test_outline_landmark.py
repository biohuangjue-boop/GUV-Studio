"""Known geometric edges for the native free-outline refinement."""

import unittest

import cv2
import numpy as np

from guvstudio.segmentation.outline_landmark import refine_dense, refine_transition


def rod(polarity, bend):
    y, x = np.mgrid[-64:65, -86:87]
    # A bent capsule. The 50% level is the true contour in this test.
    distance = np.hypot(np.maximum(0, abs(x) - 35), y - bend * (x / 40) ** 2)
    radius = 12.3
    raw = np.float32(110 + polarity * 35 * np.tanh((distance - radius) / 1.6))
    p = cv2.findContours(np.uint8(distance < radius + 1.7), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0][0]
    p = p.reshape(-1, 2)
    return raw, dict(kind="dense", poly=p, area=cv2.contourArea(p)), distance, radius


class TestTransition(unittest.TestCase):
    def test_reduces_localization_error_for_both_signs_and_orientations(self):
        for sign in (-1, 1):
            for bend in (0, 9):
                with self.subTest(sign=sign, bend=bend):
                    raw, row, distance, radius = rod(sign, bend)
                    if sign < 0:
                        row["poly"] = row["poly"][::-1].copy()
                    before = raw.copy()
                    refine_dense(raw, [row], 2, 48, lambda: None)
                    self.assertTrue(row.get("measuredTransition"))
                    d = cv2.remap(np.float32(distance), row["poly"][:, None], None, cv2.INTER_LINEAR)
                    self.assertLess(np.mean(abs(d - radius)), 0.3)
                    self.assertAlmostEqual(row["area"] / np.sum(distance < radius), 1, delta=0.035)
                    self.assertAlmostEqual(row["area"], cv2.contourArea(row["poly"]))
                    np.testing.assert_array_equal(raw, before)

    def test_unsupported_edge_and_shared_cut_are_protected(self):
        raw, row, _, _ = rod(1, 3)
        poly = row["poly"].copy()
        self.assertFalse(refine_transition(row, np.zeros_like(raw), 1, 48))
        self.assertFalse(refine_transition(row, raw, 1, 100000))
        row["conflictAction"] = "split"
        plain = dict(row, kind="rim", conflictAction=None)
        refine_dense(raw, [row, plain], 1, 48, lambda: None)
        for obj in (row, plain):
            self.assertNotIn("measuredTransition", obj)
            np.testing.assert_array_equal(obj["poly"], poly)
