"""Known diameter trajectories and the selected-observation path used by Event."""

import csv
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.agent.index import clear_in_range
from guvstudio.measurement import region_signal
from guvstudio.measurement.size import final_size
from guvstudio.reporting import size_events as events
from guvstudio.reporting import statistics as simple_stats
from guvstudio.selection import cohort as cohortrules
from guvstudio.selection.best_tracks import rank
from guvstudio.selection.postselection import Project, SelectionSpec, export_selection, prepare_field

CONFIG = dict(change=10, gap=15, minFrames=2, overlap=25)
FIELD = dict(key="01_00", label="S1", pixelScale=0.5, spatialUnit="µm")


def trajectory(diameters, x=0):
    return {
        t: events.Point(t, (t - 1) * 0.5, d, d * d * 0.75, x, 0)
        for t, d in enumerate(diameters, 1)
        if d is not None
    }


def pairs(tracks, **overrides):
    return [e for e in events.detect(tracks, CONFIG | overrides) if e[4]]


class EventDetection(unittest.TestCase):
    def test_disabled_defaults_and_invalid_parameters(self):
        self.assertIsNone(events.settings(None))
        self.assertEqual(events.settings(dict(change=10, gap=15)), CONFIG)
        for invalid in (
            dict(change=0),
            dict(change=10.5),
            dict(gap=True),
            dict(minFrames=1),
            dict(overlap=101),
            dict(overlap=-1),
            dict(other=5),
        ):
            with self.subTest(patch=invalid), self.assertRaises(ValueError):
                events.settings(CONFIG | invalid)

    def test_extrema_duration_and_measured_area(self):
        track = trajectory([10, 11, 12, 11, 10])
        tracks = {"A": track}
        track[3] = events.Point(3, 1, 12, 120, 0, 0)  # an independently measured area
        changes = events.detect(tracks, CONFIG)
        self.assertEqual([e[:3] for e in changes], [(1, 3, "变大"), (3, 5, "变小")])
        self.assertEqual(events.detect(tracks, CONFIG | dict(minFrames=4)), [])
        row = dict(zip(events.HEADERS, events.row(FIELD, changes[0], tracks, CONFIG), strict=True))
        self.assertAlmostEqual(row["A直径变化(%)"], 20)
        self.assertAlmostEqual(row["A截面积变化(%)"], 60)
        self.assertEqual((row["连续帧数"], row["结束时间(min)"]), (3, 1))
        self.assertEqual(row["B编号"], "")

    def test_threshold_is_inclusive_and_relative_to_initial_diameter(self):
        for ds, kinds in [
            ([10, 11], ["变大"]),
            ([11, 10], []),
            ([10, 9], ["变小"]),
            ([10, 10.99], []),
            ([10, 10.4, 10.8, 11], ["变大"]),
        ]:
            with self.subTest(ds=ds):
                self.assertEqual([e[2] for e in events.detect({"A": trajectory(ds)}, CONFIG)], kinds)

    def test_gaps_spikes_and_impossible_centroid_jumps_break_events(self):
        jumped = trajectory([10, 11, 12])
        jumped[2] = events.Point(2, 0.5, 11, 100, 100, 0)
        for track in (trajectory([10, None, 12]), trajectory([10, 16, 10]), jumped, {}):
            with self.subTest(track=track):
                self.assertEqual(events.detect({"A": track}, CONFIG), [])
        resumed = events.detect({"A": trajectory([10, None, 12, 14])}, CONFIG)
        self.assertEqual([e[:3] for e in resumed], [(3, 4, "变大")])

    def test_pair_types_signed_spacing_and_timing(self):
        rising, falling = [10, 11, 12], [12, 11, 10]
        for a, b, kind in (
            (rising, falling, "一大一小"),
            (rising, rising, "同步变大"),
            (falling, falling, "同步变小"),
        ):
            with self.subTest(kind=kind):
                tracks = {"B": trajectory(b, 11), "A": trajectory(a)}
                grouped = pairs(tracks)
                self.assertEqual(len(grouped), 1)
                self.assertEqual(grouped[0][:5], (1, 3, kind, "A", "B"))
                self.assertEqual(grouped[0][5:7], (0, 0) if a != b else (-1, 1))
                self.assertEqual(grouped[0][7], 100)

    def test_too_far_deep_overlap_and_interrupted_contact_reject_pair_only(self):
        for spacing in (13, 8.5):
            tracks = {"A": trajectory([10, 11, 12]), "B": trajectory([12, 11, 10], spacing)}
            self.assertEqual(len(events.detect(tracks, CONFIG)), 2)
            self.assertFalse(pairs(tracks))
        tracks = {"A": trajectory([10, 11, 12]), "B": trajectory([12, 11, 10], 12)}
        self.assertEqual(len(pairs(tracks, gap=10)), 1)
        self.assertFalse(pairs(tracks, gap=9))
        tracks["B"][2] = events.Point(2, 0.5, 11, 100, 13, 0)
        self.assertFalse(pairs(tracks))

    def test_temporal_overlap_threshold_compares_normalized_step_sizes(self):
        tracks = {"A": trajectory([10, 11.9, 12]), "B": trajectory([10, 10.1, 12], 11)}
        self.assertFalse(pairs(tracks, overlap=11))
        self.assertAlmostEqual(pairs(tracks, overlap=10)[0][7], 10)

    def test_one_change_interval_is_never_scored_as_synchrony(self):
        for a, b, direction in [
            ([10, 12], [10, 12], "变大"),
            ([12, 10], [12, 10], "变小"),
            ([10, 12], [12, 10], "一大一小"),
        ]:
            tracks = {"A": trajectory(a), "B": trajectory(b, 11)}
            for threshold in (0, 25, 100):
                (pair,) = pairs(tracks, overlap=threshold)
                self.assertEqual(pair[2], f"邻近{direction}（待核）")
                self.assertIsNone(pair[7])
            self.assertFalse(pairs(tracks, minFrames=3))
        # Nominally three measurements, but one track contains just one rising interval.
        tracks = {"A": trajectory([10, 10, 12]), "B": trajectory([10, 11, 12], 11)}
        event = events.pair_event(("A", 1), ("B", 1), 1, 3, [1, 0, -1], tracks, 0.1)
        self.assertIsNone(event[7])

    @unittest.skipUnless(shutil.which("node"), "Node.js required for offline-view parity")
    def test_offline_event_rows_match_python_in_calibrated_units(self):
        path = Path(__file__).resolve().parents[1] / "viewer" / "size_events.js"
        field = FIELD | dict(frames=[dict(sourceFrame=t, minute=(t - 1) * 0.5) for t in range(1, 6)])
        tracks = {
            "A": trajectory([10, 11, 12, 11, 10]),
            "B": trajectory([12, 11, 10, 11, 12], 12),
            "C": trajectory([10, None, 12, 12, 12], 90),
            "D": trajectory([10, 12], 150),
            "E": trajectory([10, 12], 161),
        }
        view = dict(tracks=[])
        for name, track in tracks.items():
            rows = [
                [t - 1, dict(d=p.d, area=p.area, nativeX=p.x / field["pixelScale"], nativeY=0)]
                for t, p in track.items()
            ]
            view["tracks"].append(dict(id=name, rows=rows))
        for flag in ("candidate", "removed"):
            view["tracks"].append(dict(id=flag, rows=view["tracks"][0]["rows"], **{flag: True}))
        view["tracks"].append(
            dict(id="ambiguous", rows=[[i, p | dict(provisional=True)] for i, p in view["tracks"][0]["rows"]])
        )
        payload = json.dumps(dict(field=field, view=view, config=CONFIG))
        script = """
        global.window = {};
        require(process.argv[1]);
        const {field, view, config} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
        const api = window.GUVSizeEvents;
        const rows = api.detect(field, view, config).map(e => api.row(field, e, config));
        console.log(JSON.stringify([api.headers, rows]));
        """
        result = subprocess.run(
            ["node", "-e", script, str(path)],
            input=payload,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=15,
        )
        headers, actual = json.loads(result.stdout)
        expected = [events.row(field, e, tracks, CONFIG) for e in events.detect(tracks, CONFIG)]
        self.assertEqual(headers, events.HEADERS)
        self.assertEqual(actual, expected)


