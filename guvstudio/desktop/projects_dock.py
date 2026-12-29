"""One project per independently controlled desktop panel, in a single window."""

import os
import re
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.words import tr
from guvstudio.core.models import MAX_WORKERS, Options
from guvstudio.core.workers import SharedWorkers
from guvstudio.desktop.compute_usage import ProcessLoad
from guvstudio.desktop.help_text import hint

INK = "#112D34"
ACCENT = "#006C72"
BACKGROUND = "#E4EFF0"
MUTED = "#46606A"
LIGHT = "#F1FCF9"
WHITE = "#FFFFFF"
FONT = "Microsoft YaHei UI"


def stage_text(value):
    """Keep stage, field and representative frame visible even on a narrow project card."""
    parts = value.split(" · ")
    step = parts[0]
    if step.startswith("复核页") and len(parts) > 1:
        step = parts[1]
    scene = re.search(r"视野\s*(\d+/\d+)", value)
    current = re.search(r"(?:原始第|代表帧)\s*(\d+(?:/\d+)?)", value)
    if scene:
        text = step + "  " + scene[1] + " 视野"
        if current:
            text += "  " + current[1] + " 帧"
        return text
    return short(value, 22)


def short(value, size=25):
    text = " ".join(str(value).split())
    return text if len(text) <= size else text[:size-1] + "…"


