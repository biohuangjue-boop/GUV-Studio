"""Reopen an earlier full result from the project card after an unsuccessful run."""

import os
import sys
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.desktop.window import App
from guvstudio.project.manifest import MANIFEST, REVIEW, STUDY


class ReviewCardReopen(unittest.TestCase):
    def test_failed_rerun_keeps_review_only_for_the_original_inputs(self):
        with (
            TemporaryDirectory() as td,
            patch.dict(os.environ, {"LOCALAPPDATA": td}),
            patch("guvstudio.desktop.window.updates.cleanup_cache"),
            patch("guvstudio.desktop.window.messagebox.showerror") as alert,
            patch("guvstudio.review.session.webbrowser.open", return_value=True) as browser,
        ):
            root = tk.Tk()
            root.withdraw()
            errors = []
            root.report_callback_exception = lambda *exc: errors.append(exc)
            app = App(root)
            try:
                app.directory.set(td)
                source = Path(td) / "synthetic.png"
                Image.new("L", (96, 80), 10).save(source)
                app.add([source])
                project = Path(td) / "result"
                (project / STUDY).parent.mkdir(parents=True)
                (project / STUDY).write_text('window.GUV_STUDY={"fields":[]};', "utf8")
                (project / MANIFEST).write_text('{"simple_analysis":{"stage":"review"}}', "utf8")
                app.receive(("done", "simple_full", project))
                browser.reset_mock()
                card = app.desk.cards[app]
                app.set_busy("simple_full")
                app.receive(("error", RuntimeError("synthetic failure"), ""))
                alert.assert_called_once()
                self.assertIn("synthetic failure", app.status.get())
                for message in (app.status.get(), "未能载入数据", "复核页任务失败"):
                    app.status.set(message)
                    app.desk.refresh()
                    self.assertEqual(card.choice()[:2], ("需检查", "复核"))
                    card.action.invoke()
                    browser.assert_called_once()
                    url = urlsplit(browser.call_args.args[0])
                    self.assertEqual(unquote(url.path).split("/")[-1], REVIEW)
                    self.assertEqual(app.status.get(), message)
                    browser.reset_mock()

                # Neither a stale run snapshot nor a new input can own this result.
                saved_path, settings = app.simple.saved_run
                app.simple.saved_run = (saved_path, replace(settings, inputs=()))
                card.action.invoke()
                browser.assert_not_called()
                app.simple.saved_run = (saved_path, settings)
                other = Path(td) / "other.png"
                Image.new("L", (96, 80), 50).save(other)
                app.add([other])
                app.status.set("任务未完成")
                app.desk.refresh()
                self.assertIsNone(app.simple.finished)
                self.assertNotEqual(card.choice()[1], "复核")
                card.action.invoke()
                browser.assert_not_called()
                root.update_idletasks()
                self.assertFalse(errors)
            finally:
                app.close()


if __name__ == "__main__":
    unittest.main()
