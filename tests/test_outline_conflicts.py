"""Regression scenarios for fragment joins and conservative contact separation."""

import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.segmentation.outline_conflicts import resolve_conflicts


def _observation(mask, kind="dense"):
    contours, _ = cv2.findContours(np.uint8(mask), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    p = max(contours, key=cv2.contourArea).reshape(-1, 2)
    m = cv2.moments(p)
    x, y, w, h = cv2.boundingRect(p)
    return dict(
        poly=p,
        kind=kind,
        area=m["m00"],
        xy=np.array([m["m10"], m["m01"]]) / m["m00"],
        box=(x, y, x + w, y + h),
        support=0.97,
        votes=3,
    )


def _resolve(image, rows, minimum=48):
    return resolve_conflicts(image, rows, minimum, 2.5, lambda: None)


def _fragments(sign=1, divider=False):
    y, x = np.mgrid[-60:61, -60:61]
    radius = np.hypot(x, y)
    im = 100 - sign * 30 * np.exp(-0.5 * ((radius - 22) / 1.5) ** 2)
    edge = 8 - 7 * np.cos(y / 9)
    if divider:
        im -= sign * 30 * np.exp(-0.5 * ((x - 4) / 1.5) ** 2) * (radius < 22)
    mask = radius < 24
    return np.float32(im), [_observation(mask & (x < edge - 1), "rim"), _observation(mask & (x > edge + 1))]


def _contact(divider):
    y, x = np.mgrid[-65:66, -65:66]
    mask = np.hypot(abs(x) - 19, y) <= 20
    signal = np.float32(mask) * 30 + 100
    if divider:
        signal[:, 64:67] = 100
    return cv2.GaussianBlur(signal, (0, 0), 1.15), [_observation(mask)]


class OutlineConflicts(unittest.TestCase):
    def test_join_is_remeasured_on_a_closed_rim_for_either_polarity(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                raw, rows = _fragments(sign)
                untouched = raw.copy()
                self.assertEqual(_resolve(raw, rows), [])
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["conflictAction"], "joined")
                self.assertAlmostEqual(rows[0]["area"], np.pi * 22**2, delta=90)
                np.testing.assert_allclose(rows[0]["xy"], (60, 60), atol=0.6)
                np.testing.assert_array_equal(raw, untouched)

    def test_geometry_alone_cannot_join_or_override_a_separator(self):
        for divider in (True, False):
            raw, rows = _fragments(divider=divider)
            before = rows.copy()
            self.assertEqual(_resolve(raw if divider else raw * 0, rows), [])
            self.assertEqual(rows, before)

    def test_two_connected_lobes_with_a_real_boundary_use_disjoint_interiors(self):
        raw, rows = _contact(True)
        self.assertEqual(_resolve(raw, rows), [])
        self.assertEqual(len(rows), 2)
        masks = []
        for r in rows:
            self.assertEqual(r["conflictAction"], "split")
            self.assertEqual(r["area"], cv2.contourArea(r["poly"]))
            masks.append(cv2.fillPoly(np.zeros(raw.shape, np.uint8), [r["poly"]], 1))
        self.assertFalse(np.any(masks[0] & masks[1]))

    def test_unsupported_contact_is_flagged_without_drawing_a_cut(self):
        raw, rows = _contact(False)
        fused = rows[0]
        pending = _resolve(raw, rows)
        self.assertEqual(rows, [])
        self.assertEqual(len(pending), 1)
        self.assertIs(pending[0], fused)

    def test_two_real_neighbours_and_long_rod_are_unchanged(self):
        y, x = np.mgrid[:160, :160]
        a = np.hypot(x - 45, y - 42)
        b = np.hypot(x - 88, y - 42)
        c = np.hypot(np.maximum(abs(x - 70) - 41, 0), y - 100)
        mask = c <= 8
        mask |= np.hypot(abs(x - 70) - 40, y - 100) < 12
        rows = [_observation(a < 21), _observation(b < 21), _observation(mask)]
        before = rows.copy()
        raw = np.float32(np.minimum(a, b) < 20) * 40 + np.float32(mask) * 40
        self.assertEqual(_resolve(raw, rows), [])
        self.assertEqual(rows, before)

    def test_other_modes_are_untouched_and_cancel_leaves_original_list(self):
        raw, rows = _contact(True)
        before = rows.copy()

        def cancel():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            resolve_conflicts(raw, rows, 48, 2.5, cancel)
        self.assertEqual(rows, before)
        rows[0]["kind"] = "rim"
        self.assertEqual(_resolve(raw, rows), [])
        self.assertEqual(rows, before)


if __name__ == "__main__":
    unittest.main()
