import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

from guvstudio.reporting.shape_analysis import FILES, NAMES, analyze


def outline(i):
    o = [None] * 28
    o[0] = f"01_00_G{i:02}"
    o[8] = "身份待定" if i == 7 else "明确"
    if i:
        o[10] = [1, 1, 13, 1, 13, 5, 1, 5]
        o[19] = 48.0
        o[22] = "原图闭合轮廓"
    return o


class TestOptionalAnalysis(unittest.TestCase):
    def test_all_shapes_fit_once_and_anchored_images_keep_acquisition_index(self):
        fr = dict(sourceFrame=77, minute=0, images=[2], objects=list(map(outline, range(8))))
        field = dict(key="01_00", label="</script><injected>", spatialUnit="px", frames=[fr], locator=2)
        original = dict(field, frames=[dict(sourceFrame=70), fr])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            analyze(
                out,
                [field],
                {"01_00": {77: {0, 3, 7}}},
                lambda: None,
                lambda *a: None,
                acquisition=[original],
            )
            self.assertEqual({p.name for p in out.iterdir()}, set(FILES))
            html = (out / FILES[0]).read_text("utf8")
            self.assertNotIn("<injected>", html)
            data = json.loads(html.split('id="morph-data">')[1].split("</script>")[0])
            frame = data["fields"][0]["frames"][0]
            self.assertEqual(frame["pic"], "../frames/01_00/02_c2.webp")
            self.assertEqual(data["model"]["valid_count"], 7)
            self.assertEqual(frame["rows"][0][3], "未分类")
            self.assertIsNone(frame["rows"][0][-1])
            self.assertEqual(frame["classification"][0], [None, "missing"])
            self.assertEqual(len(frame["rows"]), len(frame["classification"]))
            self.assertEqual(len(NAMES), 20)
            self.assertEqual(len(frame["rows"][3][-1]), 3)
            self.assertAlmostEqual(frame["rows"][3][12], math.hypot(12, 4), places=5)
            self.assertEqual(frame["rows"][3][13], 4)
            with (out / FILES[2]).open(encoding="utf-8-sig") as file:
                selected = next(
                    r for r in csv.DictReader(file) if r["名单"] == "入选" and r["形态类型"] == "整体"
                )
                self.assertEqual((selected["观测数"], selected["形状有效数"]), ("3", "2"))
            with (out / FILES[3]).open(encoding="utf-8-sig") as file:
                self.assertNotIn("01_00_G07", file.read())
