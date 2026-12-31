"""Local detection comparison and private real-image benchmark guardrails."""

import json
import tempfile
import unittest
from pathlib import Path

from guvstudio.review.window import WindowPreview, window_indices
from tools import realbench


class ReviewComparison(unittest.TestCase):
    def test_window_respects_saved_order_and_start(self):
        times = [6, 7, 9, 13, 16, 18]
        self.assertEqual(window_indices(times, 6, None), [0, 1, 2])
        self.assertEqual(window_indices(times, 9, None), [1, 2, 3])
        self.assertEqual(window_indices(times, 18, 16), [4, 5])
        self.assertEqual(window_indices(times, 16, 16), [4, 5])
        self.assertEqual(window_indices([19], 19, 19), [0])
        with self.assertRaises(ValueError):
            window_indices(times, 7, 9)

    def test_cancel_only_the_matching_project_and_window(self):
        import threading

        window = WindowPreview()
        token = "an-active-preview-12"
        window.abort = threading.Event()
        window.progress_key = ("one", token)
        window.progress_data = dict(completed=1, total=3, message="校准")
        request = dict(previewId=token, cancel=False)
        status = window.status("one", request)
        self.assertEqual(status, dict(active=True, completed=1, total=3, message="校准"))
        stop = dict(request, cancel=True)
        self.assertFalse(window.status("another", stop)["active"])
        self.assertFalse(window.status("one", dict(stop, previewId="an-earlier-preview"))["active"])
        self.assertFalse(window.abort.is_set())
        self.assertFalse(window.status("one", stop)["active"])
        self.assertTrue(window.abort.is_set())

    def test_unknown_or_invalid_status_requests_have_no_effect(self):
        window = WindowPreview()
        request = dict(previewId="still-waiting-123", cancel=True)
        for payload in (None, {}, dict(request, cancel=1), dict(request, previewId=""), dict(request, x=1)):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                window.status("one", payload)
        self.assertEqual(window.status("one", request), {"active": False})

    def test_duplicate_button_click_does_not_advance_accepted_project(self):
        window = WindowPreview()
        with self.assertRaises(ValueError):
            window.read(Path("unused"), dict(compare=1))
        with self.assertRaises(ValueError):
            window.read(Path("unused"), dict(compare=True, previewId="bad"))
        self.assertFalse(window.cache)
        self.assertIsNone(window.progress_key)


class RealBenchChecks(unittest.TestCase):
    def test_internal_gaps_only_and_no_fake_tracking_for_single_frame(self):
        obs = {1: [(1, True), (3, True), (6, False)], 2: [(4, True)],
               3: [(i, i != 3) for i in range(1, 7)], 4: [(i, True) for i in range(1, 7)]}
        self.assertEqual(realbench.gap_summary(obs, 6),
                         dict(gaps=2, continuous=1, missing=3, full=2, full_measured=1))
        self.assertTrue(all(x is None for x in realbench.gap_summary({1: [(1, True)]}, 1).values()))

    def test_cases_are_selected_by_key_and_tier(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rows = [dict(id=str(n), tier=t) for n, t in enumerate(("快测", "完整", "整幅"))]
            manifest = root / "cases.json"
            def save(cases):
                manifest.write_text(json.dumps(dict(schema="guv-realbench-1", cases=cases)), "utf8")

            save(rows)
            self.assertEqual(realbench.select(root, "challenge", []), rows[:2])
            self.assertEqual(realbench.select(root, "quick", ["2"]), rows[2:])
            with self.assertRaises(ValueError):
                realbench.select(root, "whole", ["missing"])
            save(rows + rows)
            with self.assertRaises(ValueError):
                realbench.select(root, "all", [])

    def test_changed_inputs_and_parameters_are_never_compared(self):
        row = dict.fromkeys(realbench.NAMES, 1)
        row.update(id="F", title="sample", gaps=None, observation_digest="saved")
        reference = dict(manifest="1", settings={"gap": 12}, inputs={"F": "pixels"}, rows=[row])
        run = dict(reference, rows=[dict(row, measured=4, observation_digest="updated")])
        comparison = realbench.compare_reference(run, reference)[0]
        self.assertEqual(comparison["measured"], 3)
        self.assertIsNone(comparison["gaps"])
        self.assertFalse(comparison["matching"])
        self.assertTrue(realbench.compare_reference(reference, reference)[0]["matching"])
        for field, value in (("manifest", "2"), ("settings", {"gap": 6}), ("inputs", {"F": "new"})):
            self.assertEqual(realbench.compare_reference(dict(run, **{field: value}), reference), [])

    def test_wrong_file_digest_rejected_before_intake(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            image = root / "case.ome.tif"
            image.write_bytes(b"wrong-copy")
            with self.assertRaisesRegex(ValueError, "校验值"):
                realbench.verified_source(root, dict(path=image.name, sha256="0" * 64))
