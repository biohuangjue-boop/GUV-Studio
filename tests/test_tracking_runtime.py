"""Scheduling, memory and exact motion reuse regression checks."""

import os
import sys
import tempfile
import time
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["OPENBLAS_NUM_THREADS"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np

import analysis
from guvstudio.core import runtime as rt
from guvstudio.tracking import assignment as tracking
from guvstudio.tracking import motion_samples, open_tracking


def noop():
    pass


class QueueTests(unittest.TestCase):
    def test_pressure_retries_only_failed_frames_in_order(self):
        calls = Counter()

        def work(i):
            calls[i] += 1
            if i in (0, 2) and calls[i] == 1:
                raise MemoryError()
            if i == 1:
                time.sleep(0.005)
            return i * 2

        with (
            patch.object(rt, "available_memory", return_value=2**33),
            ThreadPoolExecutor(max_workers=3) as pool,
        ):
            values = list(rt.ordered_frames(pool, 3, work, ((i, (i,)) for i in range(7)), noop))
        self.assertEqual(values, [(i, 2 * i) for i in range(7)])
        self.assertEqual(calls, Counter([*range(7), 0, 2]))
        calls.clear()
        with ThreadPoolExecutor(max_workers=3) as pool:
            values = list(rt.completed_jobs(pool, 3, work, ((i, (i,), {}) for i in range(7)), noop))
        self.assertEqual(sorted(values), [(i, 2 * i) for i in range(7)])
        self.assertEqual(calls, Counter([*range(7), 0, 2]))

    def test_persistent_memory_error_is_not_silently_dropped(self):
        for ordered in (True, False):
            attempts = []

            def work(i):
                attempts.append(i)
                raise MemoryError("persistent")

            with (
                patch.object(rt, "available_memory", return_value=None),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                jobs = (
                    rt.ordered_frames(pool, 2, work, [(5, (5,))], noop)
                    if ordered
                    else rt.completed_jobs(pool, 2, work, [(5, (5,), {})], noop)
                )
                with self.assertRaisesRegex(MemoryError, "persistent"):
                    list(jobs)
            self.assertEqual(attempts, [5, 5])

    def test_low_memory_throttles_before_another_submission(self):
        with (
            patch.object(rt, "available_memory", side_effect=[2**32, 0]),
            ThreadPoolExecutor(max_workers=3) as pool,
        ):
            seen = []

            def jobs():
                for i in range(7):
                    seen.append(i)
                    yield i, (i,)

            values = rt.ordered_frames(pool, 3, str, jobs(), noop)
            self.assertEqual(next(values), (0, "0"))
            self.assertEqual(seen, [0, 1])
            self.assertEqual(list(values), [(i, str(i)) for i in range(1, 7)])
        with patch("guvstudio.core.runtime.available_memory", return_value=1200 * 1024**2):
            self.assertEqual(
                1, analysis.analysis_pool_size(10, [dict(width=2048, height=1536, times=range(151))])
            )

    def test_cancel_is_bounded_and_does_not_consume_new_frames(self):
        submitted = []

        def jobs():
            for i in range(100):
                submitted.append(i)
                yield i, (i,), {}

        def cancel():
            if len(submitted) >= 3:
                raise analysis.Cancelled("stop")

        with ThreadPoolExecutor(max_workers=2) as pool:
            with self.assertRaises(analysis.Cancelled):
                list(rt.completed_jobs(pool, 3, str, jobs(), cancel))
        self.assertEqual(submitted, [0, 1, 2])

    def test_plane_cache_copies_small_views_and_caps_bytes(self):
        cache = rt.TrackingImages(16)
        backing = np.zeros((256, 256), np.uint8)
        raw = cache.get("x", lambda: backing[:4, :4])
        self.assertIsNone(raw.base)
        self.assertIs(raw, cache.get("x", lambda: None))
        self.assertIsNone(cache.get("missing", lambda: None))
        cache.get("y", lambda: backing)
        self.assertEqual((cache.remaining, cache.loads, cache.hits), (0, 3, 1))
        self.assertEqual(set(cache.values), {"x"})

    def test_low_priority_channel_does_not_displace_locator(self):
        cache = rt.TrackingImages(64, locator=0, frames=3)

        def read():
            return np.ones((4, 4), np.uint8)

        for c in (1, 0):
            for frame in range(3):
                cache.get((frame, c), read)
        self.assertEqual(set(cache.values), {(0, 1), (0, 0), (1, 0), (2, 0)})
        self.assertEqual(cache.peak, 64)
        with patch.object(rt, "available_memory", return_value=6 * 1024**3):
            cache = rt.TrackingImages()
            self.assertEqual(cache.remaining, 1024**3)
            for i in range(16):
                cache.get(i, read)
        with patch.object(rt, "available_memory", return_value=512 * 1024**2):
            self.assertEqual(cache.get(0, read).sum(), 16)
            self.assertFalse(cache.values)
            self.assertEqual(cache.remaining, 0)

    def test_decoded_plane_spill_preserves_pixels_and_closes_on_cancel(self):
        with (
            tempfile.TemporaryDirectory() as scratch,
            patch(
                "guvstudio.core.temporary_planes.shutil.disk_usage",
                return_value=SimpleNamespace(free=10 * 1024**3),
            ),
        ):
            frames = [np.arange(192, dtype=np.uint16).reshape(8, 8, 3)[:, :, i] for i in (1, 2)]
            cache = rt.TrackingImages(0, locator=0, frames=2, temporary=scratch)
            try:
                for i, frame in enumerate(frames):
                    cache.get((i, 0), lambda: frame)
                for i, frame in enumerate(frames):
                    value = cache.get((i, 0), lambda: self.fail("unexpected decode"))
                    self.assertEqual(value.dtype, frame.dtype)
                    np.testing.assert_array_equal(value, frame)
                self.assertEqual((cache.loads, cache.hits, cache.temporary.hits), (2, 2, 2))
                self.assertEqual(cache.temporary.used, sum(x.nbytes for x in frames))
                self.assertEqual(cache.used, 0)
                raise analysis.Cancelled("test")
            except analysis.Cancelled:
                pass
            finally:
                cache.close()
            self.assertFalse(list(Path(scratch).iterdir()))

    def test_spill_skips_low_disk_space_and_recovers_damaged_data(self):
        with tempfile.TemporaryDirectory() as scratch:
            frame = np.arange(81, dtype=np.uint8).reshape(9, 9)
            for free in [0, 10 * 1024**3]:
                cache = rt.TrackingImages(0, locator=0, frames=2, temporary=scratch)
                with patch(
                    "guvstudio.core.temporary_planes.shutil.disk_usage",
                    return_value=SimpleNamespace(free=free),
                ):
                    try:
                        cache.get((1, 0), lambda: frame)
                        if free:
                            file = cache.temporary.file
                            file.seek(0)
                            file.write(b"bad")
                        else:
                            self.assertIsNone(cache.temporary.file)
                        restored = cache.get((1, 0), lambda: frame)
                        np.testing.assert_array_equal(restored, frame)
                        self.assertEqual((cache.loads, cache.hits), (2, 0))
                        self.assertTrue(cache.temporary.disabled)
                    finally:
                        cache.close()
                self.assertFalse(list(Path(scratch).iterdir()))

    def test_in_memory_hits_and_live_preview_never_create_temp_planes(self):
        with tempfile.TemporaryDirectory() as scratch:
            cache = rt.TrackingImages(128, locator=0, frames=4, temporary=scratch)
            raw = np.ones((8, 8), np.uint8)
            cache.get((0, 0), lambda: raw)
            self.assertIs(cache.get((0, 0), lambda: None), raw)
            self.assertIsNone(cache.temporary.file)
            self.assertIsNone(rt.TrackingImages(0, locator=0, frames=1, temporary=scratch).temporary)
            self.assertIsNone(rt.TrackingImages(0, locator=0, frames=30).temporary)
            cache.close()
            self.assertFalse(list(Path(scratch).iterdir()))

    def test_sparse_motion_matches_independent_directions_across_gap(self):
        rng = np.random.default_rng(42)
        first = rng.integers(0, 255, (488, 488), dtype=np.uint8)
        second = np.roll(first, (3, 1), (0, 1))
        objs = [dict(x=234.3, y=221.75, r=18.45), dict(x=501.0, y=638.0, r=50)]
        frames = [dict(reg=first, objects=objs), dict(reg=None, objects=[]), dict(reg=second, objects=objs)]
        plan = dict(times=[1, 2, 3])
        with ThreadPoolExecutor(max_workers=2) as pool:
            motion_samples.prepare(frames, plan, pool, 2, noop)
        self.assertEqual(set(plan["_motion_cache"]), {(0, 2)})
        shift, pred1, pred2 = plan["_motion_cache"][0, 2]
        direct, forward, backward = open_tracking._motion(first, second)
        np.testing.assert_array_equal(shift, direct)
        for pred, flow, dtype in [(pred1, forward, float), (pred2, backward, np.float32)]:
            pts = motion_samples._geometry(frames[0], dtype)
            exact = tracking.predict(flow, pts[:, :2], pts[:, 2])
            for a, b in zip(pred, exact, strict=True):
                np.testing.assert_array_equal(a, b)

    def test_stage_log_uses_nonoverlapping_intervals(self):
        timer = rt.StageLog("A", clock=iter([1, 3, 6, 9]).__next__)
        timer.begin("B", "f")
        timer.begin("A", "f")
        timer.begin(None)
        self.assertEqual(timer.records, [("", "A", 2), ("f", "B", 3), ("f", "A", 3)])


if __name__ == "__main__":
    unittest.main()
