"""Exercise the actual motion checkboxes, handoff and per-project state."""

import json
import os
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from test_unified_workspace import at, button, select

from guvstudio.desktop.window import App
from guvstudio.desktop.words import tr
from guvstudio.review.plan import PARAMETERS


class MotionDesktop(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=temp.name))
        self.enterContext(patch("guvstudio.desktop.words._active", "zh"))
        self.errors = []
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda *exc: self.errors.append(exc)
        self.app = App(self.root)
        self.addCleanup(self.app.close)
        self.app.directory.set(temp.name)
        raw = self.folder / "synthetic.png"
        Image.new("L", (140, 100)).save(raw)
        self.app.add([raw])
        self.panel = self.app.simple
        self.warning = self.enterContext(patch("tkinter.messagebox.showwarning"))
        self.root.update_idletasks()

    def tearDown(self):
        self.root.update_idletasks()
        self.warning.assert_not_called()
        self.assertEqual(self.errors, [])

    def advanced(self):
        self.panel.advanced_button.invoke()
        dialog = self.app.advanced_settings
        dialog.withdraw()
        self.assertEqual(str(dialog.motion.master), dialog.tabs.tabs()[2])
        return dialog

    def test_independent_flags_in_main_and_advanced_dialog(self):
        p = self.panel
        self.assertEqual(p.run_settings().strategy, {})
        p.motion.buttons["drift_tracking"].invoke()
        self.assertEqual(p.run_settings().strategy, {"drift_tracking": True})
        win = self.advanced()
        self.assertTrue(win.motion.variables["drift_tracking"].get())
        win.motion.buttons["split_detection"].invoke()
        button(win, "取消").invoke()
        self.assertEqual(p.run_settings().strategy, {"drift_tracking": True})
        win = self.advanced()
        win.motion.buttons["drift_tracking"].invoke()
        win.motion.buttons["split_detection"].invoke()
        button(win, "仅保存设置").invoke()
        self.assertEqual(p.run_settings().strategy, {"split_detection": True})
        self.assertFalse(p.motion.variables["drift_tracking"].get())
        self.assertTrue(p.motion.variables["split_detection"].get())
        p.motion.buttons["drift_tracking"].invoke()
        self.assertEqual(p.run_settings().strategy, {"drift_tracking": True, "split_detection": True})
        win = self.advanced()
        button(win, "恢复默认").invoke()
        button(win, "仅保存设置").invoke()
        self.assertEqual(p.run_settings().strategy, {})
        self.assertFalse(any(v.get() for v in p.motion.variables.values()))

    def test_trial_query_full_run_and_old_project_restore(self):
        p = self.panel
        original = p.run_settings()
        p.motion.buttons["drift_tracking"].invoke()
        with (
            patch.object(self.app, "spawn") as start,
            patch("guvstudio.desktop.workspace.run_snapshot") as run,
        ):
            win = self.advanced()
            win.motion.buttons["split_detection"].invoke()
            button(win, "试跑").invoke()
            self.assertEqual(start.call_args.args[0], "simple_trial")
            start.call_args.args[1]()
            trial = run.call_args.args[0]
            self.assertEqual(run.call_args.kwargs["count"], 3)
            query = trial.query({"key": "01_00", "spatialUnit": "px"}, 1, 2, 3)
            self.assertEqual(json.loads(query["strategy"]), {"drift_tracking": True, "split_detection": True})
            # A browser draft can change either flag without discarding the other settings.
            draft = trial.with_web_draft({"strategy": {"split_detection": True}})
            p.restore_analysis(draft)
            self.assertFalse(p.motion.variables["drift_tracking"].get())
            self.assertTrue(p.motion.variables["split_detection"].get())
            p.launch(False)
            self.assertEqual(start.call_args.args[0], "simple_full")
            start.call_args.args[1]()
            self.assertEqual(run.call_args.args[0].payload()["strategy"], {"split_detection": True})
            p.restore_analysis(original)
            self.assertFalse(any(v.get() for v in p.motion.variables.values()))
            self.assertEqual(p.run_settings(), original)

    def test_evidence_requirements_are_explained_without_changing_the_trial(self):
        p = self.panel
        p.trial_box.invoke()
        p.motion.buttons["drift_tracking"].invoke()
        self.assertIn("至少需 4 帧", p.run_note.get())
        p.motion.buttons["split_detection"].invoke()
        self.assertIn("至少需 6 帧", p.run_note.get())
        self.assertEqual(p.trial_count.get(), "3")
        p.trial_count.set("5")
        self.assertNotIn("至少需 4 帧", p.run_note.get())
        self.assertIn("至少需 6 帧", p.run_note.get())
        p.trial_count.set("6")
        self.assertNotIn("至少需", p.run_note.get())
        win = self.advanced()
        select(at(win, 0, 0), tuple(p.scope_modes).index("forward"))
        note = win.motion.master.grid_slaves(row=8)[0]
        self.assertIn("起始编号", note.cget("text"))
        button(win, "仅保存设置").invoke()
        self.assertIn("起始编号", p.run_note.get())
        select(p.scope_box, tuple(p.scope_modes).index("reference"))
        self.assertNotIn("起始编号", p.run_note.get())
        self.assertEqual(p.trial_count.get(), "6")
        p.remember_full_run(self.folder / "prior")
        p.trial_box.invoke()
        p.trial_count.set("3")
        self.assertEqual(p.run_button["text"], "开始试跑")
        self.assertIn("至少需 6 帧", p.run_note.get())
        p.trial_box.invoke()
        self.assertEqual(p.run_button["text"], "继续复核")
        self.assertNotIn("至少需", p.run_note.get())

    def test_project_isolation_language_and_reuse_labels(self):
        p = self.panel
        p.remember_full_run(self.folder / "prior")
        p.sync_controls()
        self.assertEqual(p.run_button["text"], "继续复核")
        p.motion.buttons["split_detection"].invoke()
        self.assertEqual(p.run_button["text"], "更新分裂候选")
        self.assertIn("分裂检测", p.run_note.get())
        self.assertIn("不能据此确认", p.motion.buttons["split_detection"].guv_help())
        win = self.advanced()
        win.motion.buttons["drift_tracking"].invoke()
        button(win, "更新追踪")
        button(win, "仅保存设置").invoke()
        snapshot = p.run_settings()
        self.assertEqual(p.run_button["text"], "更新追踪")
        p.language_button.invoke()
        self.assertEqual(p.motion.buttons["drift_tracking"]["text"], "Drift tracking")
        self.assertEqual(p.motion.buttons["split_detection"]["text"], "Split detection")
        self.assertIn("cannot establish", p.motion.buttons["split_detection"].guv_help())
        self.assertNotRegex(p.note_label["text"], r"[\u3400-\u9fff]")
        self.assertNotRegex(tr("已同步试跑页 · " + "、".join(PARAMETERS.values())), r"[\u3400-\u9fff]")
        self.assertEqual(tr("自动标定 · 0.2 µm/px"), "File calibration · 0.2 µm/px")
        self.assertEqual(snapshot, p.run_settings())
        p.language_button.invoke()
        second = self.app.desk.new()
        self.assertFalse(any(v.get() for v in second.simple.motion.variables.values()))
        self.app.desk.select(self.app)
        self.assertEqual(p.run_settings(), snapshot)
        p.motion.buttons["split_detection"].invoke()
        p.motion.buttons["drift_tracking"].invoke()
        self.assertEqual(p.run_button["text"], "继续复核")
