"""Checks for the optional full-resolution, non-circular recovery pass."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.segmentation.free_outline import aligned_outlines, needs_alignment
from guvstudio.tracking.open_recovery import attach_observations
from guvstudio.tracking.open_tracking import Identity
from guvstudio.tracking.outline_recovery import _geometry, local_detection, sites


def stop():
    pass


def endpoint(x=89, r=28):
    return dict(x=x, y=89, r=r)


def queries(*rows, t=1, times=None):
    return sites([_geometry(row, 1.0) for row in rows], times or list(range(len(rows))), t)


class OutlineRecovery(unittest.TestCase):
    def test_only_short_gaps_in_actual_sequence(self):
        left = [endpoint()]
        right = [endpoint(91)]
        self.assertEqual(len(queries(left, [], right)), 1)
        self.assertEqual(len(queries(left, [], [], right)), 1)
        self.assertEqual(len(queries(left, [], [], right, t=2)), 1)
        self.assertFalse(queries(left, [], [], [], right, t=2))
        self.assertFalse(queries(left, [], right, times=[0, 2, 3]))
        self.assertFalse(queries(left, [], right, t=0))
        self.assertFalse(queries(left, [], right, t=2))

    def test_no_duplicates_or_competing_anchors(self):
        left = [endpoint()]
        right = [endpoint(91)]
        self.assertFalse(queries(left, [endpoint(89, 6)], right))
        self.assertFalse(queries(left, [], [endpoint(93), endpoint(91)]))
        self.assertFalse(queries([endpoint(88), endpoint()], [], right))
        self.assertFalse(queries(left, [], [endpoint(103)]))
        self.assertFalse(queries(left, [], [endpoint(91, 45)]))
        self.assertFalse(queries([endpoint(r=10)], [], [endpoint(r=10)]))

    def test_requires_native_evidence_and_measures_native_shape(self):
        (site,) = queries([endpoint()], [], [endpoint(91)], times=[70, 71, 72])

        def recover(raw):
            return local_detection(raw, site, 1.0, 0.2, 1.0, "quantity", stop)

        y, x = np.indices((180, 180))

        def raw(xc):
            d = np.hypot(x - xc, y - 89)
            return np.rint(100 + 3900 * np.exp(-0.5 * ((d - 31) / 1.45) ** 2)).astype(np.uint16)

        self.assertIsNone(recover(np.full(x.shape, 100, np.uint16)))
        self.assertIsNone(recover(raw(111)))
        o = recover(raw(92))
        self.assertIsNotNone(o)
        self.assertAlmostEqual(o["x"], 92, delta=0.8)
        self.assertAlmostEqual(o["y"], 89, delta=0.8)
        self.assertGreater(o["freeOutlineSupport"], 0.82)
        self.assertGreater(o["d"], 9.0)
        self.assertLess(o["d"], 14.0)
        self.assertEqual(o["recovery_evidence"]["anchorFrame"], 71)
        self.assertEqual(o["recovery_evidence"]["endObservation"], (73, 1))
        self.assertGreater(len(o["poly"]), 15)

    def test_two_confirmed_owners_must_agree(self):
        for case in ("same", "different", "tentative", "occupied"):
            with self.subTest(case=case):
                hits = {0: dict(_review_index=0), 2: dict(_review_index=0)}
                tracks = [Identity(32, hits=hits, last=2, tentative=case == "tentative")]
                if case == "different":
                    tracks.append(Identity(33, hits={2: hits.pop(2)}, last=2))
                if case == "occupied":
                    hits[1] = dict(_review_index=1)
                plan = dict(
                    size=976,
                    times=[0, 1, 2],
                    open_events=[],
                    localRecovery={"added": 1},
                    open_frame_counts=[dict(observed=0, candidates=0, provisional=0) for t in range(3)],
                )
                obj = dict(
                    endpoint(),
                    d=56.0,
                    recovery_evidence=dict(
                        method="outline_gap", anchorFrame=1, anchorCandidate=1, endObservation=[3, 1]
                    ),
                )
                frames = [dict(objects=[]), dict(objects=[obj]), dict(objects=[])]
                attach_observations([[], [(0, obj)], []], tracks, plan, "A", stop, primary_frames=frames)
                self.assertEqual(plan["localRecovery"]["added"], int(case == "same"))
                self.assertEqual(len(frames[1]["objects"]), int(case == "same"))
                self.assertEqual(len(plan["open_events"]), int(case == "same"))
                if case == "same":
                    self.assertEqual(plan["open_events"][0]["number"], 32)
                    self.assertIn(1, tracks[0].hits)
                else:
                    self.assertEqual(plan["localRecovery"]["identityWithheld"], 1)

    def test_optional_recovery_cannot_change_the_original_landmark(self):
        gap = dict(outlineKind="gradient", recovery_evidence={"method": "outline_gap"}, d=39.0)
        a = dict(outlineKind="rim", _outer=dict(d=52.0))
        b = dict(outlineKind="gradient", _outer=dict(d=53.0))
        self.assertFalse(needs_alignment([a, gap]))
        self.assertTrue(needs_alignment([a, gap, b]))
        self.assertEqual(len(list(aligned_outlines([a, gap, b]))), 3)
        self.assertEqual((a["d"], b["d"]), (52.0, 53.0))
        self.assertFalse(gap["edge_valid"])
        self.assertFalse(gap["edge_status"].startswith("原图"))
        x = dict(d=38.0, _outer=dict(d=50.0))
        self.assertEqual(list(aligned_outlines([x, dict(d=39.0)])), [])
        self.assertEqual(x, dict(d=38.0))


if __name__ == "__main__":
    unittest.main()
