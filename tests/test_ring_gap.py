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

    def test_reject_invalid_anchors_or_timeline(self):
        for bad in ("jump", "cut", "tentative", "relinked", "local", "skipped"):
            with self.subTest(bad=bad):
                frames, plan, tr, planes = setup(2)
                if bad == "jump":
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

    def test_blank_or_missing_frame_does_not_discard_real_measurements(self):
        for bad in ("blank", "missing", "noise", "conflict"):
            with self.subTest(bad=bad):
                frames, plan, tr, planes = setup(2)
                if bad == "blank":
                    planes[1][:] = 0
                elif bad == "missing":
                    frames[1]["reg"] = None
                elif bad == "noise":
                    planes[1] = np.random.default_rng(14).integers(0, 200, planes[1].shape, dtype=np.uint16)
                else:
                    frames[1]["objects"].append(dict(x=84, y=72, r=21))
                self.assertEqual(recover(frames, plan, tr, planes), 1)
                self.assertEqual(set(tr.hits), {0, 2, 3})
                self.assertEqual(plan["localRecovery"]["ringGap"]["partialGaps"], 1)
                self.assertEqual(plan["open_events"][-1]["gap"], 1)
                self.assertEqual(plan["open_frame_counts"][-1]["reappeared"], 1)
                rows = [[], [], [(0, frames[2]["objects"][0])], []]
                _, alternate, owner, _ = setup(2)
                attach_bracketed(rows, [owner], alternate, "C1", lambda: None)
                self.assertEqual(set(owner.hits), {0, 2, 3})
                self.assertEqual(alternate["open_events"][-1]["gap"], 1)
                self.assertEqual(alternate["open_frame_counts"][-1]["reappeared"], 1)

    def test_moving_and_growing_and_long_intervals(self):
        for gap, level in ((2, 5), (3, 8), (6, 11), (12, 12)):
            with self.subTest(gap=gap):
                frames, plan, tr, planes = setup(gap, level)
                for t, im in enumerate(planes):
                    x = 80 + round(12 * t / (gap + 1))
                    r = 24 + round(5 * t / (gap + 1))
                    im[:] = 0
                    cv2.circle(im, (x, 72), r, 3000, 2)
                tr.hits[gap + 1].update(x=x, r=r)
                self.assertEqual(recover(frames, plan, tr, planes), gap)
                self.assertEqual(plan["localRecovery"]["ringGap"]["completeGaps"], 1)
                self.assertEqual(plan["open_frame_counts"][-1]["reappeared"], 0)
                rows = [[(0, f["objects"][0])] if 0 < t <= gap else [] for t, f in enumerate(frames)]
                _, alternate, owner, _ = setup(gap, level)
                attach_bracketed(rows, [owner], alternate, "C1", lambda: None)
                self.assertEqual(set(owner.hits), set(range(gap + 2)))
                self.assertEqual(alternate["open_frame_counts"][-1]["reappeared"], 0)
                for t in range(1, gap + 1):
                    self.assertAlmostEqual(tr.hits[t]["x"], 80 + round(12 * t / (gap + 1)), delta=0.6)
                    self.assertAlmostEqual(tr.hits[t]["r"], 24 + round(5 * t / (gap + 1)), delta=2.5)

    def test_template_retry_accepts_numpy_float64_detector_values(self):
        frames, plan, tr, planes = setup()
        for o in tr.hits.values():
            for key in ("x", "y", "r"):
                o[key] = np.float64(o[key])
        planes[1][:] = 0
        cv2.circle(planes[1], (86, 72), 24, 700, 2)
        self.assertEqual(recover(frames, plan, tr, planes), 1)
        self.assertEqual(plan["localRecovery"]["ringGap"]["templateRefined"], 1)

    def test_template_retry_uses_jittered_rim_only(self):
        for shift, expected in ((6, 1), (15, 0)):
            frames, plan, tr, planes = setup()
            planes[1][:] = 0
            cv2.circle(planes[1], (80 + shift, 72), 24, 700, 2)
            self.assertEqual(recover(frames, plan, tr, planes), expected)
            if expected:
                self.assertEqual(plan["localRecovery"]["ringGap"]["templateRefined"], 1)
                self.assertAlmostEqual(tr.hits[1]["x"], 86, delta=0.6)

    def test_only_verified_relinks_may_anchor_recovery(self):
        for accepted, target, expected in ((True, 17, 2), (False, 17, 0), (True, 18, 0)):
            frames, plan, tr, planes = setup(2)
            tr.hits[3].update(original_open_number=31, open_status="relink")
            plan["open_events"][-1].update(event="relink")
            plan["relinkAudit"] = dict(
                proposals=[dict(fragment=31, old=17, savedTarget=target, accepted=accepted)]
            )
            self.assertEqual(recover(frames, plan, tr, planes), expected)
            self.assertEqual(plan["localRecovery"]["ringGap"]["relinkAnchors"], expected)
            self.assertEqual(tr.hits[3]["original_open_number"], 31)
            self.assertEqual(plan["open_events"][-1]["event"], "relink")
            self.assertEqual(plan["open_events"][-1]["gap"], 2 - expected)

    def test_level_and_cache(self):
        self.assertEqual(
            [gap_limit(relink_settings(i)) for i in range(13)], [0, 1, 1] + [2] * 5 + [3] * 3 + [6, 12]
        )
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

    def test_full_pipeline_replay_leaves_hidden_frame_blank_and_retains_id(self):
        frames, plan, _, planes = setup(6, 11)
        planes[2][:] = 0
        opts = Options(cohort_mode="all_frames", tracking_profile="recommended", smart_bridge=False)
        with patch("guvstudio.core.runtime.tracking_plane", side_effect=lambda p, t, c: planes[t]):
            primary, _, _ = track_field(frames, plan, opts, lambda: None, lambda: None)
        self.assertEqual(len(primary), 1)
        self.assertEqual(set(primary[0]), set(range(8)) - {2})
        self.assertEqual(plan["localRecovery"]["ringGap"]["added"], 5)
        alternate = dict(plan)
        with patch("guvstudio.core.runtime.tracking_plane", side_effect=AssertionError):
            replay = open_tracks(frames, alternate, opts, lambda: None, primary_recovery=True)
        self.assertEqual(alternate["cohort_numbers"], plan["cohort_numbers"])
        self.assertEqual(len(replay), 1)
        self.assertEqual(set(replay[0]), set(primary[0]))
        self.assertEqual([len(f["objects"]) for f in frames], [1, 1, 0, 1, 1, 1, 1, 1])
        self.assertEqual(alternate["open_frame_counts"][-1]["reappeared"], 1)

    def test_one_sided_local_row_is_preserved_but_cannot_be_an_anchor(self):
        frames, plan, tr, planes = setup(2)
        local = dict(tr.hits[0], x=82, recovery_evidence={"anchorFrame": 1})
        frames[1]["objects"].append(local)
        tr.hits[1] = local
        self.assertEqual(recover(frames, plan, tr, planes), 1)
        self.assertEqual(len(frames[1]["objects"]), 1)
        self.assertIs(tr.hits[1], local)
        self.assertEqual(tr.hits[2]["recovery_evidence"]["anchorFrame"], 1)
        self.assertEqual(tr.hits[2]["recovery_evidence"]["rightAnchorFrame"], 4)
        rows = [[], [], [(0, frames[2]["objects"][0])], []]
        _, alternate, owner, _ = setup(2)
        owner.hits[1] = local
        attach_bracketed(rows, [owner], alternate, "C1", lambda: None)
        self.assertEqual(set(owner.hits), {0, 1, 2, 3})
        self.assertIs(owner.hits[1], local)
        self.assertEqual(alternate["open_frame_counts"][-1]["reappeared"], 0)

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