class ProjectCard:
    def __init__(self, dock, app, number):
        self.dock = dock
        self.app = app
        self.number = number
        self.alias = ""
        self.last = None
        self.popup = None
        self.frame = tk.Frame(dock.body, highlightthickness=1, padx=9, pady=7, takefocus=True)
        self.frame.columnconfigure(1, weight=1)
        self.index = ui.PlainLabel(self.frame, font=("Segoe UI", 10, "bold"), text=f"{number:02}", padx=4)
        self.index.grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.title = tk.Label(self.frame, font=(FONT, 10, "bold"), fg=INK, anchor="w", width=1)
        self.title.grid(row=0, column=1, sticky="ew", padx=1)
        self.menu = ui.PlainButton(
            self.frame, text="···", relief="flat", bd=0, padx=4, pady=0, font=(FONT, 10, "bold"),
            fg=MUTED, cursor="hand2", command=self.show_menu,
        )
        self.menu.grid(row=0, column=2)
        self.state = ui.PlainLabel(self.frame, anchor="w", font=(FONT, 9, "bold"), width=1)
        self.state.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.action = ui.PlainButton(
            self.frame, relief="flat", font=(FONT, 9, "bold"), bd=0, cursor="hand2", padx=5, pady=1,
            command=self.invoke,
        )
        self.action.grid(row=1, column=2, sticky="e", pady=(4, 0))
        self.bar = ttk.Progressbar(self.frame, style="Slim.Horizontal.TProgressbar", length=1)
        self.bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 1))
        self.detail = ui.PlainLabel(self.frame, anchor="w", font=(FONT, 9), fg=MUTED, width=1)
        self.detail.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(3, 0))
        for widget in (self.frame, self.title, self.index, self.state, self.detail, self.bar):
            widget.bind("<Button-1>", lambda e: dock.select(app))
            widget.bind("<Button-3>", self.show_menu)
        self.frame.bind("<Return>", lambda e: dock.select(app))
        self.title.bind("<Double-1>", lambda e: self.rename())
        hint(self.title, lambda: self.name() + "\n" + str(self.app.output or "双击可改显示名"))
        hint(self.menu, "改显示名或关闭项目")
        hint(self.detail, app.status.get)
        hint(self.state, app.status.get)
        self.trace = app.status.trace_add("write", dock.schedule)

    def name(self):
        if self.alias:
            return self.alias
        app = self.app
        if app.sources:
            info = app.source_info.get(next(iter(app.sources)))
            if info:
                return info.name if len(app.sources) == 1 else f"{info.name} 等 {len(app.sources)} 份"
        if app.output:
            return getattr(app, "loaded_name", "") or Path(app.output).name
        return "新项目"

    def rename(self):
        value = simpledialog.askstring(
            tr("项目显示名"), tr("仅用于当前窗口，不更改文件名"), initialvalue=self.name(), parent=self.dock.root
        )
        if value is not None:
            self.alias = " ".join(value.split())[:80]
            self.dock.refresh()

    def show_menu(self, event=None):
        if self.popup:
            self.popup.destroy()
        menu = self.popup = tk.Menu(self.frame, tearoff=False)
        menu.add_command(label=tr("改显示名…"), command=self.rename)
        if self.app.output:
            menu.add_command(label=tr("打开结果目录"), command=self.app.open_folder)
        menu.add_separator()
        menu.add_command(
            label=tr("关闭项目"), state="disabled" if self.app.busy else "normal",
            command=lambda: self.dock.remove(self.app),
        )
        try:
            x, y = (event.x_root, event.y_root) if event else (
                self.menu.winfo_rootx(), self.menu.winfo_rooty() + self.menu.winfo_height()
            )
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def choice(self):
        app, panel = self.app, self.app.simple
        if app.busy:
            if app.cancelling.is_set():
                return "正在取消", "", MUTED
            stage = {
                "intake": "读取数据", "simple_trial": "试跑中", "simple_full": "全段计算",
                "web_review": "复核页计算", "archive": "打包中",
            }.get(app.task, "计算中")
            if app.stage_count:
                stage += " · " + app.stage_count
            return stage, "取消" if app.cancel_available() else "", ACCENT
        if app.status.get().startswith(("任务未完成", "未能载入", "复核页任务失败")):
            # A failed rerun can leave a usable full result for the same inputs.
            # Check ownership in memory; open_review validates the files on click.
            saved = panel.saved_run
            if (
                app.sources and panel.finished and panel.finished == app.output
                and saved and saved[0] == panel.finished and saved[1]
                and saved[1].inputs == tuple(app.sources.items())
            ):
                return "需检查", "复核", "#A44918"
            return "需检查", "查看", "#A44918"
        if app.status.get().startswith(("任务已取消", "载入已取消")):
            return "已取消", "重试" if app.sources else "添加", MUTED
        if panel.finished:
            return "已出统计" if app.has_formal else "待复核", "复核", ACCENT
        if panel.trial or panel.detached_trial:
            return "试跑完成", "预览", ACCENT
        if app.sources:
            return ("就绪 · 试跑" if panel.use_trial.get() else "就绪 · 全段"), "开始", "#395983"
        if app.output:
            return "已完成", "查看", ACCENT
        return "待添加", "添加", MUTED

    def invoke(self):
        app, panel = self.app, self.app.simple
        _, action, _ = self.choice()
        if action == "取消":
            app.request_cancel()
            return
        self.dock.select(app)
        if app.busy:
            return
        if action == "添加":
            app.browse()
        elif action == "复核":
            panel.open_review()
        elif action == "预览":
            if panel.detached_trial:
                app.open_simple_page(panel.detached_trial, review=True)
            else:
                panel.open_preview()
        elif action in ("开始", "重试"):
            panel.primary()
        elif action == "查看" and app.output and not app.sources:
            app.open_result()

    def refresh(self):
        app = self.app
        selected = app is self.dock.active
        stage, label, color = self.choice()
        status = app.status.get()
        name = self.name()
        drawing = (selected, name, stage, label, color, status, app.stage_progress)
        if drawing == self.last:
            return
        self.last = drawing
        bg = LIGHT if selected else WHITE
        self.frame.configure(bg=bg, highlightbackground=ACCENT if selected else "#C9DCDD", highlightcolor=ACCENT)
        self.menu.configure(bg=bg)
        self.title.configure(text=short(name if self.alias or app.sources or app.output else tr(name), 36), bg=bg)
        self.index.configure(bg=ACCENT if selected else "#E5EEEE", fg=WHITE if selected else MUTED)
        self.state.configure(text=stage, bg=bg, fg=color)
        self.action.configure(
            text=label, state="normal" if label else "disabled",
            bg=("#FDEAE1" if app.busy else "#DBF1ED") if label else bg,
            fg="#913E20" if app.busy else "#065950",
        )
        if app.busy:
            done, total, working = app.stage_progress
            if working:
                if str(self.bar["mode"]) != "indeterminate":
                    self.bar.configure(mode="indeterminate", maximum=100, value=0)
                    self.bar.start(60)
            else:
                self.bar.stop()
                self.bar.configure(mode="determinate", maximum=max(total, 1), value=done)
            self.bar.grid()
        else:
            self.bar.stop()
            self.bar.grid_remove()
        if app.busy or stage in ("已取消", "需检查"):
            detail = stage_text(status)
        elif app.simple.finished:
            detail = "点击复核查看完整轨迹"
        elif app.sources:
            detail = f"{len(app.sources)} 份输入 · " + ("保留试跑结果" if app.simple.trial else "独立设置")
        else:
            detail = "拖入数据或点击添加" if not app.output else "打开已保存的项目"
        self.detail.configure(text=short(detail, 32), bg=bg)

    def destroy(self):
        self.app.status.trace_remove("write", self.trace)
        self.bar.stop()
        self.frame.destroy()


