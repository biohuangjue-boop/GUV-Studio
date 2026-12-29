"""Blind geometry tests. No protocol data, saved ranking or identity labels as ground truth."""

import math
import unittest

import numpy as np

from guvstudio.tracking.motion_review import (
    Observation,
    Parameters,
    associate,
    find_splits,
    observations,
    reverse_disagreements,
    rim_gap,
)


def obj(t, name, x, y, d=40):
    return Observation(t, name, x, y, d, math.pi * d * d / 4)


def case(*, kind="divide", offset=0, gap=0, speed=1.0, change=False):
    frames = {}
    for t in range(1, 17):
        n = t + offset
        x, y = 100 + speed * 25 * math.sin(0.7 * t), 80 + speed * 2 * t
        p = [obj(n, str(i), x + 92 * i + 0.2 * t, y + 112 + i, 25 + i) for i in range(4)]
        x += 2.1 * t
        if kind == "cross":
            # A merged projection is followed by the reappearance of the original pair.
            if t in (6, 7, 8):
                p.append(obj(n, "merged", x, y, 41))
            else:
                dx = min(30, 17 + abs(t - 7) * 1.7)
                p.extend([obj(n, "a", x - dx, y, 28), obj(n, "b", x + dx, y, 28)])
        elif t < 9 - gap:
            p.append(obj(n, "parent", x, y))
        elif t >= 9:
            d = (t - 9) * 0.6
            if kind in ("divide", "short", "terminal") and (kind != "short" or t < 11):
                p += [
                    obj(n, "changed" if change else "parent", x - 16 - d, y, 28),
                    obj(n, "new", x + 16 + d, y, 28),
                ]
            elif kind == "neighbor":
                p += [obj(n, "parent", x, y), obj(n, "new", x + 36, y, 23)]
            elif kind != "gone":
                p.append(obj(n, "different", x, y))
        if kind == "terminal" and t > 10:
            break
        frames[n] = p[::-1] if t % 2 else p
    return frames


