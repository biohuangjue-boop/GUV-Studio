"""Native-pixel signal measurements, and tracking with independently fading GFP."""

import csv
import io
import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analysis
from guvstudio.measurement import region_signal
from guvstudio.reporting import confirmed_stats


class SignalRegions(unittest.TestCase):
    # A square admits an analytical distance map, independent of the rasteriser.
    plan = dict(width=64, height=64, size=64)
    side = 32
    widths = (2, 2, 3)

    @staticmethod
    def square(shift=0):
        xy = np.array([[16, 16], [48, 16], [48, 48], [16, 48]]) + (shift, 0)
        return (xy + 0.5) / 2 - 0.5  # detector has half the native side length

    def setUp(self):
        y, x = np.mgrid[:64, :64]
        self.depth = np.minimum.reduce((x - 16, 48 - x, y - 16, 48 - y))
        self.outside = np.hypot(np.maximum(abs(x - 32) - 16, 0), np.maximum(abs(y - 32) - 16, 0))
        rim, interior = self.expected_masks(*self.widths)
        self.raw = np.full(x.shape, 140, np.uint16)
        self.raw[self.depth >= 0] = 4095  # gap deliberately brighter than either region
        self.raw[rim] = 2000
        self.raw[interior] = 600

    def expected_masks(self, inward, outward, gap):
        rim = (self.depth >= 0) & (self.depth <= inward) | ((self.depth < 0) & (self.outside <= outward))
        return rim, self.depth > inward + gap

    def aperture(self, widths=None, neighbours=(), shift=0):
        obj = dict(edge_status="原图", poly=self.square(shift))
        return region_signal.apertures(
            [("A", obj, 0, None)], self.plan, self.side, widths or self.widths, neighbours
        )["A"]

    def test_inward_outward_and_gap_are_independent_native_pixel_distances(self):
        for widths in (self.widths, (2, 0, 0), (0, 2, 3), (1.5, 1.5, 1.5), (1, 3, 4)):
            with self.subTest(widths=widths):
                bounds, zones = self.aperture(widths)
                for expected, (mask, n, status) in zip(self.expected_masks(*widths), zones, strict=True):
                    actual = np.zeros(self.raw.shape, bool)
                    actual[bounds] = mask
                    np.testing.assert_array_equal(actual, expected)
                    self.assertEqual((n, status), (expected.sum(), ""))

    def test_native_values_are_neither_normalized_nor_mixed_with_gap(self):
        read = region_signal.measure(self.raw, self.aperture(), 140, None)
        self.assertEqual(read, [2000, 1860, 628, 0, "实测", 600, 460, 441, 0, "实测"])
        self.assertEqual(region_signal.paired_difference(read), 1400)
        no_gap = region_signal.measure(self.raw, self.aperture((2, 2, 0)), None, None)
        self.assertEqual(no_gap[0], 2000)
        self.assertGreater(no_gap[5], 600)
        self.assertIsNone(no_gap[1])
        self.assertIsNone(no_gap[6])

    def test_encoding_limit_invalidates_only_affected_region(self):
        for dtype in (np.uint8, np.uint16):
            for x, bad, good in ((16, 0, 5), (32, 5, 0)):
                with self.subTest(dtype=dtype, x=x):
                    raw = np.full(self.raw.shape, 75, dtype)
                    raw[32, x] = np.iinfo(dtype).max
                    read = region_signal.measure(raw, self.aperture(), 100, None)
                    self.assertEqual(read[good : good + 2], [75, -25])
                    self.assertEqual(read[bad : bad + 2], [None, None])
                    self.assertEqual(read[bad + 4], "达到编码上限")
                    self.assertAlmostEqual(read[bad + 3], 100 / read[bad + 2], places=5)
                    self.assertIsNone(region_signal.paired_difference(read))

    def test_neighbours_are_excluded_in_preview_and_batch(self):
        # An unselected nearby GUV contaminates the right edge. Its pixels must
        # be removed regardless of whether its ID is selected for reporting.
        neighbours = [self.square(29)]
        raw = self.raw.copy()
        raw[16:49, 45:] = 65535
        row = [None] * 26
        row[0], row[10], row[19] = "A", self.square().ravel().tolist(), 1024
        preview = region_signal.PreviewContours([row], neighbours, self.plan, self.side)
        batch = self.aperture(neighbours=neighbours)
        read = region_signal.measure(raw, batch, 140, None)
        self.assertEqual(read, region_signal.measure(raw, preview.aperture("A", self.widths), 140, None))
        self.assertEqual((read[0], read[5]), (2000, 600))
        self.assertLess(read[2], 628)
        overlapping = self.aperture(neighbours=[self.square(9)])
        invalid = region_signal.measure(raw, overlapping, 140, None)
        self.assertEqual(invalid[9], "与邻球重叠过多")
        self.assertIsNone(invalid[5])

    def test_missing_contours_clipping_and_insufficient_area_are_flagged(self):
        active = [("A", None, 0, None), ("B", dict(edge_status="仅拟合"), 0, None)]
        zones = region_signal.apertures(active, self.plan, self.side)
        self.assertEqual(zones, {"A": "追踪缺测", "B": "缺少实测轮廓"})
        self.assertEqual(self.aperture(shift=-15), "膜区超出原图")
        read = region_signal.measure(self.raw, self.aperture((2, 2, 14)), 140, None)
        self.assertEqual(read[5:], [None, None, 0, None, "有效像素不足"])
        self.assertEqual(read[0], 2000)

    def test_width_validation_and_legacy_inset(self):
        for invalid in ((0, 0, 3), (1, -0.5, 1), (1.1, 2, 1), (1, 2, 20.5), (True, 1, 0)):
            with self.subTest(widths=invalid), self.assertRaises(ValueError):
                region_signal.normalize(invalid)
        old = {"regionFluorescence": {"membraneHalfWidthPx": 2, "interiorInsetPx": 5}}
        self.assertEqual(region_signal.saved_widths(old), [2, 2, 3])


