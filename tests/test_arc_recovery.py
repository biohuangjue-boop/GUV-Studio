"""Raw observations, not interpolated measurements, support gap recovery."""

import unittest
from dataclasses import replace
from unittest.mock import patch

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.review.plan import same_associations
from guvstudio.selection.clear_rules import evaluate
from guvstudio.selection.relink_settings import normalize
from guvstudio.selection.shape_quality import assess_frame
from guvstudio.selection.track_control import relink_level, relink_settings
from guvstudio.tracking.arc_evidence import fit
from guvstudio.tracking.arc_recovery import _check, contact, limits
from guvstudio.tracking.open_recovery import _Index
from guvstudio.tracking.rim_conflict import mark_seeds, verify
from guvstudio.tracking.ring_gap import _Search, _prioritize, add_ring_gaps, gap_limit, search_limit
from test_ring_gap import setup


def scene(gap=1, shift=0, brightness=1):
    frames, plan, tr, planes = setup(gap, membrane=True)
    y, x = np.indices(planes[0].shape)
    for t, im in enumerate(planes):
        dx = x - (80 + t * shift + int(0 < t <= gap))
        dy = y - 72
        r, a = np.hypot(dx, dy), np.arctan2(dy, dx)
        # Distinct angular pattern and adjacent structures, with an independent
        # displacement inside the gap. Only the detector channel is present.
        z = 300 + 50 * np.cos(dx * .25) + 30 * np.sin(.2 * dy)
        z += 2200 * np.exp(-.5 * ((r - 22) / 1.35)**2) * (1 + .6 * np.sin(3 * a))
        z += 1400 * np.exp(-.5 * ((dx + 30)**2 + (dy - 10)**2) / 9)
        im[:] = np.uint16(z * (brightness if 0 < t <= gap else 1.0))
        if t in tr.hits:
            tr.hits[t]["x"] += shift * t
    return frames, plan, tr, planes


def run_arc(frames, plan, tr, planes, *, drift=None, other=()):
    def raw(p, t, c):
        assert c == 0
        return planes[t]

    with (
        patch("guvstudio.core.runtime.tracking_plane", side_effect=raw),
        patch.object(_Search, "measure", return_value=None),
    ):
        return add_ring_gaps(frames, plan, [tr, *other], "C1", lambda: None, drifts=drift)