class MotionPreview(unittest.TestCase):
    def test_shared_shift_and_residual_velocity_are_distinct(self):
        frames = case(kind="single", speed=1.2)
        driven = associate(frames)
        still = associate(frames, moving=False)
        self.assertEqual(len(driven.tracks), 5)
        self.assertGreater(len(still.tracks), len(driven.tracks))
        self.assertEqual(len(driven.edges), 5 * 15)
        self.assertGreaterEqual(sum(bool(x) for x in driven.support.values()), 14)
        self.assertFalse(find_splits(driven))
        self.assertTrue(all(len(t) == 16 for t in driven.tracks.values()))

    def test_children_keep_or_replace_the_parent_id_after_a_gap(self):
        for change in (True, False):
            for gap in (0, 1, 2):
                with self.subTest(change=change, gap=gap):
                    events = find_splits(associate(case(offset=60, gap=gap, change=change)))
                    self.assertEqual(len(events), 1)
                    event = events[0]
                    self.assertEqual((event.last_single, event.first_pair), (68 - gap, 69))
                    self.assertIsNone(event.gap_frame)
                    self.assertAlmostEqual(event.area_ratio, 0.98, places=2)
                    self.assertEqual(event.status, "仅几何候选")

    def test_neighbor_contact_relabel_vanishing_and_insufficient_support(self):
        for kind in ("cross", "short", "neighbor", "single", "gone", "terminal"):
            with self.subTest(kind=kind):
                self.assertEqual(find_splits(associate(case(kind=kind))), [])
        self.assertFalse(find_splits(associate(case(gap=3))))
        self.assertFalse(find_splits(associate({})))
        self.assertFalse(find_splits(associate({8: []})))
        with self.assertRaises(ValueError):
            Parameters(after=1)

    def test_time_order_gaps_and_absent_sizes(self):
        raw = ["01_00_G11", 66, 77] + [None] * 21
        raw[23] = 44
        field = dict(pixelScale=0.5, frames=[dict(sourceFrame=4, objects=[raw])])
        self.assertEqual(observations(field), {4: []})
        raw[19], raw[20] = 100.0, 10.0
        row = observations(field)[4][0]
        self.assertEqual((row.diameter, row.area), (20.0, 400.0))
        self.assertEqual(raw[23], 44)
        with self.assertRaises(ValueError):
            associate({4: [row], 3: []})

    def test_distinct_rims_require_two_consecutive_images(self):
        a, b = obj(3, "a", 50, 60, 34), obj(3, "b", 92, 60, 34)
        y, x = np.indices((140, 140))
        image = sum(np.exp(-0.5 * ((np.hypot(x - o.x, y - o.y) - 17) / 1.2) ** 2) for o in (a, b))
        self.assertIsNotNone(rim_gap(image, a, b))
        self.assertIsNone(rim_gap(np.zeros_like(image), a, b))
        self.assertIsNone(rim_gap(np.exp(-0.5 * ((x - 71) / 1.4) ** 2), a, b))
        motion = associate(case())

        def read(t):
            rows = [row for key, row in motion.by_frame[t] if row.y < 180]
            yy, xx = np.indices((180, 230))
            return sum(
                np.exp(-0.5 * ((np.hypot(xx - row.x, yy - row.y) - row.diameter / 2) / 0.8) ** 2)
                for row in rows
            )

        isolated = find_splits(motion, read_membrane=lambda n: read(n) if n == 11 else None)[0]
        self.assertIsNone(isolated.gap_frame)
        proven = find_splits(motion, read_membrane=lambda n: read(n) if n >= 11 else None)[0]
        self.assertEqual(proven.gap_frame, 11)

    def test_competing_assignments_are_explicit(self):
        frames = {1: [obj(1, "a", 20, 40), obj(1, "b", 40, 40)], 2: [obj(2, "c", 30, 40)]}
        motion = associate(frames)
        self.assertTrue(motion.ambiguous)
        self.assertEqual(len(motion.edges), 1)
        self.assertEqual(len(motion.by_frame[2]), 1)
        self.assertFalse(find_splits(motion))

    def test_two_independent_drifters_and_an_interruption(self):
        rows = {t: [obj(t, "a", 18 * t, 80), obj(t, "b", 700 - 16 * t, 162)] for t in range(1, 22)}
        for t in (11, 12):
            rows[t] = rows[t][1:]
        m = associate(rows)
        self.assertFalse(any(m.support.values()))
        self.assertEqual(len(m.tracks), 2)
        self.assertEqual(m.edges[1, 13], (10, 0))
        self.assertNotIn(11, m.tracks[1])
        self.assertEqual(len(m.tracks[2]), 21)
        self.assertFalse(find_splits(m))

    def test_contact_keeps_identity_uncertainty_and_rejoins_do_not_count(self):
        # Identical silhouettes may pass or turn back. A unique minimum-cost
        # assignment alone is not enough to disambiguate an overlap.
        m = associate({t: [obj(t, "a", 10 * t, 30), obj(t, "b", 150 - 10 * t, 30)] for t in range(1, 16)})
        self.assertTrue({(1, 7), (2, 7), (1, 8), (2, 8)} <= m.contacts)
        self.assertFalse(find_splits(m))
        self.assertEqual(len(m.tracks), 2)
        frames = case()
        large = case(kind="single")
        for t in range(12, 17):
            frames[t] = large[t]
        self.assertFalse(find_splits(associate(frames)))

    def test_missing_measurements_and_bad_coordinates_are_not_invented(self):
        with self.assertRaises(ValueError):
            associate({3: [obj(4, "a", 2, 3)]})
        for d in (float("nan"), 0, -10, float("inf")):
            with self.assertRaises(ValueError):
                obj(1, "bad", 300, 15, d)
        with self.assertRaises(ValueError):
            observations(dict(pixelScale=0, frames=[]))
        self.assertFalse(find_splits(associate({1: [], 3: [], 4: []})))

    def test_new_neighbor_despite_moderate_diameter_noise(self):
        frames = case(kind="neighbor")
        for t in range(9, 17):
            frames[t] = [obj(t, r.label, r.x, r.y, 37.8) if r.label == "parent" else r for r in frames[t]]
        self.assertFalse(find_splits(associate(frames)))

    def test_curved_single_track_and_multi_frame_merge(self):
        bend = {}
        merged = {}
        for t in range(1, 21):
            x, y = 180 + 120 * math.cos(0.12 * t), 200 + 120 * math.sin(0.12 * t)
            pair = [obj(t, "left", x - 16, y, 28), obj(t, "right", x + 16, y, 28)]
            parent = [obj(t, "single", x, y)]
            bend[t] = parent if t < 9 else ([] if t < 11 else pair)
            merged[t] = parent if 6 <= t < 11 else pair
        candidates = find_splits(associate(bend))
        self.assertEqual([(c.last_single, c.first_pair) for c in candidates], [(8, 11)])
        self.assertFalse(find_splits(associate(merged)))

    def test_reverse_check_calls_out_ambiguous_encounters_without_relabelling(self):
        frames = case(kind="cross")
        m = associate(frames)
        before = dict(m.edges)
        flags = reverse_disagreements(frames, m)
        self.assertTrue(flags)
        self.assertTrue(all(m.tracks[k][n].y < 180 for k, n in flags))
        self.assertEqual(before, m.edges)
        stable = case(kind="single")
        self.assertEqual(reverse_disagreements(stable, associate(stable)), set())
        self.assertEqual(reverse_disagreements({}, associate({})), set())

    def test_near_stop_before_a_bend_with_two_missing_frames(self):
        # A symmetric turning point has near-zero average velocity. The
        # individual steps still show a consistent change of direction.
        frames = {}
        for t in range(1, 18):
            u = t - 6
            x, y = 100 + 0.98 * u * u, 160 - 1.35 * u + 0.69 * u * u
            if t < 9:
                frames[t] = [obj(t, "parent", x, y, 62)]
            elif t < 11:
                frames[t] = []
            else:
                frames[t] = [obj(t, "a", x - 23, y, 43), obj(t, "b", x + 23, y, 43)]
        events = find_splits(associate(frames))
        self.assertEqual([e.first_pair for e in events], [11])
        self.assertLess(events[0].centroid_error, 0.21)

    def test_identity_and_rim_evidence_are_independent(self):
        from dataclasses import replace

        rows = case()
        rows[10] = [replace(r, uncertain=True) if r.label == "new" else r for r in rows[10]]
        (event,) = find_splits(associate(rows))
        self.assertTrue(event.provisional)
        self.assertEqual(event.status, "仅几何候选")
        with self.assertRaises(ValueError):
            Parameters(max_area_ratio=float("inf"))
        with self.assertRaises(ValueError):
            Parameters(max_centroid_error="high")
