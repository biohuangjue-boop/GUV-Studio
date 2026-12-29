"""Small round-trip checks for the standalone source tool."""

import contextlib
import csv
import io
import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np
import tifffile

from guvstudio.tracking.motion_review import observations
from tools.motion_preview import CANDIDATES, PAGE, TRACKS, main, membrane_reader


def item(number, x, diameter):
    row = [f"01_00_G{number:02d}", x, 64] + [None] * 21
    row[19:21] = [math.pi * (diameter / 2) ** 2, diameter]
    return row


class MotionPreviewTool(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "GUV"
        (self.project / "data").mkdir(parents=True)
        self.path = self.project / "data" / "study.js"
        self.frames = []
        self.stack = np.zeros((10, 2, 128, 164), np.uint16)
        y, x = np.indices(self.stack.shape[-2:])
        for t in range(1, 11):
            objects = [item(1, 82, 48)] if t < 6 else [item(1, 61, 34), item(2, 103, 34)]
            for obj in objects:
                self.stack[t - 1, 1] += np.uint16(
                    4700 * np.exp(-0.5 * ((np.hypot(x - obj[1], y - 64) - obj[20] / 2) / 1.2) ** 2)
                )
            self.frames.append(dict(sourceFrame=t, objects=objects, images=[]))
        self.field = dict(
            key="01_00",
            label="demo",
            frames=self.frames,
            cohortMode="all_frames",
            native=164,
            width=164,
            height=128,
            hasMembrane=True,
            membraneChannel=1,
            pixelScale=1,
            spatialUnit="px",
            channels=[dict(id=1, name="mem")],
        )
        self.original = (
            "window.GUV_STUDY=" + json.dumps(dict(fields=[self.field], preview=328, fullProject=True)) + ";"
        )
        self.path.write_text(self.original, encoding="utf-8")
        self.source = self.root / "source.ome.tif"
        tifffile.imwrite(self.source, self.stack, metadata={"axes": "TCYX"}, photometric="minisblack")

    def run_tool(self, out, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            main([str(self.project), "--output", str(out), *args])

    def read_csv(self, out, filename):
        with (out / filename).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def payload(self, out):
        text = (out / PAGE).read_text(encoding="utf8")
        data = text.split('id="payload" type="application/json">')[1].split("</script>")[0]
        return json.loads(data)["cases"][0]

    def test_measured_pair_and_known_sustained_signal(self):
        report = self.root / "report"
        self.run_tool(
            report, "--field", "01_00", "--membrane-tiff", str(self.source), "--channel", "2", "--all-tracks"
        )
        (event,) = self.read_csv(report, CANDIDATES)
        self.assertEqual(event["首次双轮廓帧"], "6")
        self.assertEqual(event["首次持续双峰帧"], "6")
        self.assertEqual(event["证据"], "可见双峰间隔")
        self.assertGreater(float(event["峰间距_px"]), 7)
        self.assertEqual(len(self.read_csv(report, TRACKS)), 15)
        data = self.payload(report)
        self.assertEqual(len(data["paths"]), 2)
        self.assertIsNone(data["um"])
        self.assertEqual(data["frames"]["1"]["src"], None)
        self.assertEqual(self.path.read_text("utf8"), self.original)
        with self.assertRaises(SystemExit):
            self.run_tool(report)

    def test_geometry_alone_has_no_inferred_image_evidence(self):
        out = self.root / "geometry"
        self.run_tool(out)
        (event,) = self.read_csv(out, CANDIDATES)
        self.assertEqual(event["首次持续双峰帧"], "")
        self.assertEqual(event["证据"], "仅几何候选")
        self.assertFalse(self.payload(out)["paths"])
        self.assertFalse(self.payload(out)["events"][0]["profiles"])

    def test_bad_registration_or_missing_selection_never_writes_into_a_study(self):
        for ix, args in enumerate(
            [
                ["--field", "02_00"],
                ["--channel", "1"],
                ["--membrane-tiff", str(self.source), "--channel", "1"],
                ["--membrane-tiff", str(self.source), "--channel", "3"],
            ]
        ):
            with self.assertRaises(SystemExit):
                self.run_tool(self.root / str(ix), *args)
            self.assertFalse((self.root / str(ix)).exists())
        with self.assertRaises(SystemExit):
            self.run_tool(self.project / "inside")
        with self.assertRaises(ValueError), membrane_reader(self.source, {**self.field, "width": 102}, 2):
            pass
        self.assertEqual(list(self.project.iterdir()), [self.path.parent])

    def test_time_and_channel_axes_and_fitted_position(self):
        for axes, arr, ch in (("CTYX", self.stack.swapaxes(0, 1), 2), ("TYX", self.stack[:, 1], 1)):
            with self.subTest(axes=axes):
                path = self.root / f"{axes}.ome.tif"
                tifffile.imwrite(path, arr, metadata={"axes": axes}, photometric="minisblack")
                with membrane_reader(path, self.field, ch) as read:
                    for t in (1, 6, 10):
                        np.testing.assert_equal(read(t), self.stack[t - 1, 1])
        first = self.frames[0]["objects"][0]
        first[4], first[11], first[14], first[18] = 48, math.pi * 24**2, "原图拟合", [81, 60, 24]
        self.field["circleSize"] = True
        self.assertEqual(observations(self.field)[1][0].xy, (81, 60))
        first[14] = "原图人工自由轮廓"
        self.assertEqual(observations(self.field)[1][0].xy, (82, 64))

    def test_empty_result_still_has_tables_and_accessible_tracks(self):
        for f in self.frames:
            f["objects"] = [item(1, 70 + f["sourceFrame"], 42)]
        self.path.write_text(
            "window.GUV_STUDY=" + json.dumps(dict(fields=[self.field], preview=328)), encoding="utf-8"
        )
        out = self.root / "no-events"
        self.run_tool(out, "--all-tracks")
        self.assertFalse(self.read_csv(out, CANDIDATES))
        self.assertEqual(len(self.read_csv(out, TRACKS)), 10)
        self.assertEqual(len(self.payload(out)["paths"]), 1)

    def test_keep_valid_geometry_separate_from_an_uncertain_project_id(self):
        self.frames[6]["objects"][1][8] = "身份待定"
        self.path.write_text(
            "window.GUV_STUDY=" + json.dumps(dict(fields=[self.field], preview=328)), encoding="utf-8"
        )
        out = self.root / "ambiguous"
        self.run_tool(out, "--membrane-tiff", str(self.source), "--channel", "2", "--all-tracks")
        (row,) = self.read_csv(out, CANDIDATES)
        self.assertEqual(row["证据"], "可见双峰间隔")
        self.assertEqual(row["原编号待核对"], "1")
        (sample,) = [
            item
            for item in self.read_csv(out, TRACKS)
            if item["来源帧"] == "7" and item["项目编号"].endswith("G02")
        ]
        self.assertEqual(sample["原编号待定"], "1")
        self.assertEqual(sample["编号明确片段起点帧"], "")
        self.assertTrue(sample["几何连续段起点帧"])

    def test_no_track_continuity_claim_for_missing_frames(self):
        for n, frame in enumerate(self.frames, 1):
            frame["objects"] = [] if n in (5, 6) else [item(1, 60 + n, 38)]
        self.path.write_text(
            "window.GUV_STUDY=" + json.dumps(dict(fields=[self.field], preview=328)), encoding="utf-8"
        )
        out = self.root / "drop"
        self.run_tool(out, "--all-tracks")
        rows = self.read_csv(out, TRACKS)
        self.assertEqual(len(rows), 8)
        self.assertEqual({r["临时轨迹"] for r in rows}, {"1"})
        self.assertEqual([r["编号明确片段起点帧"] for r in rows], ["1"] * 4 + ["7"] * 4)
        self.assertEqual(rows[4]["上次实测帧"], "4")
