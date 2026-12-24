import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

from guvstudio.measurement.morphology import attach, measure, values
from guvstudio.reporting.longitudinal import write_changes
from guvstudio.reporting.shape_report import write_shapes


def obj(key, raw, status="实测"):
    o = [None] * 26
    o[0], o[3], o[8] = key, 1.5, "明确"
    o[10] = [0, 0, 8, 0, 8, 4, 0, 4]
    o[13] = {"0": [raw, raw, 10, raw - 10, None, 0, 9, status]}
    o[19], o[20], o[22] = 8, math.sqrt(32 / math.pi), "原图闭合轮廓"
    o[25] = {}
    attach(o)
    return o


class ShapeTests(unittest.TestCase):
    def test_scale_invariance_and_degenerate(self):
        o = obj("A", 100)
        self.assertEqual(values(o)[:4], [12.0, 4.0, 2.0, 2.0])
        self.assertAlmostEqual(values(o)[4], 4 * math.pi * 8 / 144, places=6)
        self.assertEqual(values(o)[5], 1)
        self.assertEqual(measure(o[10], 32)[:4], [24.0, 8.0, 4.0, 2.0])
        self.assertIsNone(measure([0, 0, 0, 1, 0, 2], 4))
        self.assertIsNone(measure(None, 3))
        o[10] = None
        self.assertIsNone(values(o[:26]))
        o[21] = [0, 0, 8, 0, 8, 4, 0, 4]
        self.assertEqual(values(o[:26]), o[27])

    def test_formal_tables_lock_baseline_and_do_not_impute_missing(self):
        a, b = obj("A", 110), obj("B", 130)
        c = obj("A", 210)
        d = obj("A", 300, "达到编码上限")
        old = obj("B", 99)
        old[8] = "身份待定"
        frames = [
            dict(sourceFrame=t, objects=rows, acquisition={"0": {"exposure_ms": exp}})
            for t, exp, rows in [(5, 100, [a, b]), (6, 200, [c]), (7, 200, [d, old])]
        ]
        f = dict(
            key="F",
            label="demo",
            channels=[dict(id=0, name="GFP")],
            frames=frames,
            pixelUm=0.5,
            spatialUnit="µm",
            signalUnit="au",
        )
        audit = {
            "locked": {"F": {"A", "B"}},
            "selected": {"F": {5: {0}, 6: {0}, 7: {0}}},
            "reasons": {"F": {5: ["入选", "连续性"], 6: ["入选"], 7: ["入选", "身份待定"]}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            write_shapes(p, [f], lambda: None, audit["selected"])
            write_changes(p, [f], audit, {"frames": {"F": 5}}, lambda: None, {})

            def rows(name):
                with (p / (name + ".csv")).open(encoding="utf-8-sig") as file:
                    return list(csv.DictReader(file))

            self.assertEqual(len(rows("入选逐球形状")), 3)
            self.assertEqual(rows("入选按编号形状")[0]["长宽比均值"], "2.0")
            r = rows("编号留存")
            self.assertEqual(r[1]["本帧未见数"], "1")
            self.assertEqual(r[2]["身份待定数"], "1")
            self.assertEqual(r[2]["同号可见率"], "0.5")
            self.assertEqual(r[0]["基准合格锁定数"], "2")
            self.assertEqual(r[0]["本帧入选数"], "1")
            paired = rows("同号荧光配对")
            self.assertEqual(paired[2]["固定核心扣背景平均荧光·本帧/基准"], "2.0")
            self.assertEqual(paired[3]["固定核心扣背景平均荧光·本帧/基准"], "")
            self.assertEqual(paired[2]["与基准相比变化的已知条件"], "曝光")
            page = (p / "形状与变化.html").read_text(encoding="utf8")
            data = json.loads(page.split('id="shape-data">', 1)[1].split("</script>", 1)[0])
            self.assertEqual(data[0]["locked"], ["A", "B"])
            self.assertEqual(data[0]["frames"][0]["rows"][0][9], 2)
            self.assertIsNone(data[0]["frames"][2]["rows"][0][12])