class KnownMovie:
    """Five native planes per channel. Only file I/O is replaced."""

    channels = (0, 1, 2)
    channel_names = ["At647", "GFP", "Cy5"]
    path = Path("synthetic.czi")
    scenes = [0]
    gfp = (4000, 2800, 1600, 700, 100)
    pixel_um = 0.25

    def __init__(self):
        self.arrays = {}
        self.calls = []
        self.seconds = np.arange(len(self.gfp)) * 60
        y, x = np.mgrid[:180, :250]
        for t, gfp in enumerate(self.gfp):
            radius = 29 + t
            distance = np.hypot(x - (102 + 2 * t), y - (87 + t))
            self.arrays[t, 0] = np.uint16(120 + 3000 * np.exp(-0.5 * ((distance - radius) / 1.2) ** 2))
            self.arrays[t, 1] = np.uint16(np.where(distance < radius - 3, gfp, 100))
            self.arrays[t, 2] = np.uint16(np.where(distance < radius - 3, 2100, 600))

    @property
    def entries(self):
        return {(0, 0, t, c) for t, c in self.arrays}

    def times(self, scene, z, channel):
        return [t for t, c in self.arrays if c == channel]

    def check_plane(self, key):
        return SimpleNamespace(width=250, height=180, geometry=(0, 0, 250, 180))

    def scene_name(self, scene):
        return "Synthetic"

    def plane(self, scene, z, t, c):
        self.calls.append((t, c))
        return self.arrays[t, c]


