"""Use the desktop's source list and calibration dialog with synthetic images."""

import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import numpy as np
import tifffile
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.desktop.window import App
from guvstudio.imaging.sources import isolated_readers


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


class ScaleDesktop(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(isolated_readers())
        self.root = tk.Tk()
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.app = App(self.root)
        self.addCleanup(self.app.close)
        self.app.directory.set(str(self.folder))
        self.panel = self.app.simple
        self.enterContext(patch("tkinter.messagebox.showerror", side_effect=AssertionError("Import failed")))

    def tearDown(self):
        self.root.update_idletasks()
        self.assertFalse(self.errors)

    def open(self):
        self.panel.input_button.invoke()
        self.dialog = next(
            w for w in widgets(self.panel) if isinstance(w, tk.Toplevel) and w.title() == "通道与空间标定"
        )
        self.dialog.withdraw()
        self.entry = next(w for w in widgets(self.dialog) if type(w) is ttk.Entry)

    def button(self, name):
        return next(w for w in widgets(self.dialog) if isinstance(w, ttk.Button) and w["text"] == name)

    def type_value(self, text):
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def test_preserve_overrides_and_restore_original_precision_without_resetting_channels(self):
        scale = 0.6209441076568162
        path = self.folder / "movie.ome.tif"
        tifffile.imwrite(
            path,
            np.zeros((2, 2, 64, 80), np.uint16),
            ome=True,
            photometric="minisblack",
            metadata={"axes": "TCYX", "PhysicalSizeX": scale, "PhysicalSizeY": scale},
        )
        self.app.add([path])
        key = self.panel.source_tree.selection()[0]
        self.assertIn("自动标定 · 0.620944 µm/px", self.panel.source_calibration.get())
        self.assertEqual(self.panel.units, ("µm",))
        self.open()
        self.assertEqual(float(self.entry.get()), scale)
        self.type_value("0.42")
        self.button("应用").invoke()
        self.assertEqual(self.app.sources[key].pixel_um, 0.42)
        self.assertIn("手动标定", self.panel.source_calibration.get())
        self.app.add([path])
        self.assertEqual(self.app.sources[key].pixel_um, 0.42)
        self.open()
        self.button("使用 px").invoke()
        self.button("应用").invoke()
        self.assertEqual(self.panel.units, ("px",))
        self.assertIn("已选 px", self.panel.source_calibration.get())
        self.app.save_source()
        self.assertIsNone(self.app.sources[key].pixel_um)
        self.open()
        locator = self.entry.master.grid_slaves(row=3, column=1)[0]
        locator.current(2)
        self.button("恢复自动标定").invoke()
        self.assertEqual(float(self.entry.get()), scale)
        self.button("应用").invoke()
        self.assertEqual(self.app.sources[key].locator_channel, 1)
        self.assertEqual(self.app.sources[key].pixel_um, scale)
        self.assertEqual(self.panel.units, ("µm",))
        self.assertIn("自动标定", self.panel.source_calibration.get())

    def test_missing_metadata_manual_scale_invalid_value_and_cancel(self):
        raw = self.folder / "uncalibrated.png"
        Image.new("L", (80, 64)).save(raw)
        self.app.add([raw])
        key = self.panel.source_tree.selection()[0]
        self.assertIn("未标定 · px", self.panel.source_calibration.get())
        self.open()
        self.assertTrue(self.button("恢复自动标定").instate(["disabled"]))
        for value in ["NaN", "-0.03", "0", "inf", "hello"]:
            self.type_value(value)
            self.button("应用").invoke()
            self.assertTrue(self.dialog.winfo_exists())
            self.assertIsNone(self.app.sources[key].pixel_um)
        self.type_value("0.25")
        self.button("应用").invoke()
        self.assertIn("手动标定 · 0.25 µm/px", self.panel.source_calibration.get())
        self.assertEqual(self.panel.units, ("µm",))
        self.open()
        self.button("使用 px").invoke()
        self.button("取消").invoke()
        self.assertEqual(self.app.sources[key].pixel_um, 0.25)

    def test_current_row_shows_the_correct_sequence_and_conflict(self):
        def load_series(folder_name, scales):
            folder = self.folder / folder_name
            folder.mkdir()
            for index, scale in enumerate(scales):
                tifffile.imwrite(
                    folder / f"scan{index}.ome.tif",
                    np.zeros((64, 80), np.uint16),
                    ome=True,
                    metadata={"axes": "YX", "PhysicalSizeX": scale, "PhysicalSizeY": scale},
                )
            self.app.add([folder])
            return self.panel.source_tree.selection()[0]

        first = load_series("consistent", [0.62, 0.62])
        self.assertIn("自动标定 · 0.62 µm/px", self.panel.source_calibration.get())
        second = load_series("mixed", [0.62, 0.7])
        self.assertIn("各帧像素大小不一致", self.panel.source_calibration.get())
        self.assertEqual(set(self.panel.units), {"µm", "px"})
        self.open()
        self.assertEqual(self.entry.get(), "")
        self.assertTrue(self.button("恢复自动标定").instate(["disabled"]))
        self.button("取消").invoke()
        self.panel.source_tree.selection_set(first)
        self.panel.show_locator_channel()
        self.assertIn("自动标定 · 0.62 µm/px", self.panel.source_calibration.get())
        self.assertIsNone(self.app.sources[second].pixel_um)
