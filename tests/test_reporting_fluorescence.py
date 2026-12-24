"""CSV and HTML exports with synthetic saved observations and old two-region sheets."""

import csv
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.agent.results import _record as agent_record
from guvstudio.agent.results import _signal as agent_signal
from guvstudio.measurement import region_signal
from guvstudio.measurement.quantification import read_intensity
from guvstudio.reporting import confirmed_stats, selected_group, smart_report, statistics, tables
from guvstudio.selection.postselection import Project, SelectionSpec, export_selection


def sample():
    row = [None] * 26
    row[0], row[3], row[23] = "G01", 3, 10
    row[13] = {"0": [200, 210, 100, 100, 1, 0, 40, "实测"]}
    row[25] = {"0": [600, 500, 12, 0, "实测", 500, 400, 80, 0, "实测", 480, 380, 100, 0, "实测"]}
    return dict(
        key="01",
        label="A",
        spatialUnit="px",
        signalUnit="ADU",
        primary=0,
        channels=[dict(id=0, name="GFP")],
        regionFluorescence=region_signal.method(),
        frames=[dict(sourceFrame=1, objects=[row]), dict(sourceFrame=2, objects=[])],
    )


class FluorescenceExports(unittest.TestCase):
    def read(self, folder, file):
        with (folder / file).open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(len(reader.fieldnames), len(set(reader.fieldnames)))
            rows = list(reader)
        for row in rows:
            self.assertNotIn(None, row)
            self.assertNotIn(None, row.values())
        return rows

    def test_initial_channel_summary_uses_correct_offsets_and_keeps_zero(self):
        obj = sample()["frames"][0]["objects"][0]
        obj[17] = {"x": 30}
        obj[25]["0"][10:12] = [0, -100]
        source = SimpleNamespace(path=Path("sample.tif"), egfp=0, pixel_um=None)
        data = SimpleNamespace(path=source.path, channel_names=["GFP"])
        plan = dict(file="01", source=source, label="A", times=[0], minutes=[0], channels=[0])
        multi = [[None] * 7 + [1, "GFP", *obj[13]["0"], "ADU", *obj[25]["0"]]]
        with patch.object(tables.source_io, "source_data", return_value=data):
            primary = tables.count_row(plan, 0, [obj], None, 1)
            (channel,) = tables.channel_count_rows(plan, 0, multi, 1)
        for headers, row, prefix in [
            (tables.SUMMARY_HEADERS, primary, "主通道"),
            (tables.CHANNEL_SUMMARY_HEADERS, channel, ""),
        ]:
            values = dict(zip(headers, row, strict=True))
            self.assertEqual(values[prefix + "全轮廓内平均荧光（原始）有效数"], 1)
            self.assertEqual(values[prefix + "全轮廓内平均荧光（原始）的中位数"], 0)
            self.assertEqual(values[prefix + "全轮廓内平均荧光（扣背景）的中位数"], -100)

    def test_saturated_core_is_auditable_but_not_in_medians_or_valid_counts(self):
        field = sample()
        field["egfpLabel"] = "GFP"
        good = field["frames"][0]["objects"][0]
        clipped = sample()["frames"][0]["objects"][0]
        clipped[0] = "G02"
        field["frames"][0]["objects"].append(clipped)
        raw = np.full((10, 10), 100, np.uint16)
        aperture = (np.s_[:, :], np.ones_like(raw, bool), "实测")
        for obj in (good, clipped):
            if obj is clipped:
                raw[0, 0] = 65535
            signal = read_intensity(raw, aperture, 110, 100, None)
            obj[13]["0"] = signal
            obj[5:8] = [signal[0], signal[3], signal[4]]
            obj[17] = {"x": 30}
        source = SimpleNamespace(path=Path("sample.tif"), egfp=0, pixel_um=None)
        data = SimpleNamespace(path=source.path, channel_names=["GFP"])
        plan = dict(file="01", source=source, label="A", times=[0], minutes=[0], channels=[0])
        objects = [good, clipped]
        multi = [[None] * 7 + [1, "GFP", *o[13]["0"], "ADU", *o[25]["0"]] for o in objects]
        with patch.object(tables.source_io, "source_data", return_value=data):
            primary = tables.count_row(plan, 0, objects, 2, 2)
            (channel,) = tables.channel_count_rows(plan, 0, multi, 2)
        self.assertEqual((primary[7], primary[11], primary[12], primary[16]), (2, 100, 100, 1))
        self.assertEqual(channel[9:14], [1, 1, 100, -10, 1])
        fixed = confirmed_stats._signal(SimpleNamespace(signals=clipped[13], roi_radius=3), 0)
        self.assertEqual(fixed, [None, None, 110, None, 1, 100, "达到编码上限"])
        agent = agent_signal(clipped, {"id": 1, "name": "GFP"})
        self.assertEqual(agent["raw"], 754.35)
        self.assertFalse(agent["quantitative_valid"])
        self.assertTrue(agent["interior"]["quantitative_valid"])
        self.assertEqual(agent["membrane"]["saturation_percent"], 0)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = export_selection(
                Project(root / "src", {}, [field], (), {}), SelectionSpec(), root / "out"
            )
            first, _ = self.read(output, "重筛逐帧通道汇总.csv")
            self.assertEqual(first["固定核心有效数"], "1")
            self.assertEqual(first["固定核心达到编码上限数"], "1")
            self.assertEqual(float(first["固定核心平均荧光（原始）的中位数"]), 100)
            details = self.read(output, "重筛多通道荧光.csv")
            self.assertEqual(details[1]["固定核心平均荧光（原始）"], "754.35")
            (root / "results").mkdir()
            study = {"fields": [field], "smartAnalysis": {}}
            smart_report.write_track_summary(root, study, lambda: None)
            (_, second) = self.read(root, "results/逐球初步统计.csv")
            self.assertEqual(second["主通道固定核心平均荧光（原始）的中位数"], "")
        self.assertEqual(clipped[13]["0"][0], 754.35)

    def test_inconsistent_old_region_flags_do_not_enter_quantitative_exports(self):
        obj = sample()["frames"][0]["objects"][0]
        obj[25]["0"][3] = 2
        obj[25]["0"][7] = 0
        agent = agent_signal(obj, {"id": 1, "name": "GFP"})
        self.assertFalse(agent["membrane"]["quantitative_valid"])
        self.assertFalse(agent["interior"]["quantitative_valid"])
        self.assertTrue(agent["whole"]["quantitative_valid"])
        self.assertIsNone(region_signal.paired_difference(obj[25]["0"]))
        filtered = region_signal.from_observation(obj, 0)
        self.assertEqual(filtered[:2] + filtered[5:7], [None] * 4)
        self.assertEqual(filtered[10:12], [480, 380])
        self.assertEqual(obj[25]["0"][0], 600)

    def test_agent_reports_shape_from_measured_outline_only_and_keeps_zero_raw_valid(self):
        obj = sample()["frames"][0]["objects"][0]
        obj[13]["0"] = [0, 0, 100, -100, None, 0, 40, "实测"]
        info = dict(size_range=[0, 0], channels=[dict(id=1, name="GFP")])
        self.assertIsNone(agent_record(obj, info, "standard", None)["morphology"])
        obj[10], obj[19], obj[22] = [0, 0, 12, 0, 12, 4, 0, 4], 12, "原图闭合轮廓"
        record = agent_record(obj, info, "standard", None)
        shape = record["morphology"]
        self.assertEqual((shape["perimeter"], shape["box_long"], shape["box_short"]), (16, 6, 2))
        self.assertEqual((shape["aspect_ratio"], shape["solidity"]), (3, 1))
        self.assertAlmostEqual(shape["circularity"], 4 * np.pi * 12 / 16**2, places=6)
        self.assertTrue(record["signals"][0]["quantitative_valid"])
        self.assertEqual(record["signals"][0]["net"], -100)

    def test_rescreen_keeps_all_four_values_and_missing_frame(self):
        field = sample()
        spec = SelectionSpec(mode="reference", reference_frame=1)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = export_selection(Project(root / "src", {}, [field], (), {}), spec, root / "out")
            for file in ["重筛多通道荧光.csv", "重筛逐球明细.csv"]:
                valid, missing = self.read(output, file)
                for zone, value in [("固定核心", 200), ("膜区", 600), ("内部", 500), ("全轮廓内", 480)]:
                    for kind, intensity in [("原始", value), ("扣背景", value - 100)]:
                        label = zone + "平均荧光（" + kind + "）"
                        self.assertIn(label, tables.CHANNEL_HEADERS)
                        self.assertEqual(valid[label], str(intensity))
                        self.assertEqual(missing[label], "")
                    self.assertEqual(missing[zone + "定量状态"], "当帧未检出")
                self.assertEqual(valid["全轮廓内像素数"], "100")
            for file, prefix in [("重筛逐帧汇总.csv", "主通道"), ("重筛逐帧通道汇总.csv", "")]:
                valid, missing = self.read(output, file)
                self.assertEqual(valid[prefix + "全轮廓内平均荧光（原始）的中位数"], "480")
                self.assertEqual(missing[prefix + "全轮廓内平均荧光（原始）有效数"], "0")

    def test_old_group_csv_does_not_invent_whole_mean(self):
        field = sample()
        field["regionFluorescence"]["version"] = 2
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, headers, values in [
                ("observations", ["实测等效直径", "实测截面积"], [10, 78]),
                (
                    "signals",
                    [
                        "通道编号",
                        "原始均值",
                        "扣背景均值",
                        "膜区原始均值",
                        "膜区扣背景均值",
                        "内部原始均值",
                        "内部扣背景均值",
                        "膜区减内部",
                    ],
                    [1, 200, 100, 600, 500, 500, 400, 100],
                ),
            ]:
                with (root / statistics.FILES[key]).open("w", encoding="utf-8-sig", newline="") as handle:
                    csv.writer(handle).writerows([["视野编号", "原始帧", *headers], ["01", 1, *values]])
            selected_group.write_group(root, lambda: None, [field])
            first, _ = self.read(root, "入选组逐帧汇总.csv")
            self.assertEqual(first["固定核心平均荧光（原始）均值"], "200.0")
            self.assertEqual(first["全轮廓内平均荧光（原始）有效数"], "0")
            self.assertEqual(first["全轮廓内平均荧光（原始）均值"], "")
            self.assertEqual(first["膜区减内部平均荧光差（原始）均值"], "100.0")
            self.assertIn('"whole":false', (root / "入选组趋势.html").read_text("utf8"))


if __name__ == "__main__":
    unittest.main()
