"""Native-pixel signal measurements, and tracking with independently fading GFP."""

import csv
import io
import json
import math
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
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
                expected_masks = [*self.expected_masks(*widths), self.depth >= 0]
                for expected, (mask, n, status) in zip(expected_masks, zones, strict=True):
                    actual = np.zeros(self.raw.shape, bool)
                    actual[bounds] = mask
                    np.testing.assert_array_equal(actual, expected)
                    self.assertEqual((n, status), (expected.sum(), ""))

    def test_core_and_contour_means_have_different_denominators(self):
        from guvstudio.measurement.quantification import circle_pixels, read_intensity

        y, x = np.mgrid[:64, :64]
        core = (x - 32) ** 2 + (y - 32) ** 2 <= 6**2
        self.raw[core] = 100
        aperture = (*circle_pixels(self.raw.shape, 32, 32, 6), "实测")
        signal = read_intensity(self.raw, aperture, 140, None, None)
        regions = region_signal.measure(self.raw, self.aperture(), 140, None)
        rim, interior = self.expected_masks(*self.widths)
        self.assertFalse(np.any(rim & interior))
        self.assertTrue(np.all(interior[core]))
        self.assertEqual((signal[0], signal[3], signal[6]), (100, -40, 113))
        self.assertEqual((regions[2], regions[7]), (628, 441))
        self.assertGreater(min(regions[0], regions[5]), signal[0])
        for offset, background in ((0, 0), (1, 140)):
            weighted = (regions[offset] * regions[2] + regions[5 + offset] * regions[7]) / (
                regions[2] + regions[7]
            )
            self.assertAlmostEqual(weighted, self.raw[rim | interior].mean() - background)
            self.assertAlmostEqual(regions[10 + offset], self.raw[self.depth >= 0].mean() - background)
            self.assertNotAlmostEqual(weighted, regions[10 + offset])

    def test_native_values_are_neither_normalized_nor_mixed_with_gap(self):
        read = region_signal.measure(self.raw, self.aperture(), 140, None)
        self.assertEqual(read[:10], [2000, 1860, 628, 0, "实测", 600, 460, 441, 0, "实测"])
        mean = self.raw[self.depth >= 0].mean()
        self.assertEqual(read[10:], [mean, mean - 140, 1089, 0, "实测"])
        self.assertEqual(region_signal.paired_difference(read), 1400)
        no_gap = region_signal.measure(self.raw, self.aperture((2, 2, 0)), None, None)
        self.assertEqual(no_gap[0], 2000)
        self.assertGreater(no_gap[5], 600)
        self.assertIsNone(no_gap[1])
        self.assertIsNone(no_gap[6])
        self.assertEqual(no_gap[10:], [mean, None, 1089, 0, "实测"])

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
                    self.assertEqual(read[10:13], [None, None, 1089])
                    self.assertEqual(read[14], "达到编码上限")
                    self.assertIsNone(region_signal.paired_difference(read))

    def test_whole_includes_inner_membrane_and_gap_but_no_exterior_band(self):
        raw = np.full(self.raw.shape, 75, np.uint16)
        raw[32, 15] = 65535
        read = region_signal.measure(raw, self.aperture(), 100, None)
        self.assertEqual(read[4], "达到编码上限")
        self.assertEqual(read[10:], [75, -25, 1089, 0, "实测"])
        raw[32, 15], raw[32, 20] = 75, 65535
        read = region_signal.measure(raw, self.aperture(), 75, None)
        self.assertEqual((read[4], read[9], read[14]), ("实测", "实测", "达到编码上限"))

    def test_whole_is_independent_of_width_neighbours_and_half_pixel_rounding(self):
        obj = dict(edge_status="原图", poly=self.square() + 0.25)
        expected = None
        for outward in (0, 0.5, 2, 3, 4, 20):
            widths = (1, outward, outward)
            neighbours = [self.square(6)] if outward else ()
            aperture = region_signal.apertures(
                [("A", obj, 0, None)], self.plan, self.side, widths, neighbours
            )["A"]
            read = region_signal.measure(self.raw, aperture, 140, None)
            self.assertEqual(read[14], "实测")
            if expected is None:
                expected = read[10:]
            self.assertEqual(read[10:], expected)

    def test_large_mask_is_unchanged_when_membrane_padding_crosses_the_memory_guard(self):
        plan = dict(width=1100, height=1100, size=1100)
        poly = [[51.4, 51.4], [1046.6, 51.4], [1046.6, 1046.6], [51.4, 1046.6]]
        active = [("A", dict(edge_status="原图", poly=poly), 0, None)]
        raw = np.full((1100, 1100), 500, np.uint16)
        raw[51] = 100
        for out in (0, 20):
            aperture = region_signal.apertures(active, plan, 1100, (1, out, 0))["A"]
            read = region_signal.measure(raw, aperture, 400, None)
            self.assertEqual(read[10:], [500, 100, 995**2, 0, "实测"])

    def test_concave_outline_uses_actual_contour_instead_of_a_fitted_circle(self):
        shape = [[10, 10], [40, 10], [40, 20], [20, 20], [20, 40], [10, 40]]
        obj = dict(edge_status="仅拟合", poly=self.square(), measured_outline=shape)
        aperture = region_signal.apertures([("A", obj, 0, None)], self.plan, 64)["A"]
        expected = np.zeros_like(self.raw, bool)
        expected[10:41, 10:21] = True
        expected[10:21, 10:41] = True
        self.raw[~expected] = 65535
        read = region_signal.measure(self.raw, aperture, 100, None)
        self.assertEqual(read[12:], [561, 0, "实测"])
        self.assertEqual(read[10], self.raw[expected].mean())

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
        self.assertEqual(read[12], 1089)
        self.assertEqual(read[14], "达到编码上限")
        self.assertLess(read[2], 628)
        overlapping = self.aperture(neighbours=[self.square(9)])
        invalid = region_signal.measure(raw, overlapping, 140, None)
        self.assertEqual(invalid[9], "与邻球重叠过多")
        self.assertIsNone(invalid[5])

    def test_missing_contours_clipping_and_insufficient_area_are_flagged(self):
        active = [("A", None, 0, None), ("B", dict(edge_status="仅拟合"), 0, None)]
        zones = region_signal.apertures(active, self.plan, self.side)
        self.assertEqual(zones, {"A": "追踪缺测", "B": "缺少实测轮廓"})
        self.assertEqual(region_signal.measure(self.raw, zones["B"], 140, None)[14], "缺少实测轮廓")
        edge = region_signal.measure(self.raw, self.aperture(shift=-15), 140, None)
        self.assertEqual((edge[4], edge[9]), ("膜区超出原图", "实测"))
        self.assertEqual(edge[7], 441)
        self.assertEqual(edge[12:], [1089, 0, "实测"])
        outside = region_signal.measure(self.raw, self.aperture(shift=-17), 140, None)
        self.assertEqual(outside[5:10], [None, None, 0, None, "轮廓超出原图"])
        self.assertEqual(outside[10:], [None, None, 0, None, "轮廓超出原图"])
        read = region_signal.measure(self.raw, self.aperture((2, 2, 14)), 140, None)
        self.assertEqual(read[5:10], [None, None, 0, None, "有效像素不足"])
        self.assertEqual(read[0], 2000)
        obj = dict(edge_status="原图", poly=self.square() / 32 + 5)
        tiny = region_signal.apertures([("A", obj, 0, None)], self.plan, self.side)["A"]
        self.assertEqual(region_signal.measure(self.raw, tiny, 140, None)[14], "有效像素不足")

    def test_outward_padding_crosses_border_without_losing_complete_interior(self):
        plan = dict(width=64, height=64, size=64)
        raw = np.full((64, 64), 100, np.uint16)
        poly = [[2, 8], [26, 8], [26, 32], [2, 32]]
        obj = dict(edge_status="原图", poly=poly)
        active = [("A", obj, 0, None)]
        row = ["A"] + [None] * 25
        row[10], row[19] = np.asarray(poly).ravel().tolist(), 576
        preview = region_signal.PreviewContours([row], [], plan, 64)
        for out, expected in ((1.5, "实测"), (3, "膜区超出原图")):
            widths = (1.5, out, 1.5)
            aperture = region_signal.apertures(active, plan, 64, widths)["A"]
            result = region_signal.measure(raw, aperture, 120, None)
            self.assertEqual(result, region_signal.measure(raw, preview.aperture("A", widths), 120, None))
            self.assertEqual(result[4], expected)
            self.assertEqual(result[5:10], [100, -20, 289, 0, "实测"])
            self.assertEqual(result[10:], [100, -20, 625, 0, "实测"])
            if out == 3:
                self.assertIsNone(region_signal.paired_difference(result))
                old = [None, None, 0, None, expected] * 2
                self.assertEqual(result, region_signal.measure(raw, aperture, 120, None, saved_pair=old))

    def test_legacy_readings_keep_their_original_values_and_cannot_invent_whole(self):
        old = [11, 9, 100, 0, "实测", 22, 20, 300, 0, "实测"]
        row = ["A"] + [None] * 24 + [{"0": old}]
        padded = region_signal.from_observation(row, 0)
        self.assertEqual(padded[:10], old)
        self.assertEqual(padded[10:], [None, None, None, None, "未保存全轮廓读数"])
        self.assertEqual(len(row[25]["0"]), 10)
        measured = region_signal.measure(self.raw, self.aperture(), 140, None, saved_pair=old)
        self.assertEqual(measured[:10], old)
        self.assertEqual(measured[10:], region_signal.measure(self.raw, self.aperture(), 140, None)[10:])
        row[25] = {"0": measured}
        frame = {"objects": [row], "sourceFrame": 1}
        field = {"key": "F", "channels": [{"id": 0}]}
        for saved in (old, measured):
            cache = io.StringIO(json.dumps(["F", 1, [["A", {"0": saved}]]]))
            region_signal._restore(cache, field, frame)
            self.assertEqual(row[25]["0"], measured)

    def test_width_validation_and_legacy_inset(self):
        for invalid in ((0, 0, 3), (1, -0.5, 1), (1.1, 2, 1), (1, 2, 20.5), (True, 1, 0)):
            with self.subTest(widths=invalid), self.assertRaises(ValueError):
                region_signal.normalize(invalid)
        old = {"regionFluorescence": {"membraneHalfWidthPx": 2, "interiorInsetPx": 5}}
        self.assertEqual(region_signal.saved_widths(old), [2, 2, 3])

    def test_remeasure_and_undo_a_legacy_project_add_whole_without_rewriting_the_source(self):
        from guvstudio.reporting.tables import CHANNEL_HEADERS

        old = [11, 9, 100, 0, "实测", 22, 20, 300, 0, "实测"]
        row = ["A"] + [None] * 24 + [{"0": old}]
        row[10] = ((self.square() + 0.5) * analysis.SIDE / self.side - 0.5).ravel().tolist()
        row[13], row[19] = {"0": [11, 10, 140]}, 1024
        field = dict(
            key="F",
            file="F",
            label="F",
            channels=[{"id": 0}],
            frames=[dict(sourceFrame=1, objects=[row])],
            regionFluorescence={"version": 2},
        )
        source = SimpleNamespace(z=0)
        plan = dict(self.plan, source=source, channels=[0], availability=[{0: None}], times=[0], scene=0)
        data = SimpleNamespace(plane=lambda *args: self.raw)
        with TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            original, stage, undo = (Path(tmp) / name for name in ("old", "new", "undo"))
            for root in (original, stage, undo):
                (root / "results").mkdir(parents=True)
                (root / "data").mkdir()
            name = "results/多通道荧光实测.csv"
            with (original / name).open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow([*CHANNEL_HEADERS[:4], "原始帧", *CHANNEL_HEADERS[5:9], *["旧表头"] * 19])
                writer.writerow(["F", "a", "F", 1, 1, 0, "A", 1, "GFP", *([0] * 9), *old])
            before = (original / name).read_bytes()
            settings = {"regionWidths": list(region_signal.DEFAULT)}
            project = SimpleNamespace(root=original, fields=[field], study={"simpleAnalysis": settings})
            with (
                patch("guvstudio.project.originals._attach", return_value=[source]),
                patch("guvstudio.project.originals._restore_plan", return_value=plan),
                patch("guvstudio.imaging.sources.source_data", return_value=data),
            ):
                region_signal.remeasure(project, stage, self.widths, lambda *args: None, lambda: None)
            new = row[25]["0"]
            self.assertEqual(new[10], self.raw[self.depth >= 0].mean())
            self.assertEqual(field["regionFluorescence"]["version"], 3)
            project.root = stage
            settings["regionWidths"] = list(self.widths)
            with patch("guvstudio.project.originals._attach", side_effect=AssertionError):
                region_signal.remeasure(
                    project, undo, region_signal.DEFAULT, lambda *args: None, lambda: None
                )
            self.assertEqual(row[25]["0"], [*old, *new[10:]])
            self.assertEqual((original / name).read_bytes(), before)
            for folder in (stage, undo):
                with (folder / name).open(encoding="utf-8-sig", newline="") as f:
                    head, record = list(csv.reader(f))
                self.assertEqual(head[4], "原始帧")
                self.assertEqual(head[9:], CHANNEL_HEADERS[9:])
                self.assertEqual(len(record), len(head))
                self.assertEqual(float(record[28]), new[10])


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
                self.assertEqual(c[18:], p[25][str(c[7] - 1)])
                self.assertEqual(len(c[18:]), len(region_signal.HEADERS))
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
        # Saturation invalidates the core and whole but not the shared background or membrane.
        self.assertEqual(confirmed_stats._signal(observation, 1)[:4], [None, None, 100, None])
        self.assertEqual(rows[0][25]["1"][14], "达到编码上限")
        self.assertEqual(rows[0][25]["1"][4], "实测")
        self.assertEqual(confirmed_stats._signal(observation, 2)[:4], [2100, 2100, 600, 1500])
        self.assertNotIn((1, 2), movie.calls)
        self.assertEqual(rows[1][13]["2"], [None] * 6 + [0, "通道缺帧"])
        self.assertEqual(rows[1][25]["2"], [None, None, 0, None, "通道缺帧"] * 3)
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
