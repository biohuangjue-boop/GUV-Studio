"""Ground truth geometry, remapping and independent field anchors."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.core.geometry import SIDE
from guvstudio.measurement import region_policy as rp
from guvstudio.measurement import region_signal as rs
from guvstudio.review.region_calibration import field_reference
from guvstudio.review.region_preview import RegionPreview


def square(left, top, right, bottom):
    return np.array([[left, top], [right, top], [right, bottom], [left, bottom]], dtype=np.float32)


def row(key, poly):
    o = [None] * 26
    o[0], o[10], o[19] = key, poly.ravel().tolist(), 1
    o[13] = {"0": [0, 0, 2], "1": [0, 0, 7]}
    o[25] = {}
    return o


class RegionPolicy(unittest.TestCase):
    plan = dict(size=SIDE, width=88, height=88)
    widths = (2, 1, 5)

    def test_prepare_and_preview_choose_the_same_first_frame(self):
        # Test the pre-parallel hook separately from the post-review reader.
        # The first analysed frame need not be the first frame in the file.
        poly = square(15, 22, 40, 42)
        source = SimpleNamespace(brightfield=None)
        plan = dict(self.plan, key="F", label="one", times=[8, 9], channels=[0], locator=0, source=source)
        tracks = [{0: dict(poly=poly, edge_status="原图实测")}, {1: dict(poly=poly)}]
        data = SimpleNamespace(channel_names={0: "G"})
        policy = dict(channelName="Cy5", adaptive=True)
        actual = rp.prepare(plan, data, tracks, dict(outsideCohort=None), policy, self.widths)
        self.assertEqual(tuple(actual), self.widths)
        info = plan["regionInfo"]
        self.assertTrue(info["adaptive"])
        self.assertEqual(info["calibration"]["frame"], 9)
        self.assertEqual(info["calibration"]["scope"], "fixed")

    def test_preview_ownership_staleness_and_progress(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "data").mkdir()
            study = root / "data/study.js"
            study.write_text("test")
            p = SimpleNamespace(root=root)
            preview = RegionPreview()

            def run(project, *args, progress):
                self.assertIs(project, p)
                progress(1, 2, "A")
                self.assertEqual(preview.progress(root), dict(current=1, total=2, label="A"))
                self.assertEqual(preview.progress(root.parent), {})
                return "done"

            query = dict(scope="fields", field="A", channel=0, fallback=[2, 1, 5], adaptive=True)
            with (
                patch("guvstudio.selection.postselection.load_project", return_value=p) as load,
                patch("guvstudio.review.region_calibration.profile_fields", side_effect=run),
            ):
                with self.assertRaises(ValueError):
                    preview.profile(root, dict(query, adaptive="false"))
                self.assertEqual(preview.profile(root, query), "done")
                self.assertEqual(preview.progress(root), {})
                preview.profile(root, query)
                load.assert_called_once_with(root)
                self.assertIs(preview.take(root), p)
                self.assertIsNone(preview.take(root))
                preview.profile(root, query)
                study.write_text("changed")
                self.assertIsNone(preview.take(root))
                preview.profile(root, query)
                (root / "分析参数.json").write_text("{}")
                self.assertIsNone(preview.take(root))
                self.assertEqual(load.call_count, 3)

    def mask(self, poly, widths=None, *, neighbours=()):
        obs = row("G1", poly)
        gaps = {}
        w = widths or self.widths
        full = rs.apertures(rs.saved_contours([obs]), self.plan, SIDE, w, neighbours, gaps=gaps)["G1"]
        preview = rs.PreviewContours([obs], neighbours, self.plan, SIDE)
        gap_preview = {}
        aperture = preview.aperture("G1", w, gaps=gap_preview)
        self.assertEqual(gaps, gap_preview)
        self.assertEqual(aperture[0], full[0])
        for a, b in zip(aperture[1], full[1], strict=True):
            np.testing.assert_array_equal(a[0], b[0])
            self.assertEqual(a[1:], b[1:])
        return gaps, full, preview.aperture("G1", w)

    def test_largest_native_buffer_and_fixed_band(self):
        # Rank nine falls at depth five. The strict threshold must be 4.5,
        # leaving the central 3x3 despite the original 7 px inset.
        gaps, adaptive, baseline = self.mask(square(20, 20, 32, 32))
        self.assertEqual(gaps, {"G1": 2.5})
        self.assertEqual(adaptive[1][1][1:], (9, ""))
        self.assertEqual(baseline[1][1][2], "有效像素不足")
        for idx in (0, 2):
            np.testing.assert_array_equal(adaptive[1][idx][0], baseline[1][idx][0])
        raw = np.full((88, 88), 4100, np.uint16)
        raw[25:28, 25:28] = 131
        read = rs.measure(raw, adaptive, 30, None)
        self.assertEqual(read[:2], [4100, 4070])
        self.assertGreater(read[2], 9)
        self.assertEqual(read[5:10], [131, 101, 9, 0, "实测"])
        self.assertFalse((adaptive[1][0][0] & adaptive[1][1][0]).any())
        raw[26, 26] = 65535
        self.assertEqual(rs.measure(raw, adaptive, 30, None)[9], "达到编码上限")

    def test_no_adaptation_for_large_uncertain_or_too_thin(self):
        for polygon in (
            square(10, 10, 41, 42),
            square(10, 10, 16, 16),
            square(5, 10, 75, 16),
            square(-1, 1, 12, 14),
        ):
            gaps, adaptive, baseline = self.mask(polygon)
            self.assertEqual(gaps, {})
            self.assertEqual(adaptive[1][1][1:], baseline[1][1][1:])
        gaps, a, _ = self.mask(square(2, 2, 75, 14))
        self.assertIn("G1", gaps)
        self.assertGreaterEqual(gaps["G1"], 1)
        self.assertGreaterEqual(a[1][1][1], 9)
        # Do not open the mask to compensate for neighbouring objects.
        gaps, adaptive, baseline = self.mask(square(20, 20, 32, 32), neighbours=[square(26, 20, 42, 40)])
        self.assertEqual(gaps, {})
        self.assertTrue(adaptive[1][1][2])
        gaps, adaptive, baseline = self.mask(square(20, 20, 44, 44), neighbours=[square(24, 20, 42, 46)])
        self.assertEqual(gaps, {})
        self.assertTrue(adaptive[1][1][2])
        self.assertEqual(self.mask(square(10, 10, 16, 16), [2, 1, 0.5])[0], {})

    def test_remeasurement_is_channel_independent_and_reversible(self):
        obs = row("G1", square(20, 20, 32, 32))
        frame = dict(objects=[obs])
        source = SimpleNamespace(z=0)
        plan = dict(
            self.plan, source=source, scene=0, channels=[0, 1], availability=[[None, None]], times=[0]
        )
        data = SimpleNamespace(
            plane=lambda s, z, t, c: np.full((88, 88), 10000 if c == 0 else 150, np.uint16)
        )
        info = rp.describe(self.widths, dict(adaptive=True))
        rp.settle(frame, plan, 0, data, info)
        self.assertEqual(frame["regionGaps"], {"G1": 2.5})
        self.assertEqual(rs.saved_widths(dict(regionFluorescence=info), frame, "G1"), [2, 1, 2.5])
        self.assertEqual([obs[25][str(c)][5:8] for c in (0, 1)], [[10000, 9998, 9], [150, 143, 9]])
        rp.settle(frame, plan, 0, data, rs.method(self.widths))
        self.assertNotIn("regionGaps", frame)
        self.assertIsNone(obs[25]["1"][5])

    def test_by_name_refuses_unknown_duplicate_and_brightfield(self):
        def propose(names, bf=None):
            plan = dict(
                self.plan,
                key="F",
                label="field",
                channels=list(names),
                locator=0,
                source=SimpleNamespace(brightfield=bf),
            )
            return field_reference(
                plan, SimpleNamespace(channel_names=names), 0, dict(sourceFrame=7), "Cy5", self.widths
            )

        for result in [propose({0: "EGFP"}), propose({0: "Cy5", 1: "CY5"}), propose({0: "Red", 1: "cy5"}, 1)]:
            self.assertEqual(result["scope"], "fixed")
            self.assertEqual(result["frame"], 7)
            self.assertFalse(result["ok"])
            self.assertEqual(result["widths"], list(self.widths))
        for bad in [
            dict(channelName=0, adaptive=True),
            dict(channelName="x", adaptive=1),
            dict(adaptive=True, channelName="x", fields={}),
            dict(channelName="\t", adaptive=True),
        ]:
            with self.assertRaises(ValueError):
                rp.normalize(bad)


if __name__ == "__main__":
    unittest.main()
