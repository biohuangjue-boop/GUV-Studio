"""A read-only browser for GUV projects. Directory checks never load a microscopy image."""

import tkinter as tk
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import filedialog, messagebox, ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.words import tr
from guvstudio.desktop.files import open_local
from guvstudio.desktop.help_text import hint
from guvstudio.project.manifest import STAGES, STUDY, discover, project_location


class ProjectBrowser(tk.Toplevel):
    def __init__(self, parent, folder, open_project, *, legacy_tools=None, library=None):
        super().__init__(parent)
        self.withdraw()
        self.title(tr("GUV Studio · 打开项目"))
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.configure(bg="#EDF3F4")
        self.open_project = open_project
        self.legacy_tools = legacy_tools
        self.library = library
        self.source = Path(folder)
        self.projects = []
        self.visible = {}
        self.stop = Event()
        self.messages = Queue()
        self.timer = None
        self.loading = False
        self.path_text = tk.StringVar(self)
        self.summary = tk.StringVar(self)
        self.details = tk.StringVar(self)
        self.query = tk.StringVar(self)
        self.category = tk.StringVar(self, value=tr("全部阶段"))
        self.filter_values = {"全部阶段": "", **{v: k for k, v in STAGES.items()}}
        self._build()
        self.query.trace_add("write", self.filter)
        self.category.trace_add("write", self.filter)
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Control-f>", lambda e: self.search.focus_set())
        self.bind("<F5>", lambda e: self.refresh())
        self.search.bind("<Return>", lambda e: self.open_selected())
        self.tree.bind("<<TreeviewSelect>>", self.describe)
        self.tree.bind("<Return>", lambda e: self.open_selected())
        self.tree.bind("<Double-1>", self._double)
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        width = min(sw - 36, 1000)
        height = min(sh - 90, 620)
        self.minsize(min(720, width), min(430, height))
        x = max(0, min(sw - width, parent.winfo_rootx() + (parent.winfo_width() - width) // 2))
        y = max(0, min(sh - height - 58, parent.winfo_rooty() + (parent.winfo_height() - height) // 2))
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.deiconify()
        self.grab_set()
        self.search.focus_set()
        self.refresh()

    def _build(self):
        head = tk.Frame(self, bg="#112D34", padx=18, pady=13)
        head.pack(fill="x")
        ui.Button(head, text="选择其他目录…", style="Header.TButton", command=self.choose).pack(side="right")
        ui.PlainLabel(
            head, text="打开项目", fg="white", bg="#112D34", font=("Microsoft YaHei UI", 14, "bold")
        ).pack(side="left")
        ui.PlainLabel(
            head,
            textvariable=self.path_text,
            anchor="w",
            fg="#AED4CF",
            bg="#112D34",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left", fill="x", expand=True, padx=14)
        card = ttk.Frame(self, style="Card.TFrame", padding=(16, 14))
        card.pack(fill="both", expand=True, padx=12, pady=12)
        bar = ttk.Frame(card, style="Card.TFrame")
        bar.pack(fill="x", pady=(0, 10))
        ui.Label(bar, text="查找", style="Caption.TLabel").pack(side="left", padx=(0, 8))
        self.search = ttk.Entry(bar, textvariable=self.query, width=18)
        self.search.pack(side="left", fill="x", expand=True)
        hint(self.search, "输入数据名、日期或项目目录名。可用空格分开多个词。")
        self.filter_box = ttk.Combobox(
            bar, state="readonly", values=tuple(map(tr, self.filter_values)), textvariable=self.category, width=12
        )
        self.filter_box.pack(side="left", padx=(10, 6))
        ui.Button(bar, text="刷新", command=self.refresh, width=6).pack(side="left")
        foot = ttk.Frame(card, style="Card.TFrame")
        foot.pack(side="bottom", fill="x", pady=(12, 0))
        self.primary = ui.Button(foot, text="打开复核", style="Primary.TButton", command=self.open_selected)
        self.primary.pack(side="right")
        self.report = ui.Button(foot, text="正式统计", command=lambda: self.open_selected(formal=True))
        self.report.pack(side="right", padx=8)
        self.folder_button = ui.Button(foot, text="所在文件夹", command=self.open_folder)
        self.folder_button.pack(side="right")
        if self.library:
            self.library_button = ui.Button(foot, text="存入项目库", command=self.to_library)
            self.library_button.pack(side="right", padx=(8, 8))
            hint(self.library_button, "选择项目库，填写实验条件后保存独立版本。原始成像文件留在原处。")
        if self.legacy_tools:
            def legacy():
                self.destroy()
                self.legacy_tools()

            old = ui.Button(foot, text="旧版项目工具…", command=legacy)
            old.pack(side="right", padx=8)
            hint(old, "仅复现旧版抽样、参考 CSV、旧式全量后筛或方案对比。日常分析请用主窗口。")
        ui.Label(foot, textvariable=self.summary, style="Line.TLabel", width=16).pack(
            side="left", fill="x", expand=True
        )
        ui.Label(card, textvariable=self.details, style="Hint.TLabel", anchor="w", wraplength=660).pack(
            side="bottom", fill="x", pady=(8, 0)
        )
        box = ttk.Frame(card, style="Card.TFrame")
        box.pack(fill="both", expand=True)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        columns = [
            ("stage", "阶段", 96, "center"),
            ("source", "数据名称", 275, "w"),
            ("fields", "视野", 63, "e"),
            ("frames", "总帧数", 86, "e"),
            ("observations", "逐球观测", 100, "e"),
            ("date", "保存时间", 158, "center"),
        ]
        self.tree = ui.Table(
            box, columns=[k for k, *_ in columns], show="headings", selectmode="browse", height=9
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        for name, title, width, anchor in columns:
            self.tree.heading(name, text=title, anchor=anchor)
            self.tree.column(
                name,
                width=width,
                minwidth=120 if name == "source" else width,
                anchor=anchor,
                stretch=name == "source",
            )
        self.tree.tag_configure("confirmed", foreground="#00695E")
        self.tree.tag_configure("partial", foreground="#994518")
        self.tree.tag_configure("trial", foreground="#415B82")
        vs = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        hs = ttk.Scrollbar(box, orient="horizontal", command=self.tree.xview)
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)

    def refresh(self):
        self.stop.set()
        token = self.stop = Event()
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        folder = self.source
        self.loading = True
        self.projects = []
        self.path_text.set(str(folder))
        self.filter()
        messages = self.messages

        def scan():
            try:
                result = discover(folder, token.is_set)
            except OSError as exc:
                messages.put((token, [], str(exc)))
            else:
                messages.put((token, result, ""))

        Thread(target=scan, daemon=True, name="GUV project index").start()
        self.timer = self.after(35, self._receive)

    def _receive(self):
        self.timer = None
        while True:
            try:
                token, projects, error = self.messages.get_nowait()
            except Empty:
                self.timer = self.after(60, self._receive)
                return
            if token is not self.stop or token.is_set():
                continue
            self.loading = False
            self.projects = projects
            self.filter()
            if error:
                self.details.set("无法读取该目录 · " + error)
            return

    def active(self):
        return self.visible.get(next(iter(self.tree.selection()), None))

    def filter(self, *_):
        previous = self.active()
        query = self.query.get()
        category = next((value for k, value in self.filter_values.items() if tr(k) == self.category.get()), "")
        entries = [p for p in self.projects if p.matches(query, category)]
        self.tree.delete(*self.tree.get_children())
        self.visible = {}
        choice = "p0"

        def count(n):
            return f"{n:,}" if n is not None else "—"

        for i, entry in enumerate(entries):
            key = "p" + str(i)
            self.visible[key] = entry
            if previous and previous.root == entry.root:
                choice = key
            self.tree.insert(
                "",
                "end",
                iid=key,
                tags=(entry.stage,),
                values=(
                    tr(entry.label),
                    entry.display_name,
                    count(entry.fields or None),
                    count(entry.frames),
                    count(entry.observations),
                    datetime.fromtimestamp(entry.modified).strftime("%Y-%m-%d  %H:%M"),
                ),
            )
        if entries:
            self.tree.selection_set(choice)
            self.tree.focus(choice)
            self.tree.see(choice)
        self.summary.set(
            "正在读取项目…" if self.loading else f"显示 {len(entries)} / {len(self.projects)} 个项目"
        )
        self.describe()

    def describe(self, *_):
        entry = self.active()
        self.primary.configure(state="normal" if entry and not entry.issue else "disabled")
        self.report.configure(
            state="normal" if entry and entry.has_report and not entry.issue else "disabled"
        )
        self.folder_button.configure(state="normal" if entry else "disabled")
        if self.library:
            enabled = entry and not entry.issue and entry.stage in ("confirmed", "review")
            self.library_button.configure(state="normal" if enabled else "disabled")
        if entry:
            label = "打开试跑" if entry.stage == "trial" else "打开复核" if entry.reviewable else "打开项目"
            self.primary.configure(text=label)
            self.details.set(entry.root.name + ("　·　" + entry.issue if entry.issue else ""))
        elif self.loading:
            self.details.set("读取目录与项目参数")
        elif self.projects:
            self.details.set("没有匹配项。请调整查找内容或阶段。")
        else:
            self.details.set("当前目录下没有 GUV 项目。请选择项目所在目录，或直接选择项目文件夹。")

    def to_library(self):
        entry = self.active()
        if entry and not entry.issue and entry.stage in ("confirmed", "review"):
            self.destroy()
            self.library(entry.root)

    def _double(self, event):
        row = self.tree.identify_row(event.y)
        if row in self.visible:
            self.tree.selection_set(row)
            self.open_selected()

    def open_selected(self, *, formal=False):
        entry = self.active()
        if entry is None or entry.issue or formal and not entry.has_report:
            return
        self._open(entry.root / "正式统计" if formal else entry.root)

    def _open(self, folder):
        self.destroy()
        self.open_project(folder)

    def choose(self):
        chosen = filedialog.askdirectory(
            parent=self,
            mustexist=True,
            title=tr("选择项目文件夹或保存项目的目录"),
            initialdir=str(self.source) if self.source.is_dir() else None,
        )
        if not chosen:
            return
        root, _ = project_location(chosen)
        if (root / STUDY).is_file() or (root / "index.html").is_file():
            self._open(Path(chosen))
        else:
            self.source = root
            self.query.set("")
            self.category.set("全部阶段")
            self.refresh()

    def open_folder(self):
        entry = self.active()
        if entry:
            try:
                open_local(entry.root)
            except OSError as exc:
                messagebox.showerror(tr("无法打开文件夹"), tr(str(exc)), parent=self)

    def destroy(self):
        self.stop.set()
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        super().destroy()
