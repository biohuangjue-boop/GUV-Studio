"""Short-gap recovery requires independent endpoints, real images and a unique rim."""

import unittest
from unittest.mock import patch

import cv2
import numpy as np

from guvstudio.core.geometry import SIDE
from guvstudio.core.models import Options, Source
from guvstudio.review.plan import same_associations
from guvstudio.selection.track_control import relink_settings
from guvstudio.tracking.bracket_recovery import attach_bracketed
from guvstudio.tracking.open_tracking import Identity, open_tracks
from guvstudio.tracking.ring_gap import add_ring_gaps, enabled, gap_limit
from guvstudio.tracking.sequences import track_field


def setup(gap=1, level=5, membrane=False):
    frames = []
    planes = []
    tr = Identity(17, last=gap + 1)
    for t in range(gap + 2):
        raw = np.zeros((148, 160), dtype=np.uint16)
        # The middle exposure is intentionally displaced from interpolation.
        x = 82 if 0 < t < gap + 1 else 80
        cv2.circle(raw, (x, 72), 24, 3000, 2)
        planes.append(raw)
        frame = dict(objects=[], reg=np.zeros((488, 488), "uint8"), exterior=np.ones((37, 40), bool))
        if not 0 < t < gap + 1:
            obj = dict(x=80, y=72, r=24, d=24, _review_index=0, poly=None, area=452)
            tr.hits[t] = obj
            frame["objects"].append(obj)
        frames.append(frame)
    plan = dict(
        size=SIDE,
        source=Source("synthetic", 0, 0 if membrane else None, 0, 0.5),
        locator=0,
        times=list(range(len(frames))),
        relinkSettings=relink_settings(level),
        localRecovery=dict(added=0),
        open_frame_counts=[
            dict(observed=0, candidates=0, provisional=0, reappeared=int(t == gap + 1))
            for t in range(gap + 2)
        ],
        open_events=[dict(t=gap + 1, number=17, candidate=1, event="reappear", gap=gap)],
    )
    return frames, plan, tr, planes


def recover(frames, plan, tr, planes):
    with patch("guvstudio.core.runtime.tracking_plane", side_effect=lambda p, t, c: planes[t]):
        return add_ring_gaps(frames, plan, [tr], "C1", lambda: None)


