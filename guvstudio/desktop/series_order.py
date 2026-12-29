"""Edit a single image sequence before starting a trial or a full run."""

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.words import tr
from guvstudio.imaging.media import natural_path


class SequenceDialog(tk.Toplevel):
    def __init__(self, parent, files):
        super().__init__(parent)
        self.transient(parent.winfo_toplevel())
        self.title(tr("图片序列 · 帧顺序"))
        self.files = list(files)
        self.result = None
        self.bind("<Escape>", lambda _: self.destroy())
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        controls = ttk.Frame(body)
        controls.pack(fill="x", pady=(0, 8))
        ui.Label(controls, text="按文件名").pack(side="left")
        self.ascending = ui.Button(controls, text="自然升序", command=lambda: self.sort(False))
        self.descending = ui.Button(controls, text="自然降序", command=lambda: self.sort(True))
        self.reverse = ui.Button(controls, text="反转当前顺序", command=self.invert)
        for button in (self.ascending, self.descending, self.reverse):
            button.pack(side="left", padx=(6, 0))
        pane = ttk.Frame(body)
        pane.pack(fill="both", expand=True)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(0, weight=1)
        self.names = tk.StringVar(self)
        self.rows = tk.Listbox(pane, listvariable=self.names, width=60, height=12, exportselection=False)
        self.rows.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(pane, command=self.rows.yview)
        xbar = ttk.Scrollbar(pane, orient="horizontal", command=self.rows.xview)
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        self.rows.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        self.rows.bind("<<ListboxSelect>>", lambda _: self.sync_selection())
        self.rows.bind("<Alt-Up>", lambda _: self.step(-1))
        self.rows.bind("<Alt-Down>", lambda _: self.step(1))
        manual = ttk.Frame(body)
        manual.pack(fill="x", pady=(6, 0))
        self.up = ui.Button(manual, text="上移", width=6, command=lambda: self.step(-1))
        self.down = ui.Button(manual, text="下移", width=6, command=lambda: self.step(1))
        self.up.pack(side="left")
        self.down.pack(side="left", padx=(4, 14))
        ui.Label(manual, text="移到第").pack(side="left")
        self.position = tk.StringVar(self)
        target = ttk.Spinbox(manual, from_=1, to=len(files), width=6, textvariable=self.position)
        target.pack(side="left", padx=4)
        target.bind("<Return>", lambda _: self.jump())
        ui.Label(manual, text="帧").pack(side="left")
        self.move = ui.Button(manual, text="移动", width=6, command=self.jump)
        self.move.pack(side="left", padx=4)
        self.summary = tk.StringVar(self)
        ui.Label(body, textvariable=self.summary, wraplength=450).pack(anchor="w", pady=(8, 2))
        ui.Label(
            body, text="从上到下依次分析，原文件不变。手动设置的帧间隔按此顺序计算。", wraplength=450
        ).pack(anchor="w")
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(10, 0))
        self.apply = ui.Button(actions, text="确认顺序", command=self.confirm)
        self.apply.pack(side="right")
        self.cancel = ui.Button(actions, text="取消", command=self.destroy)
        self.cancel.pack(side="right", padx=6)
        self.refresh(0)

    def show(self):
        self.grab_set()
        self.rows.focus_set()
        try:
            self.wait_window()
            return self.result
        finally:
            # Destroyed controls can still form a cycle with the dialog. Release
            # Tcl variables here so a worker's cyclic GC never finalizes them.
            self.names = self.position = self.summary = None

    @property
    def selected(self):
        return (self.rows.curselection() or (0,))[0]

    def sync_selection(self):
        i = self.selected
        self.up.configure(state="normal" if i > 0 else "disabled")
        self.down.configure(state="normal" if i + 1 < len(self.files) else "disabled")
        self.position.set(str(i + 1))

    def refresh(self, index):
        n = len(self.files)
        labels = tuple(f"第 {i:>{len(str(n))}} 帧    {Path(p).name}" for i, p in enumerate(self.files, 1))
        self.names.set(labels)
        self.rows.selection_clear(0, "end")
        self.rows.selection_set(index)
        self.rows.activate(index)
        self.rows.see(index)
        self.sync_selection()
        self.summary.set(f"共 {n} 帧 · {Path(self.files[0]).name} → {Path(self.files[-1]).name}")

    def sort(self, descending):
        self.files.sort(key=lambda path: natural_path(Path(path)), reverse=descending)
        self.refresh(0)

    def invert(self):
        self.files.reverse()
        self.refresh(0)

    def step(self, delta):
        i = self.selected
        if 0 <= i + delta < len(self.files):
            self.files.insert(i + delta, self.files.pop(i))
            self.refresh(i + delta)
        return "break"

    def jump(self):
        try:
            target = int(self.position.get())
        except ValueError:
            target = 0
        if 1 <= target <= len(self.files):
            self.step(target - 1 - self.selected)
        else:
            self.bell()
            self.sync_selection()

    def confirm(self):
        self.result = tuple(self.files)
        self.destroy()
