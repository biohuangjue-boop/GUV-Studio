"""Synthetic registration planes for non-destructive track-end diagnostics."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.tracking.tail_audit import diagnose

N = 122
Y, X = np.indices((N, N))
TARGET = "synthetic_G27"


def scene(count=6, visible=(), controls=3, shifts=None, center=(51.31, 54.19), radius=8.35):
    """The image has a padded bottom margin. Coordinates below are in registration pixels."""
    item = dict(key="synthetic", size=244, width=244, height=200, cohort_numbers=[27, 4, 9, 6, 52, 58])
    detected = []
    frames = [dict(sourceFrame=41 + t) for t in range(count)]
    tracks = [{} for _ in range(controls + 1)]
    landmarks = [(16, 15), (90, 14), (19, 81)][:controls]
    for t in range(count):
        image = np.full((N, N), 11.0)
        dx, dy = shifts[t] if shifts else (0, 0)
        for i, (cx, cy) in enumerate([center, *landmarks]):
            x, y = cx + dx, cy + dy
            r = radius if not i else 5
            if i or t < 2:
                tracks[i][t] = dict(
                    x=(x + 0.5) * SIDE / N - 0.5, y=(y + 0.5) * SIDE / N - 0.5, r=r * SIDE / N
                )
            if i or t < 2 or t in visible:
                amplitude = 90 if t >= 2 else 180
                image += amplitude * np.exp(-((np.hypot(X - x, Y - y) - r) ** 2) / 1.4)
        image[100:] = 0
        detected.append(dict(reg=image.clip(0, 255).astype("uint8")))
    return item, detected, tracks, frames


def results(data):
    return diagnose(*data, cancel=lambda: None)["tracks"]


class TailAuditTests(unittest.TestCase):
    def test_fading_rim_after_drift_is_visible_without_creating_measurements(self):
        # The translation after frame 42 is greater than the local search window.
        shifts = [(0, 0), (6, -1), (16, 2), (18, 2), (19, 2), (19, 3)]
        data = scene(visible=(2, 3), shifts=shifts)
        prior = deepcopy(data)
        rows = results(data)
        self.assertEqual(list(rows), [TARGET])
        row = rows[TARGET]
        self.assertEqual((row["status"], row["last"], row["similar"]), ("visible", 42, 2))
        self.assertIn(row["frame"], (43, 44))
        self.assertEqual(row["checked"], [43, 44, 45, 46])
        for i in (0, 2, 3):
            self.assertEqual(data[i], prior[i])
        for obs, old in zip(data[1], prior[1], strict=True):
            np.testing.assert_array_equal(obs["reg"], old["reg"])

    def test_new_number_is_a_candidate_only(self):
        data = scene(visible=range(2, 6))
        tracks = data[2]
        tracks.append({t: tracks[0][1].copy() for t in range(2, 6)})
        prior = deepcopy(tracks)
        row = results(data)[TARGET]
        self.assertEqual((row["status"], row["candidateId"], row["frame"]), ("other_id", "synthetic_G52", 43))
        self.assertEqual(tracks, prior)

    def test_competing_or_preexisting_neighbor_does_not_suggest_a_new_number(self):
        for preexisting in (True, False):
            with self.subTest(preexisting=preexisting):
                data = scene(visible=range(2, 6))
                tracks = data[2]
                p = tracks[0][1]
                tracks.append({t: p.copy() for t in range(2, 6)})
                if preexisting:
                    tracks[-1][1] = dict(p, x=p["x"] + p["r"] * 2.5)
                else:
                    tracks.append({t: dict(p, x=p["x"] + p["r"] * 1.5) for t in range(2, 6)})
                row = results(data)[TARGET]
                self.assertEqual(row["status"], "crowded")
                self.assertNotIn("candidateId", row)

    def test_successive_candidate_numbers_at_one_location_are_ambiguous(self):
        data = scene(visible=range(2, 6))
        tracks = data[2]
        for start in (2, 4):
            tracks.append({t: tracks[0][1].copy() for t in (start, start + 1)})
        row = results(data)[TARGET]
        self.assertEqual(row["status"], "crowded")
        self.assertNotIn("candidateId", row)

    def test_candidate_seen_with_target_before_the_anchor_is_not_a_new_number(self):
        data = scene(visible=range(2, 6))
        tracks = data[2]
        p = tracks[0][1]
        tracks.append({t: p.copy() for t in range(2, 6)})
        # The other ID coexisted with the target at t=0 but had a gap at t=1.
        tracks[-1][0] = dict(p, x=p["x"] + p["r"] * 2.5)
        row = results(data)[TARGET]
        self.assertEqual(row["status"], "crowded")
        self.assertNotIn("candidateId", row)

    def test_both_anchor_and_drifted_location_respect_unpadded_field(self):
        for y, shifts in ((93, None), (76, [(0, 0)] * 2 + [(0, 10)] * 4)):
            with self.subTest(y=y):
                row = results(scene(center=(55, y), shifts=shifts))[TARGET]
                self.assertEqual(row["status"], "edge")
                self.assertEqual(row["checked"], [])

    def test_missing_frames_are_not_negative_evidence(self):
        data = scene()
        data[1][3]["reg"] = None
        row = results(data)[TARGET]
        self.assertEqual(row["checked"], [43, 45, 46])
        self.assertEqual(row["status"], "uncertain")
        data[1][1]["reg"] = None
        self.assertEqual(results(data)[TARGET]["checked"], [])
        for det in data[1]:
            det.clear()
        self.assertFalse(results(data))

    def test_black_field_overrides_apparently_stable_reference_positions(self):
        data = scene()
        for det in data[1][2:]:
            det["reg"].fill(0)
        self.assertEqual(results(data)[TARGET]["status"], "field_loss")

    def test_nonconsecutive_source_frames_cannot_establish_persistent_absence(self):
        data = scene()
        for frame in data[3][2:]:
            frame["sourceFrame"] += 5
        self.assertEqual(results(data)[TARGET]["status"], "uncertain")

    def test_quiet_requires_enough_frames_and_other_stable_tracks(self):
        for n, controls, expected in (
            (6, 3, "quiet"),
            (6, 2, "quiet"),
            (6, 1, "uncertain"),
            (4, 3, "uncertain"),
            (6, 0, "field_loss"),
        ):
            with self.subTest(count=n, controls=controls):
                row = results(scene(n, controls=controls))[TARGET]
                self.assertEqual(row["status"], expected)
                self.assertEqual(row["similar"], 0)

    def test_long_tail_checks_the_end_and_reports_actual_source_frame(self):
        data = scene(count=60, visible=(59,))
        for frame in data[3]:
            frame["sourceFrame"] += 37
        row = results(data)[TARGET]
        self.assertEqual(row["checked"][:6], [80, 81, 82, 83, 84, 85])
        self.assertLessEqual(len(row["checked"]), 12)
        self.assertEqual((row["status"], row["frame"]), ("visible", 137))

    def test_no_tail_or_provisional_track_not_reported(self):
        self.assertFalse(results(scene(count=1)))
        self.assertFalse(results(scene(count=2)))
        data = scene()
        data[0]["open_identity"] = [dict(provisional=True)]
        self.assertFalse(results(data))

    def test_small_object_uses_native_locator_once_per_frame_and_never_fills_in_a_tail(self):
        data = scene(radius=3, visible=(2, 4, 5))
        item, detected, tracks, _ = data
        item.update(source=object(), locator=0)
        original = deepcopy(tracks)
        planes = [np.repeat(np.repeat(f["reg"], 2, axis=0), 2, axis=1)[:200] for f in detected]
        detected[3]["reg"] = None
        calls = []

        def read(plan, t, channel):
            self.assertIs(plan, item)
            self.assertEqual(channel, 0)
            calls.append(t)
            return planes[t]

        with patch("guvstudio.core.runtime.tracking_plane", read):
            row = results(data)[TARGET]
            self.assertTrue(row["native"])
            self.assertEqual((row["status"], row["similar"], row["observed"]), ("visible", 3, 2))
            self.assertEqual(calls, [1, 2, 4, 5])
            self.assertEqual(row["checked"], [43, 45, 46])
            self.assertEqual(tracks, original)
            for im in planes[2:]:
                im.fill(12)
            self.assertEqual(results(data)[TARGET]["status"], "uncertain")

    def test_single_observation_tiny_or_featureless_anchor_is_insufficient(self):
        for case in ("once", "tiny", "blank"):
            with self.subTest(case=case):
                data = scene(radius=3 if case == "tiny" else 8.35)
                if case == "once":
                    del data[2][0][0]
                elif case == "blank":
                    data[1][1]["reg"].fill(12)
                row = results(data)[TARGET]
                self.assertEqual((row["status"], row["checked"]), ("uncertain", []))
