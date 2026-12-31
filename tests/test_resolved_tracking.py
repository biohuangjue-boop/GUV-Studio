"""Decisions about contacts and resolution must not manufacture identities."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.pipeline.smart import saved_relink_version
from guvstudio.segmentation.rim_signature import sample
from guvstudio.selection.clear_rules import evaluate
from guvstudio.selection.shape_quality import assess_frame
from guvstudio.selection.track_control import relink_settings
from guvstudio.tracking import weak_link
from guvstudio.tracking.gap_diagnostics import GapDiagnostics, export_missing
from guvstudio.tracking.adjacent_rims import distinct, separator
from guvstudio.tracking.ring_gap import _continuous_sites, _verified_claims
from test_arc_recovery import run_arc, scene


def pair(centers=(40, 74), *, split=True):
    image = np.full((120, 120), 100, np.uint16)
    if split:
        cv2.line(image, (57, 15), (57, 105), 1200, 2)
    else:
        cv2.circle(image, (57, 60), 1, 1200, -1)
    props = []
    for number, x in enumerate(centers, 1):
        ev = dict(
            arcVersion=2, edgeSupport=.9, largestBlindArcDeg=30, radiusResidual=.03,
            leftRimSimilarity=.9, rightRimSimilarity=.9, leftContext=.5, rightContext=.45,
        )
        obj = dict(x=x, y=60, r=20, recovery_evidence=ev)
        props.append((SimpleNamespace(number=number), 0, 2, obj))
    return props, SimpleNamespace(raw=lambda t: image, scale=1)


class ResolvedTracking(unittest.TestCase):
    def test_shared_crest_only_with_separate_cores_and_two_independent_rims(self):
        for split in [True, False]:
            props, search = pair(split=split)
            for order in [props, list(reversed(props))]:
                audit = dict(competing=0, arcs=dict(shorterReserved=0))
                out = list(_verified_claims({1: order}, 2, audit, lambda: None, search=search))
                self.assertEqual(sum(len(rows) for _, rows in out), 2 if split else 0)
                self.assertEqual(audit["competing"], 0 if split else 2)
                if split:
                    for _, _, _, obj in order:
                        self.assertGreaterEqual(obj["recovery_evidence"]["separatorLines"], 5)
                        self.assertTrue(obj["recovery_evidence"]["peripheralContact"])
        props, search = pair((48, 66))
        self.assertFalse(distinct(props[0][3], props[1][3], 18, 1, search))
        for key, value in [("arcVersion", 0), ("edgeSupport", .5), ("leftContext", .1)]:
            props, search = pair()
            props[1][3]["recovery_evidence"][key] = value
            self.assertFalse(distinct(props[0][3], props[1][3], 34, 1, search))

    def test_no_boundary_for_flat_filled_or_single_bright_center(self):
        for plane in (np.zeros((110, 110), np.uint16), None):
            self.assertEqual(separator(plane, [40, 60], [74, 60], 20, 20), 0)
        filled = np.zeros((110, 110), np.uint16)
        cv2.rectangle(filled, (33, 50), (82, 70), 6100, -1)
        self.assertEqual(separator(filled, [40, 60], [74, 60], 20, 20), 0)
        props, search = pair()
        self.assertEqual(separator(search.raw(1), [40, 60], [74, 60], 20, 20), 7)
        self.assertEqual(separator(search.raw(1), [74, 60], [40, 60], 20, 20), 7)

    def test_long_window_never_promotes_blank_or_isolated_exposures(self):
        for missing, expected in [([], 16), ([6], 15), (list(range(3, 8)), 0)]:
            frames, plan, tr, planes = scene(16)
            plan["relinkSettings"] = dict(relink_settings(5), same_id_gap=90)
            for t in missing:
                planes[t][:] = 0
            result = run_arc(frames, plan, tr, planes)
            self.assertEqual(result, expected)
            self.assertTrue(all(t not in tr.hits for t in missing))
            self.assertEqual(plan["localRecovery"]["ringGap"]["arcs"]["longAdded"], result)
            for t in set(tr.hits) - {0, 17}:
                proof = tr.hits[t]["recovery_evidence"]
                self.assertEqual(proof["longSupportedFrames"], result)
                self.assertTrue(proof["extendedSameId"])
        self.assertEqual(_continuous_sites(0, 16, set(range(2, 15, 2))), set())
        self.assertNotIn(3, _continuous_sites(0, 16, {3, *range(5, 16)}))

    def test_long_search_does_not_expand_id_motion_or_cross_fov(self):
        for case in ["default", "too_far", "noncontiguous", "joined"]:
            frames, plan, tr, planes = scene(15)
            plan["relinkSettings"] = dict(relink_settings(5), same_id_gap=90 if case != "default" else 12)
            if case == "too_far":
                tr.hits[16]["x"] += 9
            elif case == "noncontiguous":
                plan["times"][-1] += 1
            elif case == "joined":
                tr.hits[0]["original_open_number"] = 500
            self.assertEqual(run_arc(frames, plan, tr, planes), 0, case)

    def test_new_screen_keeps_raw_record_and_relaxed_review(self):
        y, x = np.indices((90, 90))
        r = np.hypot(x - 45, y - 45)
        disk = np.uint16(50 + 3000 / (1 + np.exp((r - 5) / .65)))
        ring = np.uint16(50 + 3000 * np.exp(-.5 * ((r - 5) / .68) ** 2))
        obj = dict(x=45, y=45, r=5)
        spot = assess_frame(disk, [obj], SIDE, 1, inspect_crossings=True)[0]
        self.assertIn("unresolved_spot", spot["reasons"])
        self.assertFalse(evaluate(spot)["keep"])
        self.assertNotIn("unresolved_spot", evaluate(spot, "relaxed")["reasons"])
        self.assertNotIn("unresolved_spot", assess_frame(disk, [obj], SIDE, 1)[0]["reasons"])
        self.assertNotIn("unresolved_spot", assess_frame(ring, [obj], SIDE, 1, inspect_crossings=True)[0]["reasons"])
        self.assertEqual(obj, dict(x=45, y=45, r=5))
        self.assertGreater(sample(ring, (45, 45), 5)["band"], .7)

    def test_saved_stops_follow_actual_frames_and_do_not_cover_manual_measurements(self):
        gaps = GapDiagnostics(list(range(30, 41)))
        req = SimpleNamespace(a=0, b=10, track=SimpleNamespace(number=7))
        gaps.record(req, [1, 2, 3, 4], "edge")
        gaps.record(req, [5, 6, 7, 8, 9], "offered")
        gaps.measured(7, 5)
        gaps.measured(7, 8)
        gaps.continuous_veto(7, 9)
        diag = gaps.compact()
        self.assertEqual(diag["byNumber"]["7"], [
            [32, 35, 31, 41, "edge"], [37, 38, 31, 41, "competing"], [40, 40, 31, 41, "long_support"],
        ])
        frames = [dict(sourceFrame=t, objects=[["a_G07"]] if t in (31, 34, 36, 39, 41) else [])
                  for t in range(31, 42)]
        table = []
        export_missing([dict(key="a", frames=frames, gapDiagnostics=diag)],
                       lambda name: SimpleNamespace(writerow=table.append))
        self.assertEqual([row[2:5] for row in table[1:]], [[32, 33, 2], [35, 35, 1], [37, 38, 2], [40, 40, 1]])
        self.assertTrue(all(len(row) == len(table[0]) for row in table))
        export_missing([dict(key="old")], lambda name: self.fail("no legacy gap file"))

    def test_long_series_notes_cover_only_unmeasured_frames(self):
        frames, plan, tr, planes = scene(16)
        plan["relinkSettings"] = dict(relink_settings(5), same_id_gap=90)
        planes[7][:] = 0
        self.assertEqual(run_arc(frames, plan, tr, planes), 15)
        self.assertEqual(plan["gapDiagnostics"]["byNumber"][str(tr.number)], [[8, 8, 1, 18, "edge"]])

    def test_small_peripheral_response_requires_repeated_evidence(self):
        from guvstudio.selection.crossing_edge import witness

        evidence = dict(corroborated=True, points=[40, 30, 36, 30, 44, 30], evidence="ridge")
        location = np.array([40., 40., 20.])
        with patch("guvstudio.selection.crossing_edge._single", side_effect=[dict(evidence)] + [None] * 8):
            self.assertFalse(witness(None, location)["corroborated"])
        with patch("guvstudio.selection.crossing_edge._single", return_value=dict(evidence)):
            self.assertTrue(witness(None, location)["corroborated"])
        with patch("guvstudio.selection.crossing_edge._single", return_value=dict(evidence, points=[40, 39])) as fn:
            self.assertTrue(witness(None, location)["corroborated"])
            fn.assert_called_once()

    def test_weak_relaxed_proposal_veto_preserves_balanced_connectivity(self):
        obj = dict(x=40, y=60, r=5)
        old, piece = SimpleNamespace(hits={0: obj}), SimpleNamespace(hits={4: obj})
        entries = [dict(old=1, fragment=2, blocked=None, gap=n, shift=.4, sizeChange=.1, similarity=.95) for n in [1, 3]]
        plan = dict(source=SimpleNamespace(membrane=0), locator=0, size=SIDE, times=list(range(5)), availability=[{}]*5)
        with (
            patch.object(weak_link, "tracking_plane", return_value=np.zeros((100, 100), np.uint16)) as read,
            patch.object(weak_link, "sample", return_value=dict(band=0., ridge=.08, drop=.5)),
        ):
            weak_link.screen(entries, {1: old, 2: piece}, dict(plan, candidateMode="free_outline"), lambda: None)
            weak_link.screen(entries, {1: old, 2: piece}, dict(plan, source=SimpleNamespace(brightfield=0)), lambda: None)
            read.assert_not_called()
            weak_link.screen(entries, {1: old, 2: piece}, plan, lambda: None)
            self.assertEqual(read.call_count, 2)
        self.assertIsNone(entries[0]["blocked"])
        self.assertEqual(entries[1]["blocked"], "unresolved_feature")
        self.assertEqual(entries[1]["rimCheck"]["frames"], [1, 5])
        self.assertFalse(weak_link.unresolved(4.9, .75, .3, True))
        for version in (1, 2, 3, 4, 5):
            self.assertEqual(saved_relink_version(dict(simpleAnalysis=dict(relinkVersion=version))), version)
        with self.assertRaises(ValueError):
            saved_relink_version(dict(simpleAnalysis=dict(relinkVersion=6)))
