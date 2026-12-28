"""End-to-end contour edit and restoration on an isolated synthetic image sequence."""

import csv
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.api import analyze, apply, load_project
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.review.contour_preview import ContourPreview, find_row
from guvstudio.review.settings import validate_update


class ContourReview(unittest.TestCase):
    def test_batch_limits(self):
        request = dict(field="01_00", frame=4, id="01_00_G01")
        restore = dict(frame=4, method="restore")
        for invalid in (
            [],
            [restore, restore],
            [dict(restore, frame=5)],
            [dict(restore, method="bad")],
            [dict(restore, method="propagate")],
            [dict(restore, method="free", points=[], circle=False)],
        ):
            with self.assertRaises(ValueError):
                validate_update(dict(action="contour", contour=dict(request, edits=invalid)))

    def test_saved_edit_and_confirmed_revert(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"LOCALAPPDATA": temp}):
            root = Path(temp)
            paths = []
            for t in range(4):
                plane = np.full((240, 320), 200 + t * 100, np.uint16)
                for x, y, r in ((60, 60, 24), (110, 110, 26), (208, 80, 32), (220, 175, 40)):
                    cv2.circle(plane, (x + t, y), r, 2000, 3)
                path = root / f"frame{t}.png"
                cv2.imencode(".png", cv2.GaussianBlur(plane, (5, 5), 1.0))[1].tofile(path)
                paths.append(path)
            info, errors = inspect_inputs(paths, series=True)
            self.assertFalse(errors)
            original = analyze(
                [info[0].source], {"px": [0, 0]}, root, workers=1, clear_only=False, stability="off"
            )
            source = original / "data/study.js"
            baseline = source.read_bytes()
            field = load_project(original).fields[0]
            row = min(field["frames"][1]["objects"], key=lambda r: abs(r[1] - 61) + abs(r[2] - 60))
            track = row[0]
            req = dict(field=field["key"], id=track, frame=2)
            cache = ContourPreview()
            initial = cache.read(original, dict(req, action="open"))
            self.assertTrue(initial["previous"])
            png = cache.read(original, dict(req, action="image"))
            self.assertEqual((png["width"], png["height"]), (320, 240))
            self.assertTrue(png["image"].startswith("data:image/png"))
            angle = np.arange(96) * np.pi / 48
            points = np.column_stack((61 + 22 * np.cos(angle), 60 + 22 * np.sin(angle))).tolist()
            snap = cache.read(original, dict(req, action="snap", points=points, circle=True))
            self.assertEqual(snap["frames"][0]["frame"], 2)
            request = dict(
                action="contour",
                contour=dict(req, edits=[dict(points=points, circle=True, method="circle", frame=2)]),
            )
            cached = cache.take(original)
            self.assertIsNone(cache.take(original))
            edited = apply(original, request, contour_snapshot=cached)
            self.assertEqual(source.read_bytes(), baseline)
            self.assertFalse((edited / "正式统计").exists())
            current = load_project(edited).fields[0]
            self.assertEqual(find_row(current["frames"][0], track), find_row(field["frames"][0], track))
            self.assertAlmostEqual(find_row(current["frames"][1], track)[20], 44, delta=0.03)
            self.assertTrue((edited / "results/人工轮廓修正记录.csv").is_file())
            confirmed = apply(edited, dict(action="confirm", eventDetection={"change": 20, "gap": 1}))

            def selected(folder):
                with (folder / "正式统计/入选逐球观测.csv").open(encoding="utf-8-sig", newline="") as handle:
                    return next(
                        r for r in csv.DictReader(handle) if r["原始帧"] == "2" and r["GUV编号"] == track
                    )

            self.assertEqual(selected(confirmed)["轮廓来源"], "手动画圆")
            restored = apply(
                confirmed, dict(action="contour", contour=dict(req, edits=[dict(frame=2, method="restore")]))
            )
            again = load_project(restored)
            after = find_row(again.fields[0]["frames"][1], track)
            self.assertEqual(row[10], after[10])
            self.assertEqual(row[13], after[13])
            self.assertEqual(row[25], after[25])
            self.assertEqual(selected(confirmed)["轮廓来源"], "手动画圆")
            self.assertAlmostEqual(float(selected(restored)["实测等效直径"]), row[20])
            self.assertEqual(again.study["simpleAnalysis"]["stage"], "confirmed")
            self.assertTrue(again.study["confirmedRoster"])
            self.assertEqual(again.study["simpleAnalysis"]["eventDetection"]["change"], 20)
            self.assertEqual(source.read_bytes(), baseline)


if __name__ == "__main__":
    unittest.main()