class ArcRecoveryTests(unittest.TestCase):
    def test_independent_measurement_survives_intensity_change(self):
        bundle = scene(2, brightness=.19)
        frames, plan, tr, planes = bundle
        original = [im.copy() for im in planes]
        self.assertEqual(run_arc(*bundle), 2)
        self.assertTrue(all(np.array_equal(a, b) for a, b in zip(planes, original)))
        self.assertEqual(plan["localRecovery"]["ringGap"]["arcs"]["multiFrame"], 2)
        for t in (1, 2):
            obj = tr.hits[t]
            saved = frames[t]["objects"][obj["_review_index"]]
            self.assertEqual(saved["recovery_evidence"], obj["recovery_evidence"])
            np.testing.assert_array_equal(saved["poly"], obj["poly"])
            self.assertAlmostEqual(obj["x"], 81, delta=.35)
            self.assertAlmostEqual(obj["area"], cv2.contourArea(obj["poly"]) / 4, delta=1e-4)
            ev = obj["recovery_evidence"]
            self.assertEqual((ev["anchorFrame"], ev["rightAnchorFrame"]), (1, 4))
            self.assertGreaterEqual(ev["edgeSupport"], .60)
            self.assertGreaterEqual(ev["agreeingSectors"], 7)
            self.assertIn("分区圆弧", obj["source"])

    def test_extension_does_not_relax_id_linking_and_never_bridges_a_blank(self):
        for extension, expected in ((0, 0), (6, 3), (12, 3)):
            with self.subTest(extension=extension):
                bundle = scene(4)
                frames, plan, tr, planes = bundle
                planes[2][:] = 0
                settings = plan["relinkSettings"]
                if extension:
                    settings["same_id_gap"] = extension
                self.assertEqual(relink_level(settings), 5)
                self.assertEqual(gap_limit(settings), 2)
                self.assertEqual(search_limit(settings), extension or 2)
                self.assertEqual(run_arc(*bundle), expected)
                self.assertNotIn(2, tr.hits)
                arcs = plan["localRecovery"]["ringGap"]["arcs"]
                self.assertEqual(arcs["extended"], expected)
                self.assertEqual(arcs["missing"], arcs["proposed"] + sum(arcs["rejected"].values()))
                if extension:
                    self.assertTrue(tr.hits[3]["recovery_evidence"]["extendedSameId"])
                    self.assertEqual(plan["localRecovery"]["ringGap"]["partialGaps"], 1)

    def test_arc_provenance_is_attached_to_the_right_observation_in_csv(self):
        import csv
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from guvstudio.reporting.tables import write_open_tables

        frames, plan, tr, planes = scene(4)
        plan["relinkSettings"] = dict(relink_settings(5), same_id_gap=6)
        self.assertEqual(run_arc(frames, plan, tr, planes), 4)
        events = [e for e in plan["open_events"] if e.get("recoveryEvidence")]
        events.append(dict(events[0], event="first", sourceFrame=1, recoveryEvidence=None))
        fields = [dict(key="01_00", spatialUnit="px", openEvents=events, smartTracking={})]
        with TemporaryDirectory() as t:
            root = Path(t)
            (root / "results").mkdir()
            write_open_tables(root, fields, include_counts=False)
            with (root / "results" / "逐帧身份事件.csv").open(encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[-1]["同号补找证据"], "")
        for row in rows[:-1]:
            self.assertEqual(row["同号补找证据"], "分区圆弧双端实测")
            self.assertEqual(row["同号延长搜索"], "1")
            self.assertEqual(row["两端之间帧数"], "4")
            self.assertGreater(int(row["原始帧"]), int(row["补找左端原始帧"]))
            self.assertLess(int(row["原始帧"]), int(row["补找右端原始帧"]))
            self.assertGreaterEqual(float(row["当帧边缘支持比例"]), .60)

    def test_optional_extensions_never_steal_an_existing_site(self):
        def claim(start, gap, x):
            return (None, start, start + gap + 1, dict(x=x, y=40, r=15))

        short = claim(6, 2, 100)
        mid = claim(5, 4, 108)
        late = claim(0, 11, 114)
        separate = claim(0, 11, 190)
        for order in ([late, mid, short, separate], [separate, mid, short, late]):
            audit = dict(competing=0, arcs=dict(shorterReserved=0))
            self.assertEqual(_prioritize(order, 2, audit), [short, separate])
            self.assertEqual(audit, dict(competing=2, arcs=dict(shorterReserved=2)))

    def test_field_motion_is_not_individual_motion(self):
        bundle = scene(2, shift=6)
        self.assertEqual(run_arc(*bundle), 0)
        self.assertEqual(run_arc(*bundle, drift=np.array([[6*t, 0] for t in range(4)])), 2)

    def test_ineligible_anchors_and_channels(self):
        for why in ("pending", "provisional", "recovered", "missing", "jump", "bf", "off", "small"):
            with self.subTest(why=why):
                frames, plan, tr, planes = bundle = scene()
                plan["relinkSettings"]["same_id_gap"] = 12
                if why == "pending":
                    tr.hits[0]["open_status"] = "ambiguous"
                elif why == "provisional":
                    tr.tentative = True
                elif why == "recovered":
                    tr.hits[0]["recovery_evidence"] = {}
                elif why == "missing":
                    frames[1]["reg"] = None
                elif why == "jump":
                    plan["times"][-1] = 3
                elif why == "bf":
                    plan["source"] = replace(plan["source"], brightfield=0)
                elif why == "off":
                    plan["relinkSettings"]["enabled"] = False
                else:
                    tr.hits[0]["r"] = 6
                self.assertEqual(run_arc(*bundle), 0)
                self.assertEqual(set(tr.hits), {0, 2})

    def test_veto_contested_locations_but_allow_contact_with_a_visible_rim(self):
        pos = np.array([80, 72])
        for dist, outcome in ((22, 2), (42, 1), (55, 0)):
            with self.subTest(distance=dist):
                frames, plan, tr, planes = bundle = scene()
                obj = dict(x=80 + dist, y=72, r=24)
                frames[1]["objects"].append(obj)
                self.assertEqual(contact(_Index([obj]), pos, 24), outcome)
                self.assertEqual(run_arc(*bundle), int(outcome < 2))
                self.assertIs(frames[1]["objects"][0], obj)
                if outcome == 1:
                    self.assertTrue(tr.hits[1]["recovery_evidence"]["peripheralContact"])

    def test_reject_different_surroundings_even_with_identical_center(self):
        im = scene()[3][0]
        arc = fit(im, np.array([80, 72]), 24)
        other = replace(arc, surroundings=-arc.surroundings)
        args = (arc, arc, .5, np.zeros(2), 0, 1, .75)
        self.assertIsNone(_check(arc, *args)[1])
        self.assertEqual(_check(other, *args)[1], "surroundings")
        self.assertIsNone(fit(im, np.array([2, 5]), 24))
        self.assertIsNone(fit(None, np.array([80, 72]), 24))

    def test_review_requires_recomputation_only_when_search_can_change(self):
        saved = relink_settings(5)
        ring = dict(maxGap=2, arcs=dict(missing=100))
        field = dict(localRecovery=dict(ringGap=ring), relinkAudit=dict(version=2, settings=saved, proposals=[]))
        self.assertFalse(same_associations(field, saved, relink_settings(4)))
        self.assertFalse(same_associations(field, saved, dict(saved, same_id_gap=6)))
        self.assertTrue(same_associations(field, saved, saved))
        ring["arcs"]["missing"] = 0
        self.assertTrue(same_associations(field, saved, relink_settings(4)))
        self.assertEqual(limits(relink_settings(12)), (.90, .25, .70))
        for invalid in (0, 1, -6, 11, 13, 6.0, True, "6", None):
            with self.assertRaises(ValueError):
                normalize(dict(saved, same_id_gap=invalid))


