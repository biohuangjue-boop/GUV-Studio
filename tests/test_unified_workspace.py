"""The advanced dialog must never fork the review workflow or reset hidden user choices."""

import sys
import tempfile
import tkinter as tk
import unittest
from collections import deque
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App
from guvstudio.selection.track_control import relink_level


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def button(parent, text):
    return next(b for b in widgets(parent) if isinstance(b, ttk.Button) and b["text"] == text)


def at(dialog, tab, row):
    page = dialog.nametowidget(dialog.tabs.tabs()[tab])
    return page.grid_slaves(row=row, column=1)[0]


def select(box, i):
    box.current(i)
    box.event_generate("<<ComboboxSelected>>")


def typein(control, value):
    control.delete(0, "end")
    control.insert(0, value)


class SharedAnalysis(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *e: self.errors.append(e)
        self.app = App(self.root)
        self.panel = self.app.simple
        self.addCleanup(self.app.close)
        self.app.directory.set(self.temp.name)
        raw = Path(self.temp.name) / "data.png"
        Image.new("RGB", (92, 65)).save(raw)
        self.app.add([raw])
        self.warning = patch("guvstudio.desktop.smart_settings_ui.messagebox.showwarning").start()
        self.addCleanup(patch.stopall)
        self.root.update_idletasks()

    def tearDown(self):
        self.root.update_idletasks()
        self.assertEqual([], self.errors)

    def open(self):
        self.panel.advanced_button.invoke()
        editor = self.app.advanced_settings
        editor.withdraw()
        self.assertFalse(self.app.advanced.winfo_manager())
        self.assertTrue(self.panel.winfo_manager())
        return editor

    def test_copying_parameters_coalesces_layout_jobs(self):
        card = self.panel.settings_card
        with patch.object(card, "_layout", wraps=card._layout) as arrange:
            for _ in range(20):
                card.schedule_layout()
            self.root.update_idletasks()
            arrange.assert_called_once()
            self.assertIsNone(card._layout_job)

    def test_close_with_pending_panel_timers(self):
        # addCleanup calls app.close immediately, before these timers can fire.
        self.panel.render_job = self.panel.after(20000, self.fail)
        self.panel.elapsed_job = self.panel.after(20000, self.fail)

    def test_count_percent_score_picker_shared_trial_and_review(self):
        p = self.panel
        p.limit_enabled.set(True)
        self.root.update_idletasks()
        p.limit_value.set("12")
        select(p.rank_input.choice, 1)
        p.limit_value.set("15.5")
        first = p.run_settings(validate=True)
        self.assertEqual(first.top_n, {"mode": "percent", "value": 15.5})
        select(p.rank_input.choice, 2)
        p.limit_value.set("0")
        self.assertEqual(p.quality_limit(), {"mode": "score", "value": 0})
        select(p.rank_input.choice, 0)
        self.assertEqual(p.quality_limit(), 12)
        select(p.rank_input.choice, 1)
        self.assertEqual(p.quality_limit(), first.top_n)
        editor = self.open()
        picker = at(editor, 3, 2)
        self.assertEqual(picker.get(), first.top_n)
        select(picker.choice, 2)
        typein(picker.entry, "845")
        button(editor, "仅保存设置").invoke()
        self.warning.assert_not_called()
        after = p.run_settings(validate=True)
        self.assertEqual(after.top_n, {"mode": "score", "value": 845})
        self.assertEqual(after.update_action(first)[0], "仅更新筛选")
        self.assertEqual(after.with_web_draft({"topN": first.top_n}).top_n, first.top_n)
        self.assertEqual(after.query({"key": "01_00", "spatialUnit": "px"}, 1, 4)["topN"],
                         '{"mode":"score","value":845}')
        p.restore_analysis(first)
        self.assertEqual(p.rank_input.mode, "percent")
        self.assertEqual(p.quality_limit(), first.top_n)
        p.limit_value.set("100.1")
        with self.assertRaises(ValueError):
            p.quality_limit()
        p.limit_enabled.set(False)
        self.assertIsNone(p.quality_limit())

    def test_shared_round_trip(self):
        p = self.panel
        p.limit_enabled.set(True)
        p.limit_value.set("17")
        p.strength_value.set(7)
        self.app.desk.worker_box.set("16")
        editor = self.open()
        self.assertEqual(at(editor, 2, 6).get(), "7")
        self.assertEqual(at(editor, 3, 2).entry.get(), "17")
        self.assertEqual(tuple(at(editor, 0, 0)["values"]), tuple(p.scope_box["values"]))
        select(at(editor, 0, 0), tuple(p.scope_modes).index("reference"))
        typein(at(editor, 0, 1), "2")
        typein(at(editor, 0, 2), "2,3")
        typein(at(editor, 1, 8), "0.85")
        typein(at(editor, 1, 11), "2.5")
        select(at(editor, 2, 6), 11)
        select(at(editor, 3, 1), p.admission_modes.index("off"))
        typein(at(editor, 3, 3).winfo_children()[0], "22")
        self.assertFalse(at(editor, 3, 6).master.grid_slaves(row=7, column=1))
        typein(at(editor, 3, 6), "6")
        button(editor, "仅保存设置").invoke()
        self.warning.assert_not_called()
        s = p.run_settings(validate=True)
        self.assertEqual(s.strategy, {"keyframes": [2, 3], "sensitivity": .85})
        self.assertEqual(s.cohort, {"mode": "reference", "frames": {"01_00": 2}})
        self.assertEqual(s.stability, "off")
        self.assertEqual(relink_level(s.relink), 10)
        self.assertEqual(s.ranges["px"][0], 22)
        self.assertEqual(s.regions, (2.5, 1.5, 1.5))
        self.assertEqual(self.app.worker_count(), 16)
        self.assertEqual(p.selected_count(), 6)
        self.assertEqual(s.top_n, 17)
        editor = self.open()
        self.assertEqual(at(editor, 2, 6).get(), "10")
        typein(at(editor, 1, 8), "0.9")
        button(editor, "取消").invoke()
        self.assertEqual(s, p.run_settings())

    def test_validation_is_atomic_and_reuse_is_shared(self):
        before = self.panel.run_settings()
        editor = self.open()
        typein(at(editor, 3, 6), "13")
        typein(at(editor, 1, 8), "0.85")
        with patch.object(self.app, "spawn") as start:
            button(editor, "运行全段并复核").invoke()
            self.warning.assert_called_once()
            self.assertEqual(before, self.panel.run_settings())
            start.assert_not_called()
            typein(at(editor, 3, 6), "6")
            button(editor, "运行全段并复核").invoke()
            self.assertEqual(start.call_args.args[0], "simple_full")
            self.assertEqual(self.panel.strategy, {"sensitivity": .85})
        self.panel.remember_full_run(Path(self.temp.name) / "prior")
        with patch.object(self.panel, "open_review") as opened, patch.object(self.app, "spawn") as start:
            button(self.open(), "继续复核").invoke()
            opened.assert_called_once()
            start.assert_not_called()
        with patch.object(self.app, "spawn") as start:
            button(self.open(), "试跑").invoke()
            self.assertEqual(start.call_args.args[0], "simple_trial")

    def test_reopened_results_edit_the_active_review_without_imported_sources(self):
        p = self.panel
        self.app.sources.clear()
        p.finished = Path(self.temp.name) / "result"
        with patch.object(self.app, "open_simple_page") as opened:
            p.advanced_button.invoke()
            opened.assert_called_once_with(p.finished, review=False, expert=True)
            p.detached_trial = Path(self.temp.name) / "trial"
            p.advanced_button.invoke()
            opened.assert_called_with(p.detached_trial, review=True, expert=True)

    def test_full_result_estimate_from_desktop_and_advanced_controls(self):
        p = self.panel
        p.remember_full_run(Path(self.temp.name) / "prior")
        p.sync_controls()
        self.assertEqual(p.run_button["text"], "继续复核")
        with patch("guvstudio.desktop.workspace.load_project") as read, patch.object(self.app, "spawn") as run:
            p.ranges["px"][0].set("57")
            self.assertEqual(p.run_button["text"], "仅更新筛选")
            self.assertIn("沿用编号", p.run_note.get())
            p.strength_value.set(12)
            self.assertEqual(p.run_button["text"], "核对追踪并复核")
            self.assertIn("必要时重新追踪", p.run_note.get())
            select(p.outline_box, 1)
            self.assertEqual(p.run_button["text"], "重新找球并复核")
            select(p.outline_box, 0)
            p.strength_value.set(5)
            p.ranges["px"][0].set("")
            editor = self.open()
            self.assertTrue(button(editor, "继续复核"))
            typein(at(editor, 1, 11), "2.5")
            self.assertTrue(button(editor, "更新膜区与内部荧光"))
            select(at(editor, 2, 5), 1)
            self.assertTrue(button(editor, "核对追踪并复核"))
            select(at(editor, 1, 6), 1)
            self.assertTrue(button(editor, "重测尺寸与荧光"))
            select(at(editor, 0, 0), tuple(p.scope_modes).index("forward"))
            self.assertTrue(button(editor, "重新建号并复核"))
            select(at(editor, 1, 5), 1)
            self.assertTrue(button(editor, "重新分割并复核"))
            typein(at(editor, 1, 8), "0.85")
            self.assertTrue(button(editor, "重新找球并复核"))
            self.assertEqual(p.run_button["text"], "继续复核")
            button(editor, "仅保存设置").invoke()
            self.assertEqual(p.run_button["text"], "重新找球并复核")
            self.assertIn("分割方法", p.run_note.get())
            self.assertIn("追踪匹配", p.run_note.get())
            read.assert_not_called()
            run.assert_not_called()
            p.run_button.invoke()
            self.assertEqual(run.call_args.args[0], "simple_full")

    def test_filter_preview_does_not_reopen_the_network_path_while_sliding(self):
        p = self.panel
        p.remember_full_run(Path(self.temp.name) / "prior")
        p.sync_controls()
        with patch.object(Path, "is_file", side_effect=AssertionError("repeated report read")):
            for limit in range(15, 30):
                p.ranges["px"][0].set(str(limit))
                self.assertEqual(p.run_button["text"], "仅更新筛选")

    def test_web_update_cannot_be_overwritten_by_an_outdated_dialog(self):
        editor = self.open()
        typein(at(editor, 1, 8), "1.12")
        self.app.handled_web_job = 1234
        button(editor, "仅保存设置").invoke()
        self.warning.assert_called_once()
        self.assertNotIn("sensitivity", self.panel.strategy)
        self.assertTrue(editor.winfo_exists())
        button(editor, "取消").invoke()

    def test_advanced_reference_finishes_and_opens_one_shared_review(self):
        editor = self.open()
        select(at(editor, 0, 0), tuple(self.panel.scope_modes).index("anchor"))
        typein(at(editor, 0, 1), "4")
        at(editor, 3, 2).master.grid_slaves(row=2, column=0)[0].invoke()
        typein(at(editor, 3, 2).entry, "6")
        with patch.object(self.app, "spawn") as start:
            button(editor, "运行全段并复核").invoke()
        self.assertEqual(start.call_args.args[0], "simple_full")
        self.assertEqual(self.panel.run_settings().cohort, {"mode": "anchor", "frames": {"01_00": 4}})
        self.assertEqual(self.panel.run_settings().top_n, 6)
        target = Path(self.temp.name) / "new"
        target.mkdir()
        self.app.set_busy("simple_full")
        self.app.draw_progress(0, 0, working=True)
        with patch.object(self.app, "open_simple_page") as opened:
            self.app.receive(("done", "simple_full", target))
            opened.assert_called_once()
            self.assertEqual(opened.call_args.args[0], target)
        self.assertFalse(self.app.busy)
        self.assertEqual(self.panel.finished, target)
        self.assertTrue(self.panel.can_continue_review())
        for bar in (self.app.progress, self.panel.progress):
            self.assertEqual(str(bar["mode"]), "determinate")
            self.assertEqual(float(bar["value"]), float(bar["maximum"]))

    def test_explicit_legacy_run_also_stops_progress_and_opens_its_own_result(self):
        dest = Path(self.temp.name) / "compat"
        dest.mkdir()
        (dest / "index.html").write_text("compat", encoding="utf-8")
        self.app.set_busy("analysis")
        self.app.draw_progress(0, 0, working=True)
        with patch("webbrowser.open", return_value=True) as browser:
            self.app.receive(("done", "analysis", dest))
            browser.assert_called_once_with((dest / "index.html").resolve().as_uri())
        self.assertFalse(self.app.busy)
        self.assertEqual(str(self.app.progress["mode"]), "determinate")
        self.assertIsNone(self.panel.finished)

    def test_default_browser_failure_is_visible(self):
        from guvstudio.review.session import DesktopReviewServer

        with (
            patch.object(DesktopReviewServer, "_url", return_value="http://127.0.0.1/"),
            patch("webbrowser.open", return_value=False),
            patch("guvstudio.desktop.window.messagebox.showerror") as notice,
        ):
            self.app.open_simple_page(Path(self.temp.name))
        notice.assert_called_once()
        self.assertIn("默认浏览器", notice.call_args.args[1])
        self.assertIn(self.temp.name, notice.call_args.args[1])

    def test_drop_batches_wait_for_dialog_and_previous_import(self):
        from guvstudio.desktop.dragdrop import FileDrop

        batches = [("第一组.czi",), ("第二组 35T.czi",)]
        consumed = []
        drop = FileDrop.__new__(FileDrop)
        drop._pending = deque(batches)
        drop._callback = consumed.append
        # Use a test-owned polling cycle. The window normally schedules its next
        # timer after each pass, which is unnecessary in this synchronous check.
        with patch.object(self.app, "drop", drop), patch.object(self.root, "after"):
            with patch.object(self.root, "grab_current", return_value=self.root):
                self.app.drain()
                self.assertFalse(consumed)
            self.app.drain()
            self.assertEqual(consumed, batches[:1])
            self.app.busy = True
            self.app.drain()
            self.assertEqual(consumed, batches[:1])
            self.app.busy = False
            self.app.drain()
            self.assertEqual(consumed, batches)

    def test_target_choice_preserves_rods_and_manual_roundness(self):
        p = self.panel
        self.assertTrue(p.clear_only.get())
        select(p.outline_box, 1)
        self.assertFalse(p.clear_only.get())
        self.assertEqual(p.run_settings().strategy["candidate_mode"], "free_outline")
        select(p.detection_box, 1)
        self.assertFalse(p.clear_only.get())
        select(p.outline_box, 0)
        self.assertTrue(p.clear_only.get())
        self.assertEqual(p.strictness.get(), "strict")
        p.clarity_changed()
        select(p.outline_box, 1)
        self.assertTrue(p.clear_only.get())
        self.assertIn("可能排除", p.target_note["text"])
        self.assertTrue(p.include_irregular.winfo_manager())
        p.include_irregular.invoke()
        self.assertFalse(p.clear_only.get())
        self.assertFalse(p.include_irregular.winfo_manager())
        self.assertEqual(p.strategy["candidate_mode"], "free_outline")

    def test_target_preset_in_advanced_matches_start_and_respects_cancel(self):
        p = self.panel
        editor = self.open()
        select(at(editor, 1, 4), 1)
        from guvstudio.desktop.target_ui import target_note

        self.assertNotIn("另选", target_note(dict(candidate_mode="free_outline", area_boundary=""), False))
        self.assertEqual(sum("跟随" in v for v in at(editor, 1, 6)["values"]), 1)
        button(editor, "取消").invoke()
        self.assertTrue(p.clear_only.get())
        editor = self.open()
        select(at(editor, 1, 4), 1)
        button(editor, "仅保存设置").invoke()
        self.assertFalse(p.clear_only.get())
        self.assertEqual(p.outline_box.current(), 1)
        self.assertIn("含杆状", p.outline_box.get())
        editor = self.open()
        select(at(editor, 1, 4), 0)
        button(editor, "仅保存设置").invoke()
        self.assertTrue(p.clear_only.get())
        self.assertEqual(p.outline_box.current(), 0)

    def test_detection_preset_and_explicit_override_survive(self):
        editor = self.open()
        select(at(editor, 1, 0), 2)
        button(editor, "仅保存设置").invoke()
        self.assertFalse(self.panel.clear_only.get())
        self.assertEqual(self.panel.detection_box.current(), 2)
        self.panel.clear_box.invoke()
        editor = self.open()
        select(at(editor, 1, 0), 0)
        select(at(editor, 1, 0), 2)
        button(editor, "仅保存设置").invoke()
        self.assertTrue(self.panel.clear_only.get())
        self.assertEqual(self.panel.strategy.get("detection_policy"), "quantity")


if __name__ == "__main__":
    unittest.main()
