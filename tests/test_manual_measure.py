"""Native-pixel checks for edited outlines and both raw CSV tables."""

import csv
import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio.measurement import manual_measure as mm
from guvstudio.measurement import region_signal
from guvstudio.measurement.size import final_size
from guvstudio.reporting.tables import CHANNEL_HEADERS, DETAIL_HEADERS

ID = "01_00_G01"
OTHER = "01_00_G02"


def disk(cx=50, r=12):
    t = np.arange(72) * np.pi / 36
    return np.column_stack((cx + r * np.cos(t), 42 + r * np.sin(t))).tolist()


class ManualMeasure(unittest.TestCase):
    def setUp(self):
        self.pixels = {}
        for t in range(3):
            self.pixels[t, 0] = np.full((92, 160), 10 * (t + 1), np.uint16)
            self.pixels[t, 2] = np.zeros((92, 160), np.uint16)
            y, x = np.ogrid[:92, :160]
            self.pixels[t, 2][(x - 50) ** 2 + (y - 42) ** 2 <= 12**2] = 60
        data = SimpleNamespace(plane=lambda scene, z, t, c: self.pixels[t, c])
        p = patch.object(mm.source_io, "source_data", return_value=data)
        p.start()
        self.addCleanup(p.stop)
        self.plan = dict(
            width=160,
            height=92,
            size=160,
            locator=2,
            channels=[0, 2],
            source=SimpleNamespace(z=0),
            scene=0,
            times=[0, 1, 2],
            availability=[{0: None, 2: None} for _ in range(3)],
        )
        anchor = [
            ID,
            50,
            42,
            2.5,
            12,
            10,
            8,
            1,
            "逐帧全场",
            "原图",
            None,
            100,
            0,
            {"0": [10, 10, 2, 8, 1, 0, 80, "实测"], "2": [60, 60, 4, 56, 1, 0, 80, "实测"]},
        ]
        self.field = dict(
            primary=0,
            native=160,
            width=160,
            height=92,
            pixelScale=0.5,
            relative=True,
            spatialUnit="µm",
            signalUnit="ADU",
            key="01_00",
            source="sample",
            label="S1",
            file="01",
            areaBoundaryLabel="外侧强度梯度",
            channels=[{"id": 0, "name": "G"}, {"id": 2, "name": "R"}],
            frames=[dict(sourceFrame=i + 1, minute=2 * i, objects=[], bg=2) for i in range(3)],
        )
        self.frames = self.field["frames"]
        self.frames[0]["objects"].append(anchor)
        self.frames[0]["objects"][0] = self.measure(0)
        self.frames[2]["objects"].append(self.measure(2))

    def measure(self, t, points=None, track=ID, **kwargs):
        return mm.remeasure(
            self.plan,
            self.field,
            t,
            track,
            disk() if points is None else points,
            core=0.53,
            widths=region_signal.DEFAULT,
            **kwargs,
        )

    def test_native_non_square_multichannel_measurements_and_missing_frame(self):
        original = deepcopy(self.field)
        row = self.measure(1, circle=True)
        self.assertEqual(original, self.field)
        json.dumps(row, allow_nan=False)
        self.assertEqual(row[:4], [ID, 50, 42, 2.5])
        self.assertEqual(len(row), 28)
        self.assertAlmostEqual(final_size(row)[0], 12, delta=0.015)
        self.assertAlmostEqual(final_size(row)[1], np.pi * 36, delta=0.2)
        self.assertEqual(final_size(row), final_size(row, True))
        self.assertEqual(row[5:8], [20, 18, 2])
        self.assertEqual(row[13]["0"], [20, 20, 2, 18, 2, 0, 81, "实测"])
        self.assertEqual(row[25]["0"][::5], [20, 20, 20])
        self.assertEqual(row[25]["2"][5], 60)
        self.assertLess(row[25]["2"][0], 60)
        self.assertGreater(row[25]["2"][0], 0)
        self.assertEqual(row[17]["method"], "稳健圆拟合")
        self.assertIn("人工补画", row[9])
        self.assertIn("人工修正", self.measure(0)[9])
        self.assertIsInstance(row[24]["keep"], bool)
        self.assertAlmostEqual(row[27][3], 1, places=4)

    def test_free_outline_recomputes_shape_and_fixed_core_cannot_shrink(self):
        points = [[30, 39], [70, 39], [70, 45], [30, 45], [30, 39]]
        row = self.measure(0, points)
        self.assertEqual(row[17]["method"], "轮廓面积质心")
        self.assertEqual(row[19], 60)
        self.assertAlmostEqual(row[27][3], 40 / 6, places=4)
        self.assertEqual(row[3], 2.5)
        self.assertIsNone(row[5])
        self.assertEqual(row[13]["0"][7], "固定 ROI 超出轮廓")
        self.assertEqual(row[25]["0"][10], 10)
        self.assertEqual(row[25]["0"][12], 41 * 7)

    def test_rebase_whole_track_and_block_clipped_or_missing_channel(self):
        self.pixels[0, 0].fill(5)
        self.frames[0]["objects"][0] = self.measure(0)
        mm.refresh_track(self.field, ID)
        self.assertEqual(self.frames[2]["objects"][0][7], 6)
        self.pixels[0, 0][42, 50] = 65535
        self.frames[0]["objects"][0] = self.measure(0)
        mm.refresh_track(self.field, ID)
        self.assertIsNone(self.frames[2]["objects"][0][7])
        self.assertEqual(self.frames[2]["objects"][0][13]["2"][4], 1)
        self.assertEqual(self.frames[0]["objects"][0][25]["0"][14], "达到编码上限")
        self.plan["availability"][1][0] = "通道缺测"
        row = self.measure(1)
        self.assertIsNone(row[5])
        self.assertEqual(row[25]["0"][14], "通道缺测")
        self.assertEqual(row[25]["2"][9], "实测")

    def test_other_masks_recomputed_on_insert_and_removal(self):
        other = self.measure(1, disk(71))
        other[0] = OTHER
        self.frames[1]["objects"].append(other)
        before = deepcopy(other[25])
        row = self.measure(1)
        self.frames[1]["objects"].append(row)
        changed = mm.refresh_neighbours(self.plan, self.field, 1, ID, widths=None)
        self.assertEqual(changed, {OTHER})
        self.assertLess(other[25]["2"][2], before["2"][2])
        self.assertEqual(other[25]["2"][10:], before["2"][10:])
        self.frames[1]["objects"].pop()
        mm.refresh_neighbours(self.plan, self.field, 1, ID, widths=None, previous=row)
        self.assertEqual(before, other[25])

    def test_invalid_geometry(self):
        for points in (
            [[0, 0], [0, 1], [1, 1]],
            [[0, 0], [60, 0], [0, 30], [35, 30]],
            disk(-1),
            [[10, 10], [11, 20], [21, float("inf")]],
            [[70, 20], [60, 20], [68, 20], [70, 60]],
        ):
            with self.assertRaises(ValueError):
                self.measure(0, points)

    def test_earlier_manual_anchor_and_non_relative_source(self):
        self.frames[0]["objects"].clear()
        self.frames[0]["objects"].append(self.measure(0))
        mm.refresh_track(self.field, ID)
        self.assertEqual(self.frames[2]["objects"][0][7], 3)
        self.field["relative"] = False
        self.frames[1]["objects"].append(self.measure(1))
        mm.refresh_track(self.field, ID)
        for frame in self.frames:
            self.assertIsNone(frame["objects"][0][7])
            self.assertIsNone(frame["objects"][0][13]["2"][4])

    def test_streamed_details_preserve_fields_and_frame_order(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "results"
            folder.mkdir()
            detail = folder / "逐帧GUV实测明细.csv"
            multi = folder / "多通道荧光实测.csv"
            for table, schema in ((detail, [*DETAIL_HEADERS, "检测径"]), (multi, CHANNEL_HEADERS)):
                with table.open("w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow([*schema, "附加列"])
                    for number in [1, 3]:
                        mm._write_frame(
                            writer,
                            self.field,
                            {ID},
                            number - 1,
                            [],
                            table == multi,
                            len(schema),
                            lambda: None,
                            extra=1,
                        )
                    writer.writerow(["02", "b.tif", "S1", 1, 1, 0, "02_00_G01", 1, "original"])
            self.frames[1]["objects"].append(self.measure(1))
            mm.rewrite_tables(root, self.field, {ID}, lambda: None)

            def read(path):
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    return list(csv.reader(stream))

            rows = read(detail)
            self.assertEqual([r[3] for r in rows[1:-1]], ["1", "2", "3"])
            self.assertTrue(all(len(r) == len(rows[0]) for r in rows[1:-1]))
            self.assertEqual(rows[-1][-1], "original")
            self.assertEqual(float(rows[2][19]), 2)
            self.assertIn("人工补画", rows[2][8])
            channels = read(multi)
            self.assertEqual([r[7] for r in channels[1:-1]], ["1", "3"] * 3)
            self.assertEqual(float(channels[4][23]), 60)
            self.assertTrue(all(len(r) == len(channels[0]) for r in channels[1:-1]))
            self.frames[1]["objects"].clear()
            mm.rewrite_tables(root, self.field, {ID}, lambda: None)
            self.assertEqual([r[3] for r in read(detail)[1:-1]], ["1", "3"])
            self.assertEqual(len(read(multi)), 6)


if __name__ == "__main__":
    unittest.main()
