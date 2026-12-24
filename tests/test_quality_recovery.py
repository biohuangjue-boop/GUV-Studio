"""Synthetic tracks with known endpoints. No user images, no fabricated gap values."""

import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from guvstudio.selection import quality
from guvstudio.selection.best_tracks import rank
from guvstudio.selection.track_control import bracket_enabled, relink_level, relink_settings
from guvstudio.tracking.track_gap_lap import reconcile
from guvstudio.tracking.track_relink import _descriptor, resolve


def episode(level, gap=5, offset=2, conflict=False, size=16, weak=False):
    stop = 3 + gap
    n = stop + 3
    planes = np.zeros((n, 144, 192), dtype=np.uint16)

    def fragment(number, frames, x, r=16):
        hits = {}
        for t in frames:
            if not (weak and number == 2):
                cv2.circle(planes[t], (x, 72), r, 2000, 2)
            hits[t] = dict(x=x, y=72, r=r, d=2*r, _review_index=0, open_status="new" if not hits else "linked")
        return SimpleNamespace(number=number, hits=hits, tentative=False, possible=set())

    tracks = [fragment(1, range(3), 80), fragment(2, range(stop, n), 80 + offset, size)]
    if conflict:
        tracks.append(fragment(3, range(3, stop), 81))
    plan = dict(
        times=list(range(n)), size=976, relinkVersion=4, relinkSettings=relink_settings(level),
        open_frame_counts=[dict(new=1, reappeared=0, provisional=0) for _ in range(n)], open_events=[]
    )
    remaining = reconcile(
        [], plan, tracks, np.zeros((n, 2)), "C1", lambda: None,
        sample=lambda t, x, y, r: _descriptor(planes[t], x, y, r),
    )
    return remaining, plan["relinkAudit"]


class RecoveryTests(unittest.TestCase):
    def test_levels_increase_and_roundtrip(self):
        last = relink_settings(1)
        for n in range(13):
            p = relink_settings(n)
            self.assertEqual(relink_level(p), n)
            self.assertEqual(bracket_enabled(p), n >= 10)
            if n > 1:
                for k in ("max_gap", "max_shift", "max_size_change"):
                    self.assertGreaterEqual(p[k], last[k])
                self.assertLessEqual(p["min_similarity"], last["min_similarity"])
                self.assertNotEqual(p, last)
            last = p
        for n in (-1, 13, "11", None, 1.5, True):
            with self.assertRaises(ValueError):
                relink_settings(n)

    def test_real_descriptors_long_gaps(self):
        for gap in (3, 4, 6, 7, 12, 13):
            _, audit = episode(10, gap)
            for level, maximum in ((5, 2), (10, 3), (11, 6), (12, 12)):
                with self.subTest(gap=gap, level=level):
                    expected = gap <= maximum
                    tracks, status = episode(level, gap)
                    self.assertEqual(resolve(audit, relink_settings(level)), {2: 1} if expected else {})
                    self.assertEqual(len(tracks), 1 if expected else 2)
                    self.assertEqual(status["accepted"], int(expected))
                    self.assertEqual(sum(len(t.hits) for t in tracks), 6)
                    self.assertEqual(tracks[0].number, 1)
                    if expected:
                        self.assertEqual(set(tracks[0].hits), {0, 1, 2, 3+gap, 4+gap, 5+gap})
                        self.assertEqual(tracks[0].hits[3+gap]["original_open_number"], 2)

    def test_larger_displacement_and_veto(self):
        self.assertEqual(len(episode(10, 2, offset=15)[0]), 2)
        self.assertEqual(len(episode(11, 2, offset=15)[0]), 1)
        self.assertEqual(len(episode(11, 2, offset=18)[0]), 2)
        self.assertEqual(len(episode(12, 2, offset=18)[0]), 1)
        self.assertEqual(len(episode(12, 2, offset=21)[0]), 2)
        self.assertEqual(len(episode(12, 5, weak=True)[0]), 2)
        self.assertEqual(len(episode(12, 5, size=8)[0]), 2)
        _, audit = episode(12, 5, conflict=True)
        pair = next(p for p in audit["proposals"] if p["old"] == 1 and p["fragment"] == 2)
        self.assertFalse(pair["accepted"])
        self.assertEqual(pair["blocked"], "neighbor_conflict")


def sample_field():
    def obj(n, edge, gap, measured):
        o = [None] * 25
        o[0], o[1], o[2], o[23] = "01_00_G%02d" % n, n * 50, 100, 30
        o[24] = dict(keep=True, edgeCoverage=edge, gapFraction=gap, reasons=[])
        if measured:
            o[19], o[20] = 700, 30
        return o

    return dict(
        smartSizeRange=[0, 0], spatialUnit="px", key="01_00",
        frames=[dict(sourceFrame=t, objects=[obj(1, .70, .18, t <= 3)] + ([obj(2, 1, 0, True)] if t <= 4 else []))
                for t in range(1, 7)],
    )


class QualityTests(unittest.TestCase):
    def test_weights_modify_order_and_gates_never_fill(self):
        f = sample_field()
        def choose(**overrides):
            return rank(f, top_n=1, clear_only=False, quality=dict(quality.DEFAULT, **overrides))
        default = rank(f, top_n=1, clear_only=False)
        self.assertEqual(default, choose())
        self.assertEqual(default["selected"], [1])
        self.assertEqual(default["rows"][0]["score"], 874)
        self.assertEqual(choose(tracking=25, edge=65, measurement=10)["selected"], [2])
        self.assertEqual(choose(tracking=0, edge=0, measurement=100)["selected"], [2])
        self.assertEqual(choose(minimumMeasured=51)["selected"], [2])
        self.assertEqual(choose(minimumCoverage=67)["selected"], [1])
        empty = choose(minimumCoverage=67, minimumMeasured=51)
        self.assertFalse(empty["selected"])
        self.assertEqual(empty["minimumFrames"], 5)
        self.assertEqual([r["reason"] for r in empty["rows"]], ["measurement", "short"])
        self.assertFalse(any(empty["kept"]))
        for obs in f["frames"]:
            obs["objects"][0][5] = 65000
        self.assertEqual(rank(f, top_n=1, clear_only=False), default)

    def test_profile_validation(self):
        for item in (False, "80", -1, 101, 3.6, None):
            with self.assertRaises(ValueError):
                quality.normalize(dict(quality.DEFAULT, tracking=item))
        for p in ({}, dict(quality.DEFAULT, tracking=0, measurement=0, edge=0), dict(quality.DEFAULT, unknown=1)):
            with self.assertRaises(ValueError):
                quality.normalize(p)