class ProjectDock:
    """UI state belongs to each App. Only the drop target and CPU budget belong to the window."""

    def __init__(self, root, scale):
        self.root = root
        self.scale = scale
        self.cards = {}
        self.active = None
        self.serial = 0
        self.compact = None
        self.pending = None
        self.closing = False
        self.library_server = None
        self.batch = set()
        self.notice = None
        if sys.platform == "win32":
            from guvstudio.desktop.startup_updates import StartupNotice

            self.notice = StartupNotice(root)
        self.workers = SharedWorkers(Options.workers)
        self.meter = ProcessLoad()
        self.sample_timer = None
        self.reading = None
        self.worker_var = tk.StringVar(root, str(Options.workers))
        self.worker_var.trace_add("write", self.reconfigure)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.content = tk.Frame(root, bg=BACKGROUND)
        self.content.grid(row=0, column=0, sticky="nsew")
        self.stage = tk.Frame(self.content, bg="#EDF3F4")
        self.nav = tk.Frame(self.content, bg=BACKGROUND)
        self.head = tk.Frame(self.nav, bg=INK, padx=10, pady=9)
        self.summary = ui.PlainLabel(self.head, bg=INK, fg=WHITE, anchor="w", font=(FONT, 11, "bold"))
        self.summary.pack(side="left", fill="x", expand=True)
        self.add = ui.Button(self.head, text="＋ 新建", command=self.new, style="Header.TButton", width=0)
        self.add.pack(side="right")
        hint(self.add, "新建独立项目。每个项目可添加一份或多份输入，连续图片仍会作为同一段序列。")
        self.canvas = tk.Canvas(self.nav, bg=BACKGROUND, bd=0, highlightthickness=0, width=1, height=1)
        self.scroll = ttk.Scrollbar(self.nav, orient="vertical", command=self.canvas.yview)
        self.body = tk.Frame(self.canvas, bg=BACKGROUND)
        self.target = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.body.bind("<Configure>", self.fit_list)
        self.canvas.bind("<Configure>", self.fit_list)
        root.bind("<MouseWheel>", self.wheel, add="+")
        self.foot = tk.Frame(self.nav, bg=BACKGROUND, padx=9, pady=10)
        self.all_button = ui.Button(self.foot, command=self.start_ready, style="Action.TButton")
        self.all_button.pack(fill="x")
        hint(self.all_button, "按各自设置同时启动新项目。跳过运行中、试跑已完成、已有结果和已取消的项目。")
        controls = tk.Frame(self.foot, bg=BACKGROUND)
        controls.pack(fill="x", pady=(8, 0))
        self.caption = ui.PlainLabel(controls, text="总进程上限", bg=BACKGROUND, fg=INK, font=(FONT, 9))
        self.caption.pack(side="left")
        self.worker_box = ttk.Spinbox(
            controls, from_=1, to=MAX_WORKERS, width=4, state="readonly", textvariable=self.worker_var,
        )
        self.worker_box.pack(side="right")
        self.worker_box.bind("<MouseWheel>", lambda e: "break")
        self.logical = getattr(os, "process_cpu_count", os.cpu_count)() or 1
        full = min(self.logical, MAX_WORKERS)
        self.accelerate = ui.PlainButton(
            controls, text=f"本机 {full}", fg="#00605F", bg="#D0E6E5", font=(FONT, 9),
            relief="flat", bd=0, padx=4, pady=2, cursor="hand2", command=lambda: self.worker_var.set(str(full))
        )
        self.accelerate.pack(side="right", padx=4)
        hint(self.accelerate, f"将总上限设为 {full}。只在可并行、内存足够时启用相应进程。小项目可能更慢。")
        for w in (self.worker_box, self.caption):
            hint(w, f"所有项目共用 1–{MAX_WORKERS} 个图像计算进程。本机可用 {self.logical} 个逻辑处理器。实际数量还受内存与任务数限制。")
        self.usage = ui.PlainLabel(self.foot, bg=BACKGROUND, fg=MUTED, anchor="w", font=(FONT, 9))
        self.usage.pack(fill="x", pady=(5, 0))
        hint(self.usage, self.resource_tip)
        self.content.bind("<Configure>", self.layout)
        self.layout()
        root.bind("<Control-n>", self.keyboard_new, add="+")
        root.bind("<Control-Tab>", self.next_project, add="+")
        root.bind("<F1>", lambda e: self.active.show_manual(e) if self.active else None, add="+")
        root.protocol("WM_DELETE_WINDOW", self.close)

    def reconfigure(self, *_):
        try:
            self.workers.configure(int(self.worker_var.get()))
        except (ValueError, tk.TclError):
            return
        self.schedule()

    def keyboard_new(self, _event):
        if self.root.grab_current() is None:
            self.new()
            return "break"

    def next_project(self, _event):
        if self.root.grab_current() is None and self.cards:
            apps = list(self.cards)
            self.select(apps[(apps.index(self.active) + 1) % len(apps)])
            return "break"

    def layout(self, event=None):
        compact = (event.width if event else self.root.winfo_screenwidth()) < round(1040 * self.scale)
        if self.compact == compact:
            return
        self.compact = compact
        self.nav.grid_forget()
        self.stage.grid_forget()
        for widget in (self.head, self.canvas, self.scroll, self.foot):
            widget.grid_forget()
        for i in range(3):
            self.content.rowconfigure(i, weight=0, minsize=0)
            self.content.columnconfigure(i, weight=0, minsize=0)
            self.nav.rowconfigure(i, weight=0, minsize=0)
            self.nav.columnconfigure(i, weight=0, minsize=0)
        if compact:
            self.content.columnconfigure(0, weight=1)
            self.content.rowconfigure(1, weight=1)
            self.nav.grid(row=0, column=0, sticky="ew")
            self.stage.grid(row=1, column=0, sticky="nsew")
            self.nav.columnconfigure(1, weight=1)
            self.head.grid(row=0, column=0, sticky="nsew")
            self.foot.grid(row=1, column=0, sticky="ew")
            self.foot.configure(pady=4)
            self.usage.pack_forget()
            self.canvas.configure(width=1, height=round(125*self.scale), xscrollcommand=self.scroll.set, yscrollcommand="")
            self.scroll.configure(orient="horizontal", command=self.canvas.xview)
            self.canvas.grid(row=0, rowspan=2, column=1, sticky="nsew")
            self.scroll.grid(row=2, column=1, sticky="ew")
            self.canvas.yview_moveto(0)
        else:
            self.content.columnconfigure(1, weight=1)
            self.content.rowconfigure(0, weight=1)
            self.nav.grid(row=0, column=0, sticky="ns")
            self.stage.grid(row=0, column=1, sticky="nsew")
            self.nav.rowconfigure(1, weight=1)
            self.head.grid(row=0, column=0, columnspan=2, sticky="ew")
            self.foot.grid(row=2, column=0, columnspan=2, sticky="ew")
            self.foot.configure(pady=10)
            self.usage.pack(fill="x", pady=(5, 0))
            self.canvas.configure(width=round(224*self.scale), height=1, yscrollcommand=self.scroll.set, xscrollcommand="")
            self.scroll.configure(orient="vertical", command=self.canvas.yview)
            self.canvas.grid(row=1, column=0, sticky="nsew")
            self.scroll.grid(row=1, column=1, sticky="ns")
            self.canvas.xview_moveto(0)
        self.place_cards()
        self.fit_list()

    def wheel(self, event):
        if str(event.widget).startswith(str(self.canvas)):
            scroll = self.canvas.xview_scroll if self.compact else self.canvas.yview_scroll
            scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

    def place_cards(self):
        for i, card in enumerate(self.cards.values()):
            card.frame.grid_forget()
            card.frame.grid(row=0 if self.compact else i, column=i if self.compact else 0,
                            padx=5, pady=(6, 2), sticky="new")
            self.body.columnconfigure(i, minsize=round(223*self.scale) if self.compact else 0,
                                      weight=0 if self.compact else int(i==0))
        for i in range(len(self.cards), self.body.grid_size()[0]):
            self.body.columnconfigure(i, minsize=0, weight=0)

    def fit_list(self, _event=None):
        if self.compact:
            self.canvas.itemconfigure(self.target, width=0, height=0)
        else:
            self.canvas.itemconfigure(self.target, width=max(1, self.canvas.winfo_width()), height=0)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def schedule(self, *_):
        if self.pending is None and not self.closing:
            self.pending = self.root.after_idle(self.refresh)

    def refresh(self):
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = None
        if self.closing:
            return
        n_running = sum(app.busy for app in self.cards)
        n_ready = len(self.ready())
        active = self.workers.state()[0]
        self.summary.configure(text=f"{n_running} 项运行中" if n_running else f"项目 ({len(self.cards)})")
        self.all_button.configure(text=f"运行就绪项目 ({n_ready})", state="normal" if n_ready else "disabled")
        self.worker_box.configure(state="disabled" if n_running or active else "readonly")
        self.accelerate.configure(state="disabled" if n_running or active else "normal")
        if not n_running:
            self.stop_sampling()
        elif self.meter.read and not self.sample_timer:
            self.sample_usage()
        self.draw_usage()
        for app, card in self.cards.items():
            card.refresh()

    def resource_tip(self):
        _, cap, _ = self.workers.state()
        if not self.reading:
            return "所有项目共用上限。运行时可查看进程数和本程序的 CPU 占用估计。"
        line = f"本次共享上限 {cap}。已启动的进程也可能正在等待读图。" if cap else "计算进程按需启动和退出。"
        if self.reading.cores is not None:
            line += (
                f"近一秒本程序含主进程约用了 {self.reading.cores:.1f} 个逻辑处理器的算力。"
                "按 CPU 时间估算，启停时或与任务管理器的显示有差异。"
            )
        return line

    def sample_usage(self):
        self.sample_timer = None
        if self.closing:
            return
        if any(a.busy for a in self.cards):
            self.reading = self.meter.sample()
            self.draw_usage()
            self.sample_timer = self.root.after(1000, self.sample_usage)
        else:
            self.stop_sampling()

    def stop_sampling(self):
        if self.sample_timer:
            self.root.after_cancel(self.sample_timer)
            self.sample_timer = None
        self.reading = None
        self.meter.reset()

    def draw_usage(self):
        clients, capacity, _ = self.workers.state()
        if self.reading:
            value = self.reading.percent
            cpu = f"CPU 约 {value}%" if value is not None else "CPU 采样中"
            text = f"已启动 {self.reading.workers} 进程  ·  {cpu}"
        elif clients:
            text = f"{clients} 项共享 · 最多 {capacity} 个进程"
        else:
            text = "所有项目共享 · 按需分配"
        self.usage.configure(text=text)

    def ready(self):
        return [app for app in self.cards if app.sources and not app.busy and not app.output
                and not app.simple.trial and not app.simple.finished and not app.simple.detached_trial
                and not app.cancelling.is_set() and not app.status.get().startswith("任务未完成")
                and app.simple.winfo_manager() and not app.task_lock.locked()]

    def start_ready(self):
        tasks = self.ready()
        for app in tasks:
            try:
                app.simple.run_settings(validate=True)
                if app.simple.use_trial.get():
                    app.simple.selected_count()
                app.worker_count()
            except ValueError as exc:
                self.select(app)
                messagebox.showwarning(tr("请先检查该项目"), tr(str(exc)), parent=self.root)
                return
        for app in tasks:
            self.batch.add(app)
            app.simple.primary()
            if not app.busy:
                self.batch.discard(app)
        self.refresh()

    def add_app(self, app):
        self.serial += 1
        self.cards[app] = ProjectCard(self, app, self.serial)
        self.place_cards()
        self.select(app)

    def new(self):
        from guvstudio.desktop.window import App

        previous = self.active
        app = App(self.root, desk=self)
        if previous:
            app.directory.set(previous.directory.get())
        return app

    def select(self, app):
        if self.active is not app:
            if self.active:
                self.active.host.pack_forget()
            self.active = app
            app.host.pack(fill="both", expand=True)
            app.simple.settings_card.schedule_layout()
            app.simple.data_card.schedule_layout()
        self.refresh()
        self.root.after_idle(lambda: self.reveal(app))

    def reveal(self, app):
        if self.closing or self.active is not app or app not in self.cards:
            return
        item = self.cards[app].frame
        if self.compact:
            start, size, total, view = item.winfo_x(), item.winfo_width(), self.body.winfo_width(), self.canvas.xview
        else:
            start, size, total, view = item.winfo_y(), item.winfo_height(), self.body.winfo_height(), self.canvas.yview
        low, high = view()
        if start < total*low:
            view("moveto", max(0, start-6)/max(total, 1))
        elif start+size > total*high:
            view("moveto", max(0, start+size+6-total*(high-low))/max(total, 1))

    def route_files(self, paths):
        if self.active and not self.closing:
            target = self.new() if self.active.busy else self.active
            target.import_files(paths)

    def review_restored(self, project):
        # Called on the library service thread. Tk interactions stay on the desktop.
        app = self.active
        if self.closing or app is None:
            raise ValueError("请在桌面重新打开取回的项目。")
        app.messages.put(("library_review", project))

    def for_result(self, project):
        # A result never replaces another project's unsaved parameters or its background progress.
        for app in self.cards:
            if app.output and Path(app.output).absolute() == Path(project).absolute():
                self.select(app)
                return app
        current = self.active
        return self.new() if current.busy or current.sources or current.output else current

    def running(self):
        if getattr(self, "library_server", None) and self.library_server.running:
            return True
        return any(a.busy or a.task_lock.locked() or (a.review_server and a.review_server.running)
                   for a in self.cards)

    def remove(self, app, *, ask=True):
        if app not in self.cards or self.closing or app.busy or app.task_lock.locked():
            return False
        if ask and (app.sources or app.output) and not messagebox.askokcancel(
            tr("关闭项目"),
            tr(f"关闭「{self.cards[app].name()}」？已保存的结果会保留。当前输入、临时设置与复核连接将关闭。"),
            parent=self.root,
        ):
            return False
        # A web task can begin while the close confirmation owns the Tk event loop.
        if app not in self.cards or self.closing or app.busy or app.task_lock.locked():
            return False
        if len(self.cards) == 1:
            self.new()
        if app is self.active:
            self.select(next(other for other in self.cards if other is not app))
        self.batch.discard(app)
        self.cards.pop(app).destroy()
        if app.drop:
            self.active.drop, app.drop = app.drop, None
        elif app.drop_timer:
            self.active.enable_drop()
        app.dispose()
        self.place_cards()
        self.refresh()
        return True

    def close(self):
        if self.closing:
            return
        if getattr(self, "library_server", None) and self.library_server.running:
            messagebox.showinfo(
                tr("项目库正在传输"), tr("请等保存或取回完成，或先在项目库中取消传输。"), parent=self.root
            )
            return
        busy = [a for a in self.cards if a.busy or a.review_server and a.review_server.running]
        if busy:
            if messagebox.askyesno(
                tr("仍有项目运行"), tr(f"还有 {len(busy)} 个项目。取消全部正在运行的任务？\n取消完成后可再次关闭窗口。"),
                parent=self.root,
            ):
                for app in busy:
                    if app.busy and app.cancel_available():
                        app.request_cancel()
                    elif app.review_server and app.review_server.running:
                        app.review_server.cancel(app.review_server.job)
            return
        self.closing = True
        if getattr(self, "library_server", None):
            self.library_server.close()
        self.stop_sampling()
        if self.notice:
            self.notice.close()
        if self.pending:
            self.root.after_cancel(self.pending)
            self.pending = None
        for app, card in list(self.cards.items()):
            card.destroy()
            app.dispose()
        self.cards.clear()
        self.active = None
        self.root.destroy()