class RingGapTests(unittest.TestCase):
    def test_real_edge_not_interpolated(self):
        frames, plan, tr, planes = setup(2)
        before = dict(tr.hits)
        self.assertEqual(recover(frames, plan, tr, planes), 2)
        for t, obj in before.items():
            self.assertEqual({k: tr.hits[t][k] for k in obj}, obj)
        for t in (1, 2):
            o = tr.hits[t]
            self.assertAlmostEqual(o["x"], 82, delta=0.6)
            self.assertAlmostEqual(o["d"], 24, delta=2.5)
            self.assertAlmostEqual(o["area"], cv2.contourArea(o["poly"]) / 4, delta=1e-4)
            self.assertFalse(frames[t]["exterior"][18, 20])
            self.assertIn("双端实测", o["source"])
            self.assertEqual(o["recovery_evidence"]["rightAnchorFrame"], 4)
            self.assertEqual(plan["open_frame_counts"][t]["observed"], 1)
        self.assertEqual(plan["open_events"][-1]["event"], "local_continuity")
        self.assertEqual(plan["open_frame_counts"][-1]["reappeared"], 0)
        self.assertEqual(plan["localRecovery"]["ringGap"]["added"], 2)

    def test_conflicting_neighbor_rejected_enclosed_spot_allowed(self):
        for radius, shift, expected in [(3, 9, 1), (14, 6, 0), (24, 20, 0), (7, 20, 0)]:
            with self.subTest(radius=radius, shift=shift):
                frames, plan, tr, planes = setup()
                neighbor = dict(x=80 + shift, y=72, r=radius)
                frames[1]["objects"].append(neighbor)
                self.assertEqual(recover(frames, plan, tr, planes), expected)
                self.assertIs(frames[1]["objects"][0], neighbor)
                self.assertEqual(len(frames[1]["objects"]), expected + 1)

    def test_blank_or_missing_rejects_entire_pair(self):
        for bad in ("blank", "missing", "jump", "cut", "tentative", "relinked", "local", "skipped"):
            with self.subTest(bad=bad):
                frames, plan, tr, planes = setup(2)
                if bad == "blank":
                    planes[2][:] = 0
                elif bad == "missing":
                    frames[2]["reg"] = None
                elif bad == "jump":
                    tr.hits[3]["x"] = 103
                elif bad == "cut":
                    tr.hits[3]["r"] = 13
                elif bad == "tentative":
                    tr.tentative = True
                elif bad == "relinked":
                    tr.hits[0]["original_open_number"] = 18
                elif bad == "local":
                    tr.hits[0]["recovery_evidence"] = {}
                else:
                    plan["times"][-1] = 9
                self.assertEqual(recover(frames, plan, tr, planes), 0)
                self.assertEqual(set(tr.hits), {0, 3})
                self.assertFalse(frames[1]["objects"])

    def test_level_and_cache(self):
        self.assertEqual([gap_limit(relink_settings(i)) for i in range(13)], [0, 1, 1] + [2] * 10)
        self.assertEqual(recover(*setup(1, 0)), 0)
        self.assertEqual(recover(*setup(2, 1)), 0)
        self.assertEqual(recover(*setup(1, 1, True)), 1)
        _, plan, _, _ = setup()
        self.assertFalse(enabled(plan, Options(candidate_mode="free_outline")))
        self.assertFalse(enabled(plan, Options(local_tracking=False)))
        old = relink_settings(5)
        f = dict(
            localRecovery=dict(ringGap=dict(maxGap=2)),
            relinkAudit=dict(version=2, settings=old, proposals=[]),
        )
        for level in (0, 1, 2, 10):
            self.assertFalse(same_associations(f, old, relink_settings(level)))
        self.assertTrue(same_associations(f, old, relink_settings(4)))
        self.assertTrue(same_associations(f, old, old))

    def test_primary_and_alternate_share_one_physical_measurement(self):
        frames, plan, _, planes = setup()
        opts = Options(cohort_mode="all_frames", tracking_profile="recommended", smart_bridge=False)
        with patch("guvstudio.core.runtime.tracking_plane", side_effect=lambda p, t, c: planes[t]):
            tracks, _, _ = track_field(frames, plan, opts, lambda: None, lambda: None)
        self.assertEqual(len(tracks), 1)
        self.assertEqual(set(tracks[0]), {0, 1, 2})
        with patch("guvstudio.core.runtime.tracking_plane", side_effect=AssertionError):
            alternate = open_tracks(frames, dict(plan), opts, lambda: None, primary_recovery=True)
        self.assertEqual(set(alternate[0]), {0, 1, 2})
        self.assertEqual(len(frames[1]["objects"]), 1)
        self.assertEqual(plan["localRecovery"]["added"], 1)

    def test_alternate_fit_cannot_force_a_join_across_two_ids_or_partial_gap(self):
        frames, plan, tr, planes = setup(2)
        self.assertEqual(recover(frames, plan, tr, planes), 2)
        rows = [[], [(0, frames[1]["objects"][0])], [(0, frames[2]["objects"][0])], []]
        for split in (True, False):
            _, alternate, owner, _ = setup(2)
            owners = [owner]
            if split:
                owners.append(Identity(18, hits={3: owner.hits.pop(3)}, last=3))
            else:
                owner.hits[1] = dict(owner.hits[0])
            attach_bracketed(rows, owners, alternate, "C1", lambda: None)
            self.assertNotIn(2, owner.hits)
            self.assertTrue(all(tr.tentative for tr in owners[-2:]))
            self.assertEqual(alternate["open_frame_counts"][3]["reappeared"], 1)