class QuantitativeMovie(unittest.TestCase):
    def measure(self, movie, locator=0, blank_exterior_at=None):
        src = analysis.Source(str(movie.path), 1, 0, 0, movie.pixel_um, locator_channel=locator)
        opts = replace(
            analysis.smart_options(1, "recommended", None),
            candidate_mode="free_outline",
            segmentation_strategy="free_outline",
            local_tracking=False,
        )
        reference = io.StringIO()
        with patch("guvstudio.imaging.sources.source_data", return_value=movie):
            plan = analysis.plans([src], opts)[0]
            self.assertEqual(plan["locator"], 0)
            self.assertEqual(plan["smartLocator"]["fixed"], locator is not None)
            source = plan["source"]
            movie.calls.clear()
            frames = [
                analysis.extract_frame(source, 0, t, t, None, {0: None}, opts)[1] for t in plan["times"]
            ]
            self.assertEqual(movie.calls, [(t, 0) for t in range(5)])
            tracks, _, _ = analysis.track_field(frames, plan, opts, lambda: None, lambda *args: None)
            self.assertEqual([len(track) for track in tracks], [5])
            track = tracks[0]
            name = analysis.track_guv_id(plan, 0)
            plan["detected_diameters"] = {name: {t: o["d"] for t, o in track.items()}}
            for t, obj in track.items():
                track[t] = analysis.refine_frame(source, 0, t, [obj], "free_outline")[0]
            if blank_exterior_at is not None:
                frames[blank_exterior_at]["exterior"][:] = False
            output = list(
                analysis.measurement_rows(
                    frames, tracks, plan, opts, lambda: None, (csv.writer(reference), None)
                )
            )
        rows = []
        for measured, channels, _ in output:
            self.assertEqual(len(measured), 1)
            p = measured[0][0]
            self.assertEqual(p[0], name)
            self.assertEqual(len(channels), 3)
            for c in channels:
                self.assertEqual(c[8], movie.channel_names[c[7] - 1])
                self.assertEqual(c[9:17], p[13][str(c[7] - 1)])
                self.assertEqual(c[-10:], p[25][str(c[7] - 1)])
            rows.append(p)
        return rows, list(csv.reader(io.StringIO(reference.getvalue())))

    def test_motion_growth_and_fading_gfp_under_fixed_and_automatic_localization(self):
        for locator in (0, None):
            with self.subTest(locator=locator):
                movie = KnownMovie()
                rows, reference = self.measure(movie, locator)
                self.assertEqual(len(set(p[3] for p in rows)), 1)  # fixed core per ID
                for t, (p, gfp, ref) in enumerate(zip(rows, movie.gfp, reference, strict=True)):
                    self.assertAlmostEqual(p[1], 102 + 2 * t, delta=0.5)
                    self.assertAlmostEqual(p[2], 87 + t, delta=0.5)
                    # The closed inner contour is inside the membrane peak.
                    # Compare growth to the known displacement of the same flank.
                    self.assertAlmostEqual(p[20] - rows[0][20], 2 * t * movie.pixel_um, delta=0.2)
                    self.assertAlmostEqual(p[19], math.pi * (p[20] / 2) ** 2, delta=0.001)
                    self.assertEqual(p[5:8], [gfp, gfp - 100, gfp / movie.gfp[0]])
                    self.assertEqual(p[13]["2"][:5], [2100, 2100, 600, 1500, 1])
                    self.assertEqual(p[25]["1"][5:7], [gfp, gfp - 100])
                    self.assertEqual(p[25]["2"][5:7], [2100, 1500])
                    self.assertEqual(
                        (ref[0], int(ref[1]), float(ref[4]), float(ref[5])), (p[0], t + 1, 120, gfp)
                    )
                    self.assertAlmostEqual(float(ref[3]), math.pi * (float(ref[6]) / 2) ** 2, places=6)

    def test_saturated_anchor_missing_channel_and_background(self):
        movie = KnownMovie()
        movie.arrays[0, 1][87, 102] = 65535
        del movie.arrays[1, 2]
        rows, _ = self.measure(movie, blank_exterior_at=3)
        self.assertEqual(rows[0][13]["1"][-1], "达到编码上限")
        self.assertTrue(all(p[7] is None for p in rows))  # no silent re-baselining
        observation = SimpleNamespace(signals=rows[0][13], roi_radius=rows[0][3])
        self.assertEqual(confirmed_stats._signal(observation, 1)[:4], [None] * 4)
        self.assertEqual(confirmed_stats._signal(observation, 2)[:4], [2100, 2100, 600, 1500])
        self.assertNotIn((1, 2), movie.calls)
        self.assertEqual(rows[1][13]["2"], [None] * 6 + [0, "通道缺帧"])
        self.assertEqual(rows[1][25]["2"], [None, None, 0, None, "通道缺帧"] * 2)
        self.assertEqual(rows[2][13]["2"][4], 1)
        self.assertEqual(rows[3][5:7], [700, None])
        self.assertEqual(rows[3][25]["1"][5:7], [700, None])
        self.assertEqual(rows[4][5:7], [100, 0])

    def test_zero_and_negative_corrected_intensities_are_valid_measurements(self):
        image = np.zeros((6, 6), np.uint16)
        aperture = (np.s_[:, :], np.ones_like(image, bool), "实测")
        result = analysis.read_intensity(image, aperture, 120, 0, None)
        self.assertEqual(result, [0, 0, 120, -120, None, 0, 36, "实测"])
        official = confirmed_stats._signal(SimpleNamespace(signals={"0": result}, roi_radius=2), 0)
        self.assertEqual(official[:4], [0, 0, 120, -120])

    def test_background_uses_only_exterior_samples_at_the_twentieth_percentile(self):
        movie = KnownMovie()
        src = analysis.Source(str(movie.path), 1, 0, 0, movie.pixel_um, locator_channel=0)
        opts = analysis.smart_options(1, "recommended", None)
        plan = dict(source=src, scene=0, channels=[1], locator=0, height=180, width=250, size=250)
        exterior = np.zeros_like(movie.arrays[0, 1][::4, ::4], dtype=bool)
        exterior[:10, :10] = True
        movie.arrays[0, 1][::4, ::4][exterior] = np.arange(100, 200)

        def background():
            return analysis._measure_plane(plan, opts, 0, 0, {1: None}, exterior, [], None, None, None, None)[
                3
            ][1]

        with patch("guvstudio.imaging.sources.source_data", return_value=movie):
            self.assertAlmostEqual(background(), 119.8)
            exterior[1:, :] = False  # too little surrounding background for a robust estimate
            self.assertIsNone(background())

    def test_fixed_core_is_not_silently_resized_when_an_object_shrinks(self):
        plan = dict(width=64, height=64, size=64)
        scale = analysis.SIDE / plan["size"]
        center = (32 + 0.5) * scale - 0.5
        obj = dict(x=center, y=center, r=10 * scale)
        fixed = 6 * scale
        aperture = analysis.roi_aperture(obj, fixed, plan)
        self.assertEqual(aperture[2], "实测")
        self.assertEqual(int(aperture[1].sum()), 113)
        for changed, status in (
            (obj | dict(r=5 * scale), "固定 ROI 超出轮廓"),
            (obj | dict(x=(4 + 0.5) * scale - 0.5), "固定 ROI 超出轮廓"),
            (None, "追踪缺测"),
        ):
            aperture = analysis.roi_aperture(changed, fixed, plan)
            result = analysis.read_intensity(None, aperture, 75, 300, None)
            self.assertEqual(result, [None, None, 75, None, None, None, 0, status])


if __name__ == "__main__":
    unittest.main()
