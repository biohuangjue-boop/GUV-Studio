"""Missing diameter and missing observation have different acceptance tests."""
import unittest

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.segmentation.boundary import refine_objects
from guvstudio.segmentation.boundary_retry import LANDMARK, _seed, retry
from test_ring_gap import recover, setup


class BoundaryRetryTests(unittest.TestCase):
    @staticmethod
    def fixture():
        angle = np.arange(120) * np.pi / 60
        seed = dict(x=77, y=70, r=25, edge_status=LANDMARK,
                    poly=np.float32(np.c_[77 + 25 * np.cos(angle), 70 + 25 * np.sin(angle)]))
        hole = dict(seed, edge_status="粗轮廓待复核", r=18, edge_support=0.4)
        return seed, hole

    def test_independent_endpoints_only(self):
        left, hole = self.fixture()
        self.assertEqual(_seed(left, hole, left, 1), 25)
        for change in [dict(x=42), dict(r=31), dict(edge_status="原图膜峰"),
                       dict(open_status="ambiguous"), dict(recovery_evidence={}), dict(boundaryRetry=True)]:
            self.assertIsNone(_seed({**left, **change}, hole, left, 1))
        self.assertIsNone(_seed(left, left, left, 1))
        self.assertIsNone(_seed(left, dict(hole, x=59), left, 1))

    def test_pixels_determine_size_and_flat_image_stays_blank(self):
        seed, hole = self.fixture()
        raw = np.zeros((SIDE, SIDE), "uint8")
        self.assertIsNone(retry(raw, hole, 25, 1, 0.25))
        for actual in [24, 26]:
            raw.fill(0)
            cv2.circle(raw, (77, 70), actual, 220, -1)
            result = retry(raw, hole, 25, 1, 0.25)
            self.assertIsNotNone(result)
            self.assertAlmostEqual(result["d"], actual * .5, delta=.25)
            self.assertEqual((result["x"], result["y"]), (77, 70))
            self.assertEqual(result["edge_status"], LANDMARK)
            self.assertEqual(hole["edge_status"], "粗轮廓待复核")

    def test_contact_requires_real_rim_and_uncontested_center(self):
        for blank, shift, expected in [(True, 32, 0), (False, 32, 1), (False, 21, 0)]:
            frames, plan, tr, planes = setup()
            planes[1] = np.zeros_like(planes[0]) if blank else planes[0].copy()
            frames[1]["objects"].append(dict(x=80+shift, y=72, r=13))
            self.assertEqual(recover(frames, plan, tr, planes), expected)
            self.assertEqual(plan["localRecovery"]["ringGap"]["peripheralRecovered"], expected)

    def test_explicit_outer_for_irregular_shape_does_not_accept_an_unmeasured_interior(self):
        seed, _ = self.fixture()
        seed.update(freeOutline="原图闭合膜带内侧轮廓", freeOutlineSupport=1)
        raw = np.zeros((SIDE, SIDE), "uint8")
        self.assertEqual(refine_objects(raw,[seed],SIDE,1,False,strategy="free_outline")[0]["edge_status"],
                         seed["freeOutline"])
        measured=refine_objects(raw,[seed],SIDE,1,False,strategy="disk")[0]
        self.assertFalse(measured["edge_status"].startswith("原图"))

    def test_thick_ring_requires_one_closed_ridge_and_no_intervening_center(self):
        from guvstudio.segmentation.outer_edge import _wide_band

        y, x = np.mgrid[:128, :128]
        rho = np.hypot(x - 64, y - 64)
        raw = (20 + 70 * np.exp(-((rho - 17) ** 2) / 7)).astype("float32")
        a = np.arange(96) * np.pi / 48
        obj = dict(x=64, y=64, r=12, poly=np.float32(np.c_[64+12*np.cos(a), 64+12*np.sin(a)]),
                   freeOutline="原图闭合膜带内侧轮廓")
        result = _wide_band(raw, obj, 1, .5, 42)
        self.assertIsNotNone(result)
        self.assertTrue(18 < result["d"] < 21)
        self.assertIsNone(_wide_band(raw, obj, 1, .5, 18))
        self.assertIsNone(_wide_band(raw, dict(obj, freeOutline="原图闭合梯度轮廓"), 1, .5, 50))
        raw[:, :60] = 20
        self.assertIsNone(_wide_band(raw, obj, 1, .5, 42))