class RimConflictTests(unittest.TestCase):
    def test_two_distinct_rims_must_coexist_on_the_actual_frame(self):
        plane = np.zeros((240, 240), np.uint16)
        cv2.circle(plane, (120, 120), 60, 3200, 2)
        one = dict(x=120, y=120, r=61, d=122)
        two = dict(x=106, y=113, r=45, d=90)
        track = {0: one, 1: two}
        mark_seeds([track], dict(size=SIDE, times=[0, 1]), lambda: None)
        self.assertNotIn("_rimHints", one)
        self.assertNotIn("_rimHints", two)
        hints = track[0]["_rimHints"]
        self.assertIsNone(verify(plane, [120, 120, 61], hints))
        cv2.circle(plane, (106, 113), 44, 2700, 2)
        row = assess_frame(plane, [track[0]], SIDE, 1)[0]
        self.assertIn("competing_rims", row["reasons"])
        self.assertEqual(row["competingRims"]["probeFrame"], 2)
        for level in ("relaxed", "standard", "strict"):
            self.assertFalse(evaluate(row, level)["keep"])

    def test_transverse_internal_edge_is_a_screen_not_a_new_identity(self):
        from guvstudio.selection.crossing_edge import witness

        y, x = np.indices((200, 200))
        disk = np.hypot(x - 100, y - 100)
        clean = np.uint16(90 + 1800 * (disk < 50))
        self.assertIsNone(witness(clean, (100, 100, 50)))
        self.assertIsNone(witness(clean, (100, 100, 8)))
        # A strong, curved edge crosses the target well away from its center.
        overlap = np.uint16(clean + 1400 * (np.hypot(x - 100, y - 49) < 30))
        original = overlap.copy()
        result = witness(overlap, (100, 100, 50))
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result["spanR"], .85)
        self.assertLessEqual(len(result["points"]), 192)
        np.testing.assert_array_equal(overlap, original)
        objects = [dict(x=100, y=100, r=50, d=100)]
        checked = assess_frame(overlap, objects, SIDE, 1, inspect_crossings=True)
        self.assertEqual(len(checked), 1)
        self.assertNotIn("crossing_edge", assess_frame(overlap, objects, SIDE, 1)[0]["reasons"])
        self.assertIn("crossing_edge", checked[0]["reasons"])
        self.assertFalse(evaluate(checked[0], "standard")["keep"])
        self.assertTrue(evaluate(checked[0], "relaxed")["keep"])
        self.assertNotIn("crossingEdge", objects[0])

    def test_concentric_and_non_contiguous_observations(self):
        plane = np.zeros((240, 240), np.uint16)
        for r in (44, 60):
            cv2.circle(plane, (120, 120), r, 2800, 2)
        self.assertIsNone(verify(plane, [120, 120, 61], [((120, 120), 45, 3)]))
        tr = {0: dict(x=120, y=120, r=61), 1: dict(x=106, y=113, r=45)}
        mark_seeds([tr], dict(size=SIDE, times=[0, 2]), lambda: None)
        self.assertNotIn("_rimHints", tr[0])