def observed(n, d, *, measured=True, clear=True, certain=True):
    """Minimal saved measurement, using the same field layout as analysis.measurement_rows."""
    p = [None] * 26
    p[0] = f"01_00_G{n:02d}"
    p[1:4] = [24 * (n - 1), 40, 2]
    p[8] = "逐帧全场" if certain else "身份待定"
    p[13] = {"1": [150, 150, 100, 50, 1, 0, 40, "实测"]}
    if measured:
        p[19:21] = [d * d * 0.75, d]
        p[22] = "原图闭合轮廓"
    p[23] = d
    p[24] = dict(keep=clear, reasons=[])
    return p


class Rows(list):
    writerow = list.append


def field_of(*frames, size=(10, 12)):
    return FIELD | dict(
        smartSizeRange=size,
        signalUnit="ADU",
        primary=1,
        cohortMode="all_frames",
        channels=[dict(id=1, name="GFP")],
        frames=[dict(sourceFrame=t, minute=(t - 1) * 0.5, objects=rows) for t, rows in enumerate(frames, 1)],
    )


def selected(field, mode="all", masks=(), **kwargs):
    writers = {key: Rows() for key in simple_stats.FILES}
    writers["masks"] = {field["key"]: masks}
    cohort = cohortrules.normalize(dict(mode=mode, frames={field["key"]: 2}), [field])
    report, _ = simple_stats._write_field(
        cohortrules.analysis_window(field, cohort),
        kwargs.pop("clear_only", False),
        writers,
        lambda *args: None,
        lambda: None,
        cohortrules.membership_frame(cohort, field["key"]),
        **kwargs,
    )
    result = {k: [dict(zip(simple_stats.HEADERS[k], row)) for row in writers[k]] for k in simple_stats.FILES}
    return report, result


