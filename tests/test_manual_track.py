"""Hand-drawn identities must survive selection, measurement and independent undo."""

import csv
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cv2
import numpy as np

sys.path[:0] = [str(p) for p in Path(__file__).resolve().parents[:2]]
from verify_project import validate

from guvstudio.api import analyze, apply, load_project
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.project.manifest import read_manifest
from guvstudio.project.manual_transfer import transfer
from guvstudio.review import manual_track
from guvstudio.review.contour_preview import ContourPreview, find_row
from guvstudio.review.settings import validate_update


def circle(x, y, radius):
    a = np.arange(96) * np.pi / 48
    return np.column_stack((x + radius * np.cos(a), y + radius * np.sin(a))).tolist()


def draw(number, points, method="circle"):
    return dict(frame=number, method=method, points=points, circle=True)


def save(target, *edits):
    return dict(action="contour", contour=dict(target, edits=list(edits)))


class ManualTrack(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = patch.dict(os.environ, {"LOCALAPPDATA": directory.name})
        env.start()
        self.addCleanup(env.stop)
        self.preview = ContourPreview()

    def analyze(self, empty=False, cohort=None):
        paths = []
        for i in range(3):
            plane = np.full((160, 240), 100 + 100 * i, np.uint16)
            if not empty:
                for x, y, r in ((44, 40, 23), (70, 114, 26), (187, 57, 30)):
                    cv2.circle(plane, (x, y), r, 2000, 3)
            path = self.root / f"image-{i}.png"
            cv2.imencode(".png", cv2.GaussianBlur(plane, (5, 5), 1.0))[1].tofile(path)
            paths.append(path)
        info, errors = inspect_inputs(paths, series=True)
        self.assertFalse(errors)
        return analyze(
            [info[0].source],
            {"px": [0, 0]},
            self.root,
            workers=1,
            top_n=1,
            stability="cautious",
            cohort=cohort,
        )

    def new(self, parent, frame=2):
        key = load_project(parent).fields[0]["key"]
        request = dict(field=key, frame=frame, id="", create=True)
        opening = self.preview.read(parent, dict(request, action="open"))
        self.assertEqual(opening, dict(id=opening["id"], previous=None, current=None, edited=False))
        return dict(request, id=opening["id"])

    def test_add_extend_confirm_and_undo(self):
        original = self.analyze()
        source = original / "data/study.js"
        baseline = source.read_bytes()
        target = self.new(original)
        key, track = target["field"], target["id"]
        points = circle(135, 111, 13)
        automatic = load_project(original).fields[0]["frames"][1]["objects"][0]
        png = self.preview.read(original, dict(target, id="", action="image"))
        self.assertEqual((png["width"], png["height"]), (240, 160))
        existing = self.preview.read(original, dict(target, id=automatic[0], create=False, action="open"))[
            "current"
        ]
        with self.assertRaisesRegex(ValueError, "重合"):
            apply(original, save(target, draw(2, existing["points"])))
        for bad in (dict(target, id=automatic[0]), dict(target, create=False)):
            with self.assertRaises(ValueError):
                apply(original, save(bad, draw(2, points)))
        for bad in (dict(target, id=""), dict(target, create=1)):
            with self.assertRaises(ValueError):
                validate_update(save(bad, draw(2, points)))
        with self.assertRaises(ValueError):
            validate_update(save(target, dict(frame=2, method="restore")))

        edited = apply(original, save(target, draw(2, points)), contour_snapshot=self.preview.take(original))
        project = load_project(edited)
        field = project.fields[0]
        self.assertEqual(project.study["simpleAnalysis"]["includedIds"], {key: [track]})
        self.assertIn(track, field["manualTrackIds"])
        self.assertIn(track, field["cohort"])
        self.assertIn(track, read_manifest(edited)["cohorts"][0]["selected"])
        row = find_row(field["frames"][1], track)
        self.assertEqual(row[5], 200)
        self.assertAlmostEqual(row[20], 26, delta=0.04)
        self.assertTrue(row[3] > 0)
        self.assertNotIn(track, load_project(original).fields[0]["cohort"])
        self.assertEqual(validate(edited)["totals"]["manualEdits"], 1)

        # A reanalysis can assign this same ordinal to an unrelated detection.
        # It must never inherit the hand-drawn track's explicit inclusion.
        replacement = dict(
            key=key,
            frames=[dict(sourceFrame=2, objects=[row], candidateKeys=["automatic-candidate"])],
        )
        config = dict(stage="review", cohort={"mode": "all", "frames": {}})
        (self.root / "results").mkdir()
        transfer(project, [replacement], config, self.root, lambda: None)
        self.assertEqual(config["includedIds"], {})
        self.assertEqual(config["manualTransfer"]["unresolved"], 1)

        later = dict(field=key, id=track, frame=3)
        previous = self.preview.read(edited, dict(later, action="open"))["previous"]
        self.assertEqual(previous["frame"], 2)
        extended = apply(edited, save(later, draw(3, previous["points"], "previous")))
        confirmed = apply(extended, dict(action="confirm"))
        self.assertEqual(validate(confirmed)["totals"]["manualEdits"], 2)
        with (confirmed / "正式统计/入选逐球观测.csv").open(encoding="utf-8-sig", newline="") as handle:
            selected = [r["原始帧"] for r in csv.DictReader(handle) if r["GUV编号"] == track]
        self.assertEqual(selected, ["2", "3"])
        first_undo = apply(confirmed, save(later, dict(frame=3, method="restore")))
        self.assertEqual(validate(first_undo)["totals"]["manualEdits"], 1)
        restored = apply(first_undo, save(dict(later, frame=2), dict(frame=2, method="restore")))
        after = load_project(restored)
        self.assertEqual(after.study["simpleAnalysis"]["includedIds"], {})
        self.assertNotIn(track, after.fields[0]["manualTrackIds"])
        self.assertNotIn(track, after.fields[0]["cohort"])
        self.assertNotEqual(track, self.new(restored)["id"])
        self.assertEqual(validate(restored)["totals"].get("manualEdits", 0), 0)
        self.assertEqual(
            after.fields[0]["openFrameCounts"], load_project(original).fields[0]["openFrameCounts"]
        )
        self.assertEqual(source.read_bytes(), baseline)

    def test_new_track_requires_a_saved_observation_inside_the_time_window(self):
        field = dict(key="01_00", cohort=[], frames=[])
        target = manual_track.next_id(field)
        cohort = dict(mode="since", frames={"01_00": 4})
        with self.assertRaisesRegex(ValueError, "第 4 帧"):
            manual_track.register(field, target, cohort, [{"frame": 1}, {"frame": 3}])
        self.assertNotIn("manualTrackIds", field)
        manual_track.register(field, target, cohort, [{"frame": 1}, {"frame": 4}])
        self.assertEqual(field["manualTrackIds"], [target])

    def test_empty_field_and_reference_membership(self):
        original = self.analyze(empty=True, cohort={"mode": "anchor"})
        self.assertFalse(load_project(original).fields[0]["cohort"])
        target = self.new(original)
        points = circle(123, 78, 17)
        with self.assertRaisesRegex(ValueError, "入组帧"):
            apply(original, save(target, draw(2, points)))
        edited = apply(original, save(target, draw(2, points), draw(1, points, "propagate")))
        self.assertEqual(validate(edited)["totals"]["manualEdits"], 2)
        confirmed = apply(edited, dict(action="confirm"))
        self.assertEqual(validate(confirmed)["totals"]["selected"], 2)
        row = find_row(load_project(confirmed).fields[0]["frames"][1], target["id"])
        self.assertEqual(row[7], 2)
        restored = apply(
            confirmed, save(dict(target, frame=1, create=False), dict(frame=1, method="restore"))
        )
        self.assertEqual(load_project(restored).study["simpleAnalysis"]["includedIds"], {})
        restored = apply(restored, save(dict(target, create=False), dict(frame=2, method="restore")))
        self.assertEqual(validate(restored)["totals"]["observations"], 0)
