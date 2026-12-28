"""Check error recovery and safe re-entry via the desktop task queue."""

import os
import sys
import tempfile
import tkinter as tk
from pathlib import Path
from time import monotonic, sleep
from tkinter import messagebox
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import App


def run(folder):
    errors = []
    trace = []

    def error(*args, **kw):
        errors.append(args)

    root = tk.Tk()
    root.withdraw()
    root.report_callback_exception = lambda *args: trace.append(args)
    messagebox.showerror = messagebox.showwarning = error
    app = App(root)
    app.open_simple_page = lambda *a, **kw: None
    app.params["workers"].set("1")
    app.directory.set(str(folder / "results"))
    p = app.simple

    def finish():
        deadline = monotonic() + 60
        while app.busy and monotonic() < deadline:
            root.update()
            sleep(0.01)
        root.update()
        assert not app.busy and not trace and not app.task_lock.locked(), (app.task, trace)

    try:
        for filename in ("bad.czi", "bad.tif", "bad.png", "wrong.xyz"):
            source = folder / filename
            source.write_bytes(b"broken")
            app.import_files([source])
            finish()
            assert not app.sources
            assert errors and filename in str(errors.pop())
            assert not p.add_button.instate(["disabled"])
        print("Invalid CZI, TIFF, PNG and unknown extension rejected. Input controls recovered.", flush=True)
        data = folder / "raw"
        data.mkdir()
        image = Image.new("L", (150, 130), 0)
        ImageDraw.Draw(image).ellipse((30, 30, 100, 100), outline=220, width=3)
        for n in range(3):
            (image if n != 1 else image.crop((0, 0, 90, 80))).save(data / f"frame{n}.png")
        app.import_files([data])
        finish()
        from protocol_fixture import submit_desktop

        submit_desktop(app, folder)
        p.outline_box.current(1)
        p.change_outline_mode()
        p.use_trial.set(True)
        p.run_button.invoke()
        finish()
        assert errors and "尺寸" in str(errors.pop()), (errors, app.status.get())
        assert not p.trial and not list((folder / "results").glob("*.running"))
        image.save(data / "frame1.png")
        submit_desktop(app, folder)
        p.run_button.invoke()
        finish()
        assert not errors and p.trial, (errors, app.status.get())
        assert len(p.trial.fields[0]["frames"]) == 3
        print(
            "A mismatched middle frame failed without publishing partial results. Repair and retry passed.",
            flush=True,
        )
        saved = p.trial.root
        p.show_input_card()
        app.import_files([data])
        app.request_cancel()
        finish()
        assert p.trial.root == saved and len(app.sources) == 1
        p.run_button.invoke()
        app.request_cancel()
        finish()
        assert p.trial.root == saved and p.finished is None
        assert not list((folder / "results").glob("*.running"))
        assert not errors
        print("Cancelling import and full run preserved the last valid preview.", flush=True)
    finally:
        if not app.busy:
            app.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="guv-recovery-") as folder:
        with patch.dict(os.environ, LOCALAPPDATA=folder):
            run(Path(folder))