class EventSelection(unittest.TestCase):
    def export(self, directory, field, **options):
        stage = Path(directory) / "stats"
        study = dict(fields=[field], simpleAnalysis=options)
        # Exercise the real CSV publication pipeline without drawing figures.
        with patch.object(simple_stats, "_figures", return_value=[]):
            simple_stats.write_results(directory, stage, clear_only=True, study=study)
        return stage

    def test_anchor_keeps_ids_through_size_change_never_refills_missing_frames(self):
        field = field_of(
            [observed(1, 8)],
            [observed(1, 10), observed(2, 12), observed(3, 13)],
            [observed(1, 14), observed(3, 11)],
            [observed(2, 6), observed(3, 11)],
        )
        for mode, expected in [
            ("anchor", [(2, 2), (3, 1), (4, 1)]),
            ("reference", [(1, 1), (2, 2), (3, 1), (4, 1)]),
            ("since", [(2, 2), (3, 1), (4, 1)]),
            ("all", [(1, 0), (2, 2), (3, 1), (4, 1)]),
        ]:
            with self.subTest(mode=mode):
                report, tables = selected(field, mode)
                counts = tables["counts"]
                self.assertEqual([(r["原始帧"], r["入选数"]) for r in counts], expected)
                later = [r["GUV编号"] for r in tables["observations"] if r["原始帧"] > 2]
                if mode in ("anchor", "reference"):
                    self.assertEqual(report["referenceMembers"], ["01_00_G01", "01_00_G02"])
                    self.assertEqual(later, ["01_00_G01", "01_00_G02"])
                    self.assertEqual(counts[-1]["本帧对照组缺测数"], 1)
                else:
                    self.assertEqual(later, ["01_00_G03", "01_00_G03"])
        self.assertEqual(len(field["frames"]), 4)  # changing modes must leave source data intact

    def test_exact_diameter_cutoff_and_missing_measurements_are_distinct(self):
        field = field_of(
            [observed(1, 9.99), observed(2, 10, measured=False), observed(3, 10.01)], size=(10, 10)
        )
        _, tables = selected(field)
        (count,) = tables["counts"]
        self.assertEqual((count["入选数"], count["尺寸实测数"]), (0, 0))
        self.assertIsNone(count["实测直径中位数"])
        self.assertEqual(tables["observations"], [])
        # With no size bounds, retain valid signals even when a contour was not measured.
        field["smartSizeRange"] = (0, 0)
        _, tables = selected(field)
        self.assertEqual(tables["counts"][0]["入选数"], 3)
        self.assertIsNone(tables["observations"][1]["实测截面积"])
        self.assertEqual(tables["signals"][1]["固定核心平均荧光（原始）"], 150)

    def test_measured_size_applies_to_selection_ranking_and_reference_in_calibrated_units(self):
        rows = []
        for d in (10, 12, 14):
            one, two = observed(1, d), observed(2, 14)
            one[23], two[23] = 24, 11
            for o in (one, two):
                o[24].update(edgeCoverage=0.9, gapFraction=0.0)
            rows.append([one, two])
        field = field_of(*rows)
        self.assertEqual([len(f) for f in rank(field, top_n=1, clear_only=True)["kept"]], [1, 1, 0])
        fixed = rank(field, top_n=1, clear_only=True, reference_frame=2)
        self.assertEqual(fixed["selected"], [1])
        self.assertEqual(fixed["kept"], [[0], [0], [0]])
        self.assertEqual([r["原始帧"] for r in selected(field)[1]["observations"]], [1, 2])
        self.assertEqual([r["原始帧"] for r in selected(field, "reference")[1]["observations"]], [1, 2, 3])
        self.assertEqual([r["原始帧"] for r in selected(field, "anchor")[1]["observations"]], [2, 3])
        self.assertTrue(clear_in_range(rows[0][0], [10, 12], "standard"))
        self.assertFalse(clear_in_range(rows[0][1], [10, 12], "standard"))

    def test_circle_measurement_and_independent_contour_do_not_overwrite_each_other(self):
        o = observed(1, 9)
        o[4], o[11], o[14], o[23] = 12, 113.1, "原图拟合圆", 23
        field = field_of([o], size=(0, 12)) | dict(circleSize=True)
        spec = SelectionSpec(minimum=12, maximum=12)
        self.assertTrue(prepare_field(field, spec).preview(1)["rows"][0]["selected"])
        self.assertFalse(prepare_field(field | {"circleSize": False}, spec).preview(1)["rows"][0]["selected"])
        (row,) = selected(field)[1]["observations"]
        self.assertEqual((row["实测等效直径"], row["独立闭合轮廓实测直径"]), (12, 9))
        with TemporaryDirectory() as temp:
            root = Path(temp)
            output = export_selection(Project(root / "src", {}, [field], (), {}), spec, root / "out")
            with (output / "重筛逐球明细.csv").open(encoding="utf-8-sig", newline="") as stream:
                (record,) = list(csv.DictReader(stream))
                self.assertEqual(float(record["筛选口径的当帧直径"]), 12)
                self.assertEqual(float(record["实测等效直径"]), 12)
                self.assertEqual(float(record["原始检测直径"]), 23)
                self.assertEqual(record["尺寸单位"], "µm")
                self.assertNotIn(None, record)
        self.assertEqual(final_size(o[:15]), (12, 113.1))
        for bad in (None, float("nan"), 0, False):
            o[19] = bad
            self.assertEqual(final_size(o), (None, None))
        o[14] = "估计"
        self.assertEqual(final_size(o, True), (None, None))
        self.assertFalse(clear_in_range(o, [0, 25], "standard", True))

    def test_event_csv_uses_only_valid_selected_observations(self):
        field = field_of(
            *[
                [
                    observed(1, d),
                    observed(2, 22 - d),
                    observed(3, d, clear=False),
                    observed(4, d, certain=False),
                    observed(5, d, measured=(d != 11)),
                    observed(6, d),
                ]
                for d in (10, 11, 12)
            ]
        )
        for masks, expected in [((), {"变大": 1, "变小": 1, "一大一小": 1}), (("2:01_00_G01",), {"变小": 1})]:
            with self.subTest(masks=masks), TemporaryDirectory() as directory:
                stage = self.export(
                    directory,
                    field,
                    eventDetection=CONFIG,
                    excludedObservations={field["key"]: list(masks)},
                    excludedIds={field["key"]: ["01_00_G06"]},
                )
                settings = json.loads((stage / "统计设置.json").read_text(encoding="utf8"))
                self.assertEqual(settings["eventCounts"], expected)
                with (stage / events.FILE).open(encoding="utf-8-sig", newline="") as stream:
                    out = list(csv.DictReader(stream))
                self.assertEqual(len(out), sum(expected.values()))
                if not masks:
                    (pair,) = [r for r in out if r["B编号"]]
                    self.assertEqual((pair["A编号"], pair["B编号"]), ("01_00_G01", "01_00_G02"))
                    # Centers are 24 native pixels apart at 0.5 µm/px.
                    self.assertAlmostEqual(float(pair["最小有符号边缘间距"]), 1)
                    self.assertAlmostEqual(float(pair["同步变化重合(%)"]), 100)

    def test_short_pair_csv_and_counts_are_distinct_from_scored_pairs(self):
        field = field_of(*[[observed(1, d), observed(2, 22 - d)] for d in (10, 12)])
        with TemporaryDirectory() as directory:
            stage = self.export(directory, field, eventDetection=CONFIG)
            settings = json.loads((stage / "统计设置.json").read_text(encoding="utf8"))
            self.assertEqual(settings["eventCounts"], {"变大": 1, "变小": 1, "邻近一大一小（待核）": 1})
            with (stage / events.FILE).open(encoding="utf-8-sig", newline="") as stream:
                (pair,) = [r for r in csv.DictReader(stream) if r["B编号"]]
            self.assertEqual(pair["事件类型"], "邻近一大一小（待核）")
            self.assertEqual(pair["同步变化重合(%)"], "")

    def test_track_moments_separate_frames_channels_sizes_and_unresolved_ids(self):
        from guvstudio.reporting import track_summary
        from guvstudio.reporting.fluorescence import CORE_RAW, CORE_NET

        a, b, c = [observed(1, v) for v in (10, 12, 12)]
        missing_size = observed(1, 12, measured=False)
        unresolved = observed(2, 11, certain=False)
        field = field_of([a, unresolved], [b], [], [c], [missing_size], size=(0, 0))
        field["channels"].append(dict(id=2, name="Cy5"))
        field["regionFluorescence"] = region_signal.method((2, 3, 1))
        a[13]["1"] = [0, 0, 10, -10, None, 0, 10, "实测"]
        b[13]["1"] = [20, 20, 10, 10, None, 0, 200, "实测"]
        c[13]["1"] = [900, 900, 10, 890, None, 2, 20, "达到编码上限"]
        missing_size[13] = {"2": [70, 70, None, None, None, 0, 20, "实测"]}
        a[25] = {"1": [4, -6, 40, 0, "实测", 0, -10, 90, 0, "实测", 24, 14, 170, 0, "实测"]}
        b[25] = {"1": [6, -4, 50, 0, "实测", None, None, 0, None, "有效像素不足"]}
        c[25] = {"1": [10, 0, 50, 0, "实测", 8, -2, 90, 0, "实测"]}
        with TemporaryDirectory() as folder:
            stage = self.export(folder, field)
            with (stage / "按编号轨迹.csv").open(encoding="utf-8-sig", newline="") as fp:
                (track,) = csv.DictReader(fp)
            with (stage / track_summary.CHANNELS).open(encoding="utf-8-sig", newline="") as fp:
                gfp, cy5 = csv.DictReader(fp)
            self.assertTrue((stage / track_summary.PAGE).exists())
            self.assertIn(track_summary.PAGE, (stage / "index.html").read_text("utf8"))
            self.assertEqual(track["入选身份明确帧数"], "4")
            self.assertEqual(track["入选尺寸实测帧数"], "3")
            self.assertAlmostEqual(float(track["实测等效直径均值"]), 34 / 3)
            self.assertAlmostEqual(float(track["实测等效直径样本标准差"]), (4 / 3) ** 0.5)
            self.assertEqual((gfp[CORE_RAW + "有效帧数"], gfp[CORE_RAW + "均值"]), ("2", "10.0"))
            self.assertAlmostEqual(float(gfp[CORE_NET + "样本标准差"]), 200 ** 0.5)
            self.assertEqual(gfp[CORE_NET + "均值"], "0.0")
            self.assertEqual(gfp[region_signal.HEADERS[10] + "有效帧数"], "1")
            self.assertEqual(gfp[region_signal.HEADERS[0] + "有效帧数"], "3")
            self.assertEqual(gfp[region_signal.DELTA + "有效帧数"], "2")
            self.assertEqual(gfp[region_signal.DELTA + "均值"], "3.0")
            self.assertEqual((cy5[CORE_RAW + "均值"], cy5[CORE_RAW + "样本标准差"]), ("70.0", ""))
            self.assertEqual((cy5[CORE_NET + "有效帧数"], cy5[CORE_NET + "均值"]), ("0", ""))

    def test_track_summary_respects_start_and_keeps_singletons_without_inventing_sd(self):
        from guvstudio.reporting import track_summary

        field = field_of([observed(1, 10)], [observed(1, 11)], [observed(1, 12)])
        with TemporaryDirectory() as folder:
            stage = self.export(
                folder, field, cohort=dict(mode="since", frames={"01_00": 2}), shapeMode="off",
                excludedObservations={"01_00": ["2:01_00_G01"]},
            )
            with (stage / "按编号轨迹.csv").open(encoding="utf-8-sig", newline="") as f:
                (row,) = csv.DictReader(f)
            self.assertEqual(row["首次入选原始帧"], "3")
            self.assertEqual(float(row["实测等效直径均值"]), 12)
            self.assertEqual(row["实测截面积样本标准差"], "")
            self.assertFalse((stage / "入选按编号形状.csv").exists())
            self.assertEqual(json.loads((stage / "统计设置.json").read_text("utf8"))["trackSummaryVersion"],
                             track_summary.VERSION)

    def test_summary_acquisition_checks_use_only_recorded_values_in_one_channel(self):
        from guvstudio.reporting.track_summary import _acquisition

        frames = [{}, {"acquisition": {"1": {"gain": 0, "exposure_ms": 50}}},
                  {"acquisition": {"1": {"gain": 2, "exposure_ms": 50}, "2": {"gain": 7}}}]
        self.assertEqual(_acquisition({"frames": frames}, 1), dict(changes=["gain"], exposures=2))
        self.assertEqual(_acquisition({"frames": frames}, 2), dict(changes=[], exposures=0))

    def test_small_variance_does_not_collapse_and_zero_is_measured(self):
        from guvstudio.reporting.track_summary import Moments

        stats = Moments()
        for value in (None, "", float("nan"), float("inf"), 0, "0"):
            stats.add(value)
        self.assertEqual(stats.results(), [2, 0.0, 0.0])
        stats = Moments()
        for value in (10**10, 10**10 + 1, 10**10 + 2):
            stats.add(value)
        self.assertEqual(stats.results(), [3, 10**10 + 1, 1])

    def test_group_export_uses_valid_per_ball_denominators_and_paired_differences(self):
        a, b, c = [observed(i, d) for i, d in enumerate((10, 11, 12), 1)]
        field = field_of([observed(4, 10)], [a, b, c], [])
        field["regionFluorescence"] = region_signal.method((2, 3, 1))
        field["channels"].append(dict(id=2, name="Cy5"))
        a[13]["1"] = [0, 0, 100, -100, None, 0, 10, "实测"]
        b[13]["1"] = [200, 200, 100, 100, 1, 0, 1000, "实测"]
        c[13]["1"] = [500, 450, 100, 400, None, 1, 100, "达到编码上限"]
        missing = [None, None, 0, None, "有效像素不足"]
        a[25] = {"1": [500, 400, 100, 0, "实测", 300, 200, 900, 0, "实测", 330, 230, 950, 0, "实测"]}
        b[25] = {"1": [300, 200, 50, 0, "实测", *missing, 180, 80, 65, 0, "实测"]}
        c[25] = {"1": [*missing, 500, 400, 50, 0, "实测"]}
        with TemporaryDirectory() as directory:
            stage = self.export(directory, field, cohort=dict(mode="anchor", frames={"01_00": 2}))
            self.assertFalse((stage / events.FILE).exists())
            with (stage / "入选组逐帧汇总.csv").open(encoding="utf-8-sig", newline="") as stream:
                gfp, cy5, empty_gfp, empty_cy5 = csv.DictReader(stream)
        for channel in (gfp, cy5):
            self.assertEqual(
                (channel["原始帧"], channel["入选数"], channel["等效直径有效数"]), ("2", "3", "3")
            )
            self.assertAlmostEqual(float(channel["等效直径均值"]), 11)
            self.assertAlmostEqual(float(channel["等效直径样本标准差"]), 1)
        self.assertEqual(gfp["固定核心平均荧光（原始）有效数"], "2")
        self.assertAlmostEqual(float(gfp["固定核心平均荧光（原始）均值"]), 100)
        self.assertAlmostEqual(float(gfp["固定核心平均荧光（原始）样本标准差"]), 100 * 2**0.5)
        self.assertAlmostEqual(float(gfp["固定核心平均荧光（扣背景）均值"]), 0)
        self.assertAlmostEqual(float(gfp["膜区平均荧光（原始）均值"]), 400)
        self.assertAlmostEqual(float(gfp["内部平均荧光（原始）均值"]), 400)
        self.assertEqual(gfp["全轮廓内平均荧光（原始）有效数"], "2")
        self.assertAlmostEqual(float(gfp["全轮廓内平均荧光（原始）均值"]), 255)
        self.assertAlmostEqual(float(gfp["全轮廓内平均荧光（扣背景）均值"]), 155)
        self.assertEqual(gfp["膜区减内部平均荧光差（原始）有效数"], "1")
        self.assertAlmostEqual(float(gfp["膜区减内部平均荧光差（原始）均值"]), 200)
        self.assertEqual(gfp["膜区减内部平均荧光差（原始）样本标准差"], "")
        self.assertEqual([float(gfp[k]) for k in region_signal.WIDTH_HEADERS], [2, 3, 1])
        self.assertEqual((cy5["固定核心平均荧光（原始）有效数"], cy5["固定核心平均荧光（原始）均值"]), ("0", ""))
        for channel in (empty_gfp, empty_cy5):
            self.assertEqual((channel["原始帧"], channel["入选数"], channel["等效直径均值"]), ("3", "0", ""))


if __name__ == "__main__":
    unittest.main()
