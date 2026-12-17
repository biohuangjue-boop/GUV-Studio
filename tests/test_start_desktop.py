"""Contract checks for desktop launch, cache identity and safe result sharing."""

import json
import os
import sys
import tempfile
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App, archive
from guvstudio.core.models import Cancelled, Source
from guvstudio.desktop.intake import dropped_project, inspect_inputs
from guvstudio.desktop.jobs import RunSettings, resolved_cohort, saved_settings
from guvstudio.imaging.media import read_picture
from guvstudio.imaging.sources import dataset
from guvstudio.review.session import _settings
from guvstudio.selection.track_control import relink_settings


class DesktopLaunchTests(unittest.TestCase):
    def test_settings_round_trip(self):
        cfg = RunSettings(
            inputs=(("A", Source("input", 0, 1, 0, 0.2)),),
            destination=Path("output"),
            strategy={"candidate_mode": "free_outline", "detection_policy": "quantity"},
            fit="recommended",
            cohort=resolved_cohort("since", {}, 3, [2, 1]),
            relink=relink_settings(9),
            clear=True,
            strictness="strict",
            stability="flexible",
            ranges={"µm": (2.0, 18.0)},
            top_n=70,
            regions=(1.0, 1.5, 2.0),
        )
        for n in (3, 10, None):
            raw = cfg.payload(n)
            self.assertEqual(_settings(raw), raw)
            self.assertEqual(raw["cohort"]["frames"], {"01_00": 3, "01_01": 3, "02_00": 3})
        query = cfg.query({"key": "01_00", "spatialUnit": "µm"}, 4, 10, 6)
        self.assertEqual(json.loads(query["strategy"]), cfg.strategy)
        self.assertEqual(json.loads(query["relink"]), cfg.relink)
        self.assertEqual((query["lo"], query["hi"], query["workers"], query["trialFrames"]), (2, 18, 10, 6))
        self.assertTrue(cfg.same_context(replace(cfg, top_n=65)))
        self.assertFalse(cfg.same_context(replace(cfg, destination=Path("elsewhere"))))
        self.assertFalse(
            cfg.same_context(replace(cfg, inputs=(("A", Source("input", 0, 1, 0, 0.2, locator_channel=0)),)))
        )

    def test_invalid_anchor_and_distinct_modes(self):
        for mode in ("since", "reference", "forward"):
            for value in (None, 0, -1, 1.2, True):
                with self.assertRaises(ValueError):
                    resolved_cohort(mode, {}, value, [1])
            self.assertEqual(resolved_cohort(mode, {}, 7, [1]), dict(mode=mode, frames={"01_00": 7}))
        self.assertEqual(resolved_cohort("all", {"01_00": 4}, 8, [1]), dict(mode="all", frames={}))

    def test_natural_series_and_partial_intake(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = [root / f"image{n}.png" for n in (10, 2, 1)]
            for p in files:
                Image.new("RGB", (48, 40)).save(p)
            records, errors = inspect_inputs([*files, files[0], root / "unsupported.dat"])
            self.assertEqual(len(errors), 1)
            self.assertEqual(len(records), 1)
            self.assertEqual([p.stem for p in records[0].files], ["image1", "image2", "image10"])
            self.assertEqual(records[0].count(records[0].source), 3)
            self.assertEqual(records[0].source.egfp, 1)
            with self.assertRaises(Cancelled):
                inspect_inputs(files, stopped=lambda: True)

            files[1].write_bytes(b"broken")
            records, errors = inspect_inputs(files)
            self.assertFalse(records)
            self.assertIn("image2.png", errors[0])
            self.assertIn("跳帧", errors[-1])

    def test_source_revision_reloads_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "first.png"
            Image.new("L", (48, 40), 1).save(raw)
            first = dataset(str(root))
            self.assertIs(dataset(str(root)), first)
            hits = read_picture.cache_info().hits
            self.assertEqual(int(read_picture(raw)[0, 0]), 1)
            self.assertGreater(read_picture.cache_info().hits, hits)
            old = raw.stat().st_mtime_ns
            Image.new("L", (48, 40), 7).save(raw)
            os.utime(raw, ns=(old, old + 2_000_000_000))
            self.assertIsNot(dataset(str(root)), first)
            self.assertEqual(int(read_picture(raw)[0, 0]), 7)
            second = root / "second.png"
            Image.new("L", (48, 40), 9).save(second)
            raw.unlink()
            self.assertEqual(dataset(str(root)).files, [second.resolve()])

    def test_confirmation_manifest_identity_and_project_drop(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "demo_已确认"
            (project / "data").mkdir(parents=True)
            (project / "data/study.js").touch()
            (project / "分析参数.json").write_text(
                json.dumps(dict(simple_analysis={"confirmedFrom": {"study": "demo"}}, smart_analysis={})),
                encoding="utf8",
            )
            self.assertEqual(saved_settings(project)["study"], "demo")
            self.assertEqual(dropped_project([project / "index.html"]), project)
            self.assertIsNone(dropped_project([project / "imagery"]))

    def test_cancel_archive_keeps_prior_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "a.v2"
            root.mkdir()
            (root / "large.dat").write_bytes(bytes(3 * 1024 * 1024))
            output = root.with_name(root.name + ".zip")
            output.write_bytes(b"prior")
            progress = []
            with self.assertRaises(Cancelled):
                archive(root, lambda i, n, msg: progress.append(i), lambda: bool(progress))
            self.assertEqual(output.read_bytes(), b"prior")
            self.assertFalse(list(Path(tmp).glob("*.tmp")))


@unittest.skipUnless(sys.platform in {"win32", "darwin"}, "Requires a supported desktop")
class WidgetStateTests(unittest.TestCase):
    def test_desktop_controls_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp, patch("guvstudio.desktop.window.attach"):
            root = tk.Tk()
            root.withdraw()
            app = App(root)
            errors = []
            root.report_callback_exception = lambda *err: errors.append(err)
            try:
                panel = app.simple
                prior = Path(tmp) / "old-review"
                trial = Path(tmp) / "trial"
                app.accept_project(prior, trial=False)
                app.accept_project(trial, trial=True)
                panel.sync_controls()
                self.assertEqual(panel.run_button["text"], "继续试跑复核")
                with patch.object(app, "open_simple_page") as opened:
                    panel.run_button.invoke()
                    opened.assert_called_once_with(trial, review=True)
                raw = Path(tmp) / "test.png"
                Image.new("RGB", (48, 40)).save(raw)
                app.add([raw])
                root.update_idletasks()
                self.assertIsNone(panel.detached_trial)
                panel.use_trial.set(True)
                self.assertEqual(panel.run_button["text"], "开始试跑")
                for n in ("2", "11", "x"):
                    panel.trial_count.set(n)
                    with self.assertRaises(ValueError):
                        panel.selected_count()
                panel.trial_count.set("4")
                panel.strength_value.set(10)
                self.assertEqual(panel.stability, "balanced")
                panel.admission_box.current(1)
                panel.change_admission()
                self.assertEqual(panel.relink, relink_settings(10))
                panel.detection_box.current(2)
                panel.change_detection_policy()
                self.assertFalse(panel.clear_only.get())
                panel.clear_box.invoke()
                panel.change_detection_policy()
                self.assertTrue(panel.clear_only.get())
                panel.remember_full_run(Path(app.directory.get()) / "prior")
                app.params["workers"].set("3")
                self.assertTrue(panel.can_continue_review())
                app.add([raw])
                self.assertTrue(panel.can_continue_review())
                app.set_busy("simple_full")
                self.assertEqual(panel.run_button["text"], "正在运行全段")
                self.assertTrue(panel.add_button.instate(["disabled"]))
                panel.cancel_button.invoke()
                self.assertEqual(panel.run_button["text"], "正在取消")
                self.assertTrue(app.cancelling.is_set())
                self.assertTrue(panel.cancel_button.instate(["disabled"]))
                app.receive(("error", Cancelled("stop"), ""))
                self.assertFalse(app.busy)
                self.assertTrue(panel.can_continue_review())
                Image.new("RGB", (52, 44), "red").save(raw)
                app.add([raw])
                self.assertEqual(len(app.sources), 1)
                self.assertFalse(panel.can_continue_review())
                self.assertIsNone(panel.catalog_origin)
                self.assertFalse(errors)
            finally:
                app.close()


if __name__ == "__main__":
    unittest.main()
