"""Test sequence order from native controls to saved review and raw-frame replay."""

import gc
import json
import os
import time
import tkinter as tk
import unittest
import weakref
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image, ImageDraw

from guvstudio.api import Options, load_project
from guvstudio.desktop.review_compare_ui import match_imported
from guvstudio.desktop.series_order import SequenceDialog
from guvstudio.desktop.window import App
from guvstudio.imaging.intake import inspect_inputs
from guvstudio.imaging.media import ImageSeries
from guvstudio.imaging.planning import plans
from guvstudio.imaging.sources import isolated_readers, source_data
from guvstudio.project.originals import _attach, _restore_plan


def pictures(root, extension=".png"):
    folder = root / "图像"
    folder.mkdir()
    paths = []
    for n in (10, 1, 2):
        path = folder / f"frame{n}{extension}"
        image = Image.new("L", (144, 112), n)
        draw = ImageDraw.Draw(image)
        for x in (22, 70, 118):
            draw.ellipse((x - 16, 36, x + 16, 68), fill=78, outline=242, width=2)
        image.save(path)
        paths.append(path)
    return paths


class SequenceOrder(unittest.TestCase):
    def test_natural_import_directory_and_independent_images(self):
        with TemporaryDirectory() as td, isolated_readers():
            images = pictures(Path(td), ".tif")
            natural = [images[i] for i in (1, 2, 0)]
            self.assertEqual(ImageSeries(images[0].parent).files, natural)
            for inputs in (images, [images[0].parent]):
                records, errors = inspect_inputs(inputs)
                self.assertFalse(errors)
                self.assertEqual(len(records), 1)
                self.assertEqual(source_data(records[0].source).files, natural)
            separate, errors = inspect_inputs(images, series=False)
            self.assertFalse(errors)
            self.assertEqual(len(separate), len(images))
            self.assertTrue(all(info.source.files is None for info in separate))

    def test_gui_reorder_analyze_and_verify_project(self):
        # Release widgets left by earlier tests on Tk's thread before launching a job.
        gc.collect()
        with (
            TemporaryDirectory() as td,
            isolated_readers(),
            patch.dict(os.environ, {"LOCALAPPDATA": td}),
            patch("guvstudio.desktop.window.attach"),
            patch("guvstudio.desktop.window.updates.cleanup_cache"),
        ):
            try:
                root = tk.Tk()
            except tk.TclError as exc:
                self.skipTest(str(exc))
            root.withdraw()
            errors = []
            root.report_callback_exception = lambda *exc: errors.append(exc)
            app = App(root)
            try:
                images = pictures(Path(td))
                app.add(images)
                root.update_idletasks()
                (key,) = app.sources
                original = app.sources[key]
                simple = app.simple
                self.assertEqual(simple.order_button.winfo_manager(), "pack")
                self.assertIn("自然升序", simple.source_detail.get())

                def edit(button, callback):
                    done = []
                    variables = []

                    def interact():
                        (dialog,) = [w for w in app.root.winfo_children() if isinstance(w, SequenceDialog)]
                        try:
                            variables.extend(
                                weakref.ref(v) for v in (dialog.names, dialog.position, dialog.summary)
                            )
                            callback(dialog)
                            done.append(True)
                        finally:
                            if dialog.winfo_exists():
                                dialog.destroy()

                    root.after_idle(interact)
                    button.invoke()
                    root.update_idletasks()
                    self.assertEqual(errors, [])
                    self.assertTrue(done)
                    # A subsequent worker may collect cycles off the Tk thread.
                    self.assertTrue(all(ref() is None for ref in variables))

                def cancel(dialog):
                    dialog.descending.invoke()
                    self.assertEqual(Path(dialog.files[0]), images[0])
                    dialog.cancel.invoke()

                edit(simple.order_button, cancel)
                self.assertEqual(app.sources[key], original)
                edit(simple.order_button, lambda d: (d.descending.invoke(), d.apply.invoke()))
                self.assertIn("自然降序", simple.source_detail.get())
                self.assertEqual(source_data(app.sources[key]).files, [images[i] for i in (0, 2, 1)])

                def custom(dialog):
                    dialog.ascending.invoke()
                    dialog.reverse.invoke()
                    dialog.down.invoke()
                    dialog.up.invoke()
                    dialog.position.set("3")
                    dialog.move.invoke()
                    dialog.apply.invoke()

                edit(app.order_btn, custom)
                source = app.sources[key]
                order = [images[i] for i in (2, 1, 0)]
                self.assertEqual(source_data(source).files, order)
                self.assertIn("自定义顺序 · frame2.png → frame10.png", simple.source_detail.get())
                self.assertIn("1 · frame2.png", simple.source_help)
                self.assertIn("自定义顺序", app.file_hint["text"])
                app.add(images)
                self.assertEqual(app.sources[key], source)
                app.directory.set(td)
                app.desk.worker_var.set("1")
                simple.use_trial.set(False)
                with (
                    patch.object(app, "open_simple_page") as opened,
                    patch("guvstudio.desktop.window.messagebox.showerror") as error,
                    patch("guvstudio.desktop.window.messagebox.showwarning") as warning,
                ):
                    simple.run_button.invoke()
                    self.assertTrue(simple.order_button.instate(["disabled"]))
                    deadline = time.monotonic() + 40
                    while app.busy and time.monotonic() < deadline:
                        root.update()
                        time.sleep(0.01)
                    error.assert_not_called()
                    warning.assert_not_called()
                    self.assertEqual(errors, [])
                    self.assertFalse(app.busy, app.status.get())
                    out = app.output
                    opened.reset_mock()
                    app.browse_simple_project(out, routed=True)
                    self.assertEqual(opened.call_args.args[0], out)
                    self.assertEqual(app.sources[key], source)
                    self.assertIsNotNone(simple.finished)
                    edit(simple.order_button, lambda d: (d.ascending.invoke(), d.apply.invoke()))
                    self.assertIsNone(simple.finished)
                    self.assertIsNone(simple.catalog_origin)
            finally:
                app.close()

            (untimed,) = plans([source], Options())
            self.assertEqual(untimed["time_source"], "帧号")
            self.assertEqual(untimed["minutes"], [None] * 3)
            (timed,) = plans([source], Options(interval=2.5))
            self.assertEqual(timed["minutes"], [0, 2.5, 5.0])
            project = load_project(out)
            (field,) = project.fields
            self.assertEqual([f["sourceFile"] for f in field["frames"]], [p.name for p in order])
            (restored,) = _attach(project, None)
            plan = _restore_plan(project, field, restored, lambda: None)
            self.assertEqual(
                [int(source_data(restored).plane(0, 0, t, 0)[0, 0]) for t in plan["times"]], [2, 1, 10]
            )
            with self.assertRaisesRegex(ValueError, "帧顺序"):
                _attach(project, [original])
            manifest = json.loads((project.root / "分析参数.json").read_text("utf-8-sig"))
            (linked,) = match_imported(manifest["inputs"], [original])
            self.assertEqual(source_data(linked).files, order)
            _restore_plan(project, field, linked, lambda: None)


if __name__ == "__main__":
    unittest.main()
