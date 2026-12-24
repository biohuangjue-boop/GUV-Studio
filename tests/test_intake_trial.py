"""Independent sequences and the trial-to-full handoff, with generated images only."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from guvstudio.imaging.intake import inspect_inputs
from guvstudio.imaging.sources import isolated_readers, source_data
from guvstudio.selection.track_control import relink_settings


class InputCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.enterContext(isolated_readers())

    def image(self, name, value=10):
        path = self.folder / name
        path.parent.mkdir(exist_ok=True, parents=True)
        Image.new("L", (80, 75), value).save(path)
        return path


class Grouping(InputCase):
    def test_different_folders_are_never_interleaved(self):
        pictures = [self.image(f"{s}/frame{i}.png", i) for i in (11, 2, 1) for s in ("A", "B")]
        for series in (None, True):
            rows, errors = inspect_inputs(pictures, series=series)
            self.assertFalse(errors)
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual({p.parent for p in row.files}, {row.path})
                self.assertEqual([p.stem for p in row.files], ["frame1", "frame2", "frame11"])
            if series is None:
                self.assertIn("编号不连续", rows[0].detail(rows[0].source))

    def test_folder_and_drop_preserve_channels_and_sites(self):
        paths = [
            self.image(f"{site}_t{timepoint}_c{ch}.png", timepoint + ch * 10)
            for site in ("A", "B")
            for timepoint in (2, 1)
            for ch in (1, 2)
        ]
        for batch in (paths, [self.folder], [self.folder, *paths]):
            rows, errors = inspect_inputs(batch)
            self.assertFalse(errors)
            self.assertEqual(len(rows), 4)
            self.assertEqual(len({r.key for r in rows}), 4)
            self.assertEqual(len({r.name for r in rows}), 4)
            for row in rows:
                self.assertEqual(len(row.files), 2)
                self.assertIn("_t1_", row.files[0].name)
                data = source_data(row.source)
                self.assertEqual(int(data.plane(0, 0, 1, 0)[0, 0]) - int(data.plane(0, 0, 0, 0)[0, 0]), 1)
        self.assertEqual(len(inspect_inputs(paths, series=True)[0]), 1)
        self.assertEqual(len(inspect_inputs(paths, series=False)[0]), len(paths))
        self.assertEqual(len(inspect_inputs([self.folder], series=False)[0]), len(paths))

    def test_duplicate_frame_number_is_not_counted_as_time(self):
        paths = [self.image(f"frame_{n}.png") for n in ("1", "01", "2")]
        rows, errors = inspect_inputs(paths)
        self.assertFalse(errors)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all("重复" in row.sequence_note for row in rows))

    def test_bad_frame_does_not_discard_another_acquisition(self):
        paths = [self.image(f"{sub}/frame{n}.png") for sub in ("A", "B") for n in (1, 2, 3)]
        paths[1].write_bytes(b"invalid")
        rows, errors = inspect_inputs(paths)
        self.assertIn("跳帧", errors[-1])
        self.assertEqual([r.path.name for r in rows], ["B"])


@unittest.skipUnless(sys.platform in {"win32", "darwin"}, "Requires a desktop")
class TrialHandoff(InputCase):
    def setUp(self):
        super().setUp()
        from tkinter import Tk

        from guvstudio.desktop.window import App

        self.root = Tk()
        self.root.withdraw()
        self.enterContext(patch("guvstudio.desktop.window.attach"))
        self.app = App(self.root)
        self.addCleanup(self.app.close)
        self.addCleanup(self.root.update_idletasks)
        self.app.directory.set(str(self.folder))
        self.panel = self.app.simple

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate():
            self.root.update()
            if time.monotonic() > deadline:
                self.fail(self.app.status.get())
            time.sleep(0.01)

    def trial(self):
        self.app.add([self.image("frame.png")])
        panel = self.panel
        panel.use_trial.set(True)
        path = self.folder / "trial"
        panel.trial = SimpleNamespace(root=path)
        base = panel.run_settings()
        panel.saved_trial = (path, base)
        panel.synced_trial = base
        return path, base

    def test_trial_sync_reset_and_project_isolation(self):
        path, base = self.trial()
        draft = base.payload()
        del draft["trialFrames"], draft["action"]
        draft.update(
            ranges={"px": [19, 0]},
            clearOnly=False,
            clearStrictness="strict",
            regionWidths=[3, 2, 1],
            cohort={"mode": "reference", "frames": {"01_00": 2}},
            trackingFit="adaptive",
            relink=relink_settings(10),
            topN=22,
            stability="off",
            strategy={"candidate_mode": "free_outline"},
        )
        app, panel = self.app, self.panel
        app.receive(("web_draft", self.folder / "other", {"draft": draft}))
        self.assertEqual(panel.run_settings(), base)
        app.receive(("web_draft", path, {"draft": draft}))
        self.assertEqual(panel.run_settings(), base.with_web_draft(draft))
        app.receive(("web_draft", path, {}))
        self.assertEqual(panel.run_settings(), base)

    def test_new_web_value_before_ui_callback_is_used_by_primary_button(self):
        path, base = self.trial()
        web = {"draft": {"ranges": {"px": [19, 0]}}}
        with (
            patch.object(self.app, "review_server"),
            patch("guvstudio.review.drafts.read_draft", return_value=web) as read,
            patch.object(self.app, "spawn") as spawn,
            patch("guvstudio.desktop.workspace.run_snapshot") as run,
        ):
            self.panel.run_button.invoke()
            read.assert_called_once_with(path)
            self.assertEqual(spawn.call_args.args[0], "simple_full")
            spawn.call_args.args[1]()
            self.assertEqual(run.call_args.args[0], base.with_web_draft(web["draft"]))

    def test_diverging_edits_require_explicit_choice(self):
        path, base = self.trial()
        self.panel.ranges["px"][0].set("11")
        web = {"draft": {"ranges": {"px": [19, 0]}}}
        self.assertFalse(self.panel.sync_trial_draft(path, web))
        self.assertEqual(self.panel.run_settings().ranges["px"], (11, 0))
        with patch("guvstudio.desktop.workspace.messagebox.askyesnocancel", side_effect=[None, True]):
            self.assertFalse(self.panel.sync_trial_draft(path, web, launching=True))
            self.assertTrue(self.panel.sync_trial_draft(path, web, launching=True))
        self.assertEqual(self.panel.run_settings(), base.with_web_draft(web["draft"]))

    def test_reopen_shows_project_instead_of_ignored_empty_defaults(self):
        for trial in (False, True):
            path = self.folder / ("trial" if trial else "full")
            self.app.accept_project(path, trial)
            self.panel.sync_controls()
            self.assertFalse(self.panel.settings_card.winfo_manager())
            self.assertFalse(self.panel.input.winfo_manager())
            self.assertTrue(self.panel.saved_view.winfo_manager())
            self.assertEqual(self.panel.saved_name["text"], path.name)
            with patch.object(self.app, "open_simple_page") as opened:
                self.panel.saved_options.invoke()
                opened.assert_called_once_with(path, review=trial, expert=True)
        self.app.desk.route_files([self.image("next.png")])
        new = self.app.desk.active
        self.wait(lambda: not new.busy)
        self.assertIsNot(new, self.app)
        self.assertEqual(len(new.sources), 1)
        self.assertEqual(self.app.output, path)

    def test_unnumbered_images_need_confirmation_without_splitting_numbered_series(self):
        paths = [self.image(f"{name}.png") for name in ("left", "right", "a1", "a2")]
        with patch("guvstudio.desktop.window.messagebox.askyesnocancel", side_effect=[None, False]) as choice:
            self.app.add(paths)
            self.assertFalse(self.app.sources)
            self.app.add(paths)
            self.wait(lambda: not self.app.busy)
            self.assertEqual(choice.call_count, 2)
        self.assertEqual(sorted(len(r.files) for r in self.app.source_info.values()), [1, 1, 2])
