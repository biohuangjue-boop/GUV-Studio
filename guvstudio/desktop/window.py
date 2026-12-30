"""Desktop application window."""

import math
import sys
import tkinter as tk
import traceback
import webbrowser
from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock, Thread
from time import monotonic
from tkinter import filedialog, messagebox, ttk

from guvstudio import __version__, updates
from guvstudio.core import models
from guvstudio.core.models import Options
from guvstudio.desktop.dragdrop import attach
from guvstudio.desktop.files import open_local
from guvstudio.desktop.help_text import hint as control_hint
from guvstudio.desktop.intake import dropped_project, inspect_inputs
from guvstudio.desktop.review_compare_ui import PAGE as COMPARE_PAGE
from guvstudio.desktop.review_compare_ui import has_comparison
from guvstudio.desktop.series_order import SequenceDialog
from guvstudio.desktop.strategy_ui import edit_settings, show_comparison
from guvstudio.imaging import sources as source_io
from guvstudio.imaging.media import IMAGE_EXTENSIONS, SUPPORTED_EXTENSIONS
from guvstudio.pipeline import preview as preview_api
from guvstudio.pipeline import runner
from guvstudio.project.share import archive
from guvstudio.project.templates import ICON, VIEWER
from guvstudio.segmentation import boundary as boundaries
from guvstudio.segmentation import centers as center_modes
from guvstudio.segmentation import segment as segmentation_modes

INK = "#112D34"
BG = "#EDF3F4"
WHITE = "#FFFFFF"
TEXT = "#20333A"
MUTED = "#506A72"
ACCENT = "#006C72"
CANCELLABLE = (
    "intake",
    "archive",
    "analysis",
    "preflight",
    "full_project",
    "smart_analysis",
    "review_compare",
    "review_preview",
    "confirmed_stats",
    "simple_trial",
    "simple_full",
    "web_review",
)
WEB_ACTIONS = {"trial": "复核页试跑", "full": "复核页全跑", "confirm": "复核页确认统计", "contour": "轮廓修正与重测"}


class App:
    def __init__(self, root, paths=(), *, desk=None):
        from guvstudio.desktop.projects_dock import ProjectDock

        first = desk is None
        self.region_widths = Options.region_widths
        self.region_caption = tk.StringVar(root, "膜区设置…")
        self.root = root
        self.sources = {}
        self.source_info = {}
        self.output = None
        self.full_project = None
        self.preflight_page = None
        self.live_dialog = None
        self.busy = False
        self.task = None
        self.cancelling = Event()
        self.messages = Queue()
        self.drop = None
        self.review_server = None
        self.update_window = None
        if first:
            updates.cleanup_cache()
        self.disposed = False
        self.stage_count = ""
        self.stage_progress = (0, 1, False)
        self.has_formal = False
        self.loaded_name = ""
        self.task_lock = Lock()
        self.web_job = None
        self.handled_web_job = 0
        self.trial_view = None
        self.started = None
        self.ui_scale = max(1.0, min(2.0, float(root.tk.call("tk", "scaling")) * 0.75))
        if first:
            root.title(f"GUV Studio {__version__} · 囊泡荧光分析")
            width = min(round(1280 * self.ui_scale), root.winfo_screenwidth() - 35)
            height = min(round(840 * self.ui_scale), root.winfo_screenheight() - 90)
            root.geometry(f"{width}x{height}")
            root.minsize(min(round(720 * self.ui_scale), width), min(round(540 * self.ui_scale), height))
            root.configure(bg=BG)
            root.option_add("*Font", ("Microsoft YaHei UI", 10))
            if sys.platform == "win32" and ICON.exists():
                root.iconbitmap(default=str(ICON))
            self.styles()
            desk = ProjectDock(root, self.ui_scale)
        self.desk = desk
        self.host = tk.Frame(desk.stage, bg=BG)
        self.build()
        desk.add_app(self)
        self.poll_timer = root.after(80, self.drain)
        self.drop_timer = root.after(150, self.enable_drop) if first else None
        self.initial_timer = None
        if paths:
            self.initial_timer = root.after(200, lambda: self.import_files(paths))

    def styles(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", font=("Microsoft YaHei UI", 10), background=WHITE, foreground=TEXT)
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=WHITE)
        s.configure("Card.TLabel", background=WHITE)
        s.configure("Hint.TLabel", background=WHITE, foreground=MUTED, font=("Microsoft YaHei UI", 9))
        s.configure("Title.TLabel", background=WHITE, foreground=INK, font=("Microsoft YaHei UI", 13, "bold"))
        s.configure("TButton", padding=(11, 7), background="#E9F1F2", borderwidth=0)
        s.map("TButton", background=[("active", "#D6E9E9")], foreground=[("disabled", "#7F9296")])
        s.configure(
            "Primary.TButton",
            background=ACCENT,
            foreground=WHITE,
            padding=(15, 8),
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        s.map(
            "Primary.TButton",
            background=[("disabled", "#D0E0E1"), ("active", "#00565D")],
            foreground=[("disabled", "#789598")],
        )
        s.configure("Treeview", rowheight=31, fieldbackground=WHITE, borderwidth=0)
        s.configure("TEntry", padding=4, bordercolor="#C6DBDE", lightcolor=WHITE, darkcolor=WHITE)
        s.configure("Treeview.Heading", background="#E8F2F3", borderwidth=0)
        s.map("Treeview", background=[("selected", "#B7E4E6")], foreground=[("selected", INK)])
        s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#E0E9EB", borderwidth=0)

    def show_manual(self, event=None):
        """Open only the bundled manual, regardless of the active project or task."""
        guide = VIEWER / "使用说明.html"
        try:
            if not guide.is_file():
                raise FileNotFoundError(guide)
            open_local(guide)
        except OSError:
            fallback = VIEWER / "阅读说明.md"
            path = guide if guide.is_file() else fallback
            messagebox.showinfo(
                "GUV Studio 使用说明",
                f"无法自动打开说明书。请打开下面的文件，或重新安装完整软件。\n\n{path}",
                parent=self.root,
            )
        return "break"

    def build_strategy_controls(self):
        self.params = {"start_frame": tk.StringVar(value="1")}
        mode_bar = ttk.Frame(self.advanced, style="Card.TFrame", padding=(15, 7, 15, 0))
        mode_bar.pack(fill="x")
        ttk.Label(mode_bar, text="统计模式", style="Card.TLabel").pack(side="left")
        self.cohort_box = ttk.Combobox(
            mode_bar, state="readonly", width=15, values=("固定对照帧", "逐帧全场找球")
        )
        self.cohort_box.current(0)
        self.cohort_box.pack(side="left", padx=(5, 16))
        ttk.Label(mode_bar, text="对照原始帧", style="Card.TLabel").pack(side="left")
        self.reference_entry = ttk.Entry(mode_bar, textvariable=self.params["start_frame"], width=6)
        self.reference_entry.pack(side="left", padx=(5, 16))
        ttk.Label(mode_bar, text="追踪方向", style="Card.TLabel").pack(side="left")
        self.direction_box = ttk.Combobox(
            mode_bar, state="readonly", width=14, values=("从对照帧向后", "对照帧前后双向")
        )
        self.direction_box.current(0)
        self.direction_box.pack(side="left", padx=(5, 0))
        self.cohort_box.bind("<<ComboboxSelected>>", lambda _: self.refresh_sample_mode())
        self.direction_box.bind("<<ComboboxSelected>>", lambda _: self.refresh_sample_mode())
        self.candidate_mode = tk.StringVar(value="multiscale")
        self.segmentation_strategy = tk.StringVar(value="auto_select")
        self.area_boundary = tk.StringVar(value=Options.area_boundary)
        self.center_method = tk.StringVar(value=Options.center_method)
        self.verified_tracking = tk.BooleanVar(value=False)
        self.scale_tracking = tk.BooleanVar(value=Options.scale_tracking)
        self.local_tracking = tk.BooleanVar(value=Options.local_tracking)
        self.sequence_tracking = tk.BooleanVar(value=Options.sequence_tracking)
        self.auto_review = tk.BooleanVar(value=True)
        self.review_change_pct = tk.DoubleVar(value=Options.review_change_pct)
        self.strategy_label = tk.StringVar()
        self.strategy_boxes = {}
        bar = ttk.Frame(self.advanced, style="Card.TFrame", padding=(15, 6, 15, 8))
        bar.pack(fill="x")
        for column, (name, title, choices) in enumerate(
            (
                ("candidate_mode", "找球方法", segmentation_modes.CANDIDATE_MODES),
                ("area_boundary", "计算面积的边界", boundaries.AREA_BOUNDARIES),
                ("segmentation_strategy", "定位轮廓策略", boundaries.STRATEGIES),
                ("center_method", "测量圆心", center_modes.CENTER_METHODS),
            )
        ):
            bar.columnconfigure(column, weight=1, uniform="methods")
            ttk.Label(bar, text=title, style="Card.TLabel").grid(row=0, column=column, sticky="w")
            box = ttk.Combobox(bar, values=list(choices.values()), state="readonly", width=8)
            box.grid(row=1, column=column, sticky="ew", padx=(0, 8))
            setting = getattr(self, name)
            box.bind(
                "<<ComboboxSelected>>",
                lambda event, setting=setting, keys=tuple(choices): setting.set(keys[event.widget.current()]),
            )
            self.strategy_boxes[name] = box
        self.strategy_btn = ttk.Button(bar, text="更多策略设置…", command=lambda: edit_settings(self))
        self.strategy_btn.grid(row=0, column=len(self.strategy_boxes), rowspan=2, sticky="s", padx=(2, 0))
        self.refresh_strategy_label()

    def build(self):
        from guvstudio.desktop.workspace import SimplePanel

        self.advanced = ttk.Frame(self.host)
        hero = tk.Frame(self.advanced, bg=INK, padx=19, pady=6)
        hero.pack(fill="x")
        heading = tk.Frame(hero, bg=INK)
        heading.grid(row=0, column=0, sticky="w")
        tk.Label(heading, text="GUV Studio", bg=INK, fg=WHITE, font=("Segoe UI", 18, "bold")).pack(
            side="left"
        )
        tk.Label(heading, text="旧版格式复现", bg=INK, fg="#A4CED1").pack(side="left", padx=12)
        self.back_simple = ttk.Button(heading, text="返回当前分析", command=self.show_simple)
        self.back_simple.pack(side="left")
        self.manual_button = ttk.Button(heading, text="使用说明", command=self.show_manual, width=0)
        self.manual_button.pack(side="left", padx=(6, 0))
        control_hint(self.manual_button, "打开离线使用说明和 AI 接入指南（F1）。")
        ttk.Button(heading, text="实验记录", command=self.protocol_dialog).pack(side="left", padx=5)
        project_actions = tk.Frame(hero, bg=INK)
        hero.columnconfigure(1, weight=1)
        project_actions.grid(row=0, column=1, sticky="e")
        self.smart_btn = ttk.Button(
            project_actions, text="旧版按尺寸批量…", style="Primary.TButton", command=self.run_smart
        )
        control_hint(
            self.smart_btn, "按尺寸范围批量运行，打开独立的分析结果页。需要试跑或完整复核时，请返回智能分析。"
        )
        self.smart_btn.grid(row=0, column=0, padx=(0, 7))
        self.full_btn = ttk.Button(project_actions, text="旧版全量后筛", command=lambda: self.run(full=True))
        self.full_btn.grid(row=0, column=1, padx=(0, 7))
        self.project_btn = ttk.Button(
            project_actions, text="打开全量项目 / 筛选并导出", command=self.open_project
        )
        self.project_btn.grid(row=0, column=2)
        self.compare_btn = ttk.Button(project_actions, text="复核 / 调参对比", command=self.review_compare)
        self.compare_btn.grid(row=1, column=2, sticky="e", pady=(3, 0))
        tk.Label(
            project_actions,
            text="仅用于复现旧版。新项目请返回当前分析。",
            bg=INK,
            fg="#B9D9DA",
            font=("Microsoft YaHei UI", 9),
        ).grid(row=1, column=0, columnspan=2, sticky="e", padx=(0, 7))

        def arrange_hero(event):
            narrow = event.width < heading.winfo_reqwidth() + project_actions.winfo_reqwidth() + 42
            project_actions.grid(
                row=1 if narrow else 0,
                column=0 if narrow else 1,
                columnspan=2 if narrow else 1,
                sticky="w" if narrow else "e",
            )

        hero.bind("<Configure>", arrange_hero)
        self.build_strategy_controls()

        footer = ttk.Frame(self.advanced, style="Card.TFrame", padding=(15, 7))
        footer.pack(side="bottom", fill="x")
        scroll = ttk.Frame(self.advanced)
        scroll.pack(fill="both", expand=True)
        scroll.rowconfigure(0, weight=1)
        scroll.columnconfigure(0, weight=1)
        viewport = tk.Canvas(scroll, highlightthickness=0, background=BG)
        viewport.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(scroll, orient="vertical", command=viewport.yview)
        horizontal = ttk.Scrollbar(scroll, orient="horizontal", command=viewport.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")

        def update_bar(bar, first, last):
            bar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                bar.grid_remove()
            else:
                bar.grid()

        viewport.configure(
            yscrollcommand=lambda a, b: update_bar(vertical, a, b),
            xscrollcommand=lambda a, b: update_bar(horizontal, a, b),
        )
        body = ttk.Frame(viewport, padding=(15, 10))
        window = viewport.create_window(0, 0, window=body, anchor="nw")

        def layout(event):
            w = max(body.winfo_reqwidth(), viewport.winfo_width())
            h = max(body.winfo_reqheight(), viewport.winfo_height())
            viewport.itemconfigure(window, width=w, height=h)
            viewport.configure(scrollregion=(0, 0, w, h))

        body.bind("<Configure>", layout)
        viewport.bind("<Configure>", layout)

        def scroll_body(event):
            if str(event.widget).startswith(str(viewport) + ".") and not isinstance(
                event.widget, (ttk.Combobox, ttk.Treeview)
            ):
                steps = event.delta if sys.platform == "darwin" else int(event.delta / 120)
                viewport.yview_scroll(-steps, "units")

        self._wheel_binding = self.root.bind("<MouseWheel>", scroll_body, add="+")
        body.columnconfigure(0, weight=5)
        body.columnconfigure(1, weight=4)
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body, style="Card.TFrame", padding=13)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        right = ttk.Frame(body, style="Card.TFrame", padding=13)
        right.grid(row=0, column=1, sticky="nsew")
        ttk.Label(left, text="输入文件", style="Title.TLabel").pack(anchor="w")
        self.drop_panel = tk.Label(
            left, text="拖入图像、视频或图片文件夹", bg="#E7F4F3", fg=ACCENT, bd=0, pady=14, cursor="hand2"
        )
        self.drop_panel.pack(fill="x", pady=(8, 8))
        self.drop_panel.bind("<Button-1>", lambda _: self.browse())
        bar = ttk.Frame(left, style="Card.TFrame")
        bar.pack(fill="x")
        self.browse_btn = ttk.Button(bar, text="添加文件", command=self.browse)
        self.browse_btn.pack(side="left")
        self.sequence_btn = ttk.Button(bar, text="图片序列", command=self.browse_sequence)
        self.sequence_btn.pack(side="left", padx=(5, 0))
        self.folder_input_btn = ttk.Button(bar, text="图片目录", command=self.browse_folder)
        self.folder_input_btn.pack(side="left", padx=(5, 0))
        self.remove_btn = ttk.Button(bar, text="移除", command=self.remove)
        self.remove_btn.pack(side="left", padx=5)
        self.preview_btn = ttk.Button(bar, text="对比分割", command=self.preview)
        self.preview_btn.pack(side="right")
        self.tree = ttk.Treeview(
            left, columns=("source", "field", "frames"), show="headings", height=5, selectmode="browse"
        )
        for key, label, w in [
            ("source", "输入文件或目录", 265),
            ("field", "视野", 53),
            ("frames", "首视野帧数", 85),
        ]:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=w, minwidth=44, stretch=key == "source")
        self.tree.pack(fill="both", expand=True, pady=(8, 8))
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.sync_source())

        title_row = ttk.Frame(left, style="Card.TFrame")
        title_row.pack(fill="x", pady=(3, 4))
        ttk.Label(title_row, text="选中文件的通道与标定", style="Title.TLabel").pack(side="left")
        self.order_btn = ttk.Button(
            title_row, text="帧顺序…", width=0, command=lambda: self.edit_order(self.current)
        )
        source_grid = ttk.Frame(left, style="Card.TFrame")
        source_grid.pack(fill="x")
        source_grid.columnconfigure(1, weight=1)
        self.entries = {}
        for row, (key, label) in enumerate(
            [
                ("egfp", "主定量通道"),
                ("membrane", "定位膜通道"),
                ("z", "Z 层"),
                ("pixel", "像素大小（µm，选填）"),
            ]
        ):
            ttk.Label(source_grid, text=label, style="Card.TLabel").grid(
                row=row, column=0, sticky="w", pady=3, padx=(0, 8)
            )
            if key == "pixel":
                widget = ttk.Entry(source_grid)
                widget.bind("<FocusOut>", lambda _: self.save_source(silent=True))
                widget.bind("<Return>", lambda _: self.save_source())
            else:
                widget = ttk.Combobox(source_grid, state="readonly")
                widget.bind("<<ComboboxSelected>>", lambda _: self.save_source(silent=True))
            widget.grid(row=row, column=1, sticky="ew", pady=3)
            self.entries[key] = widget
        self.file_hint = ttk.Label(
            left, text="每个文件可分别选择通道和 Z 层。", style="Hint.TLabel", wraplength=410
        )
        self.file_hint.pack(anchor="w", pady=(7, 0))
        method_bar = ttk.Frame(left, style="Card.TFrame")
        method_bar.pack(fill="x", pady=(6, 0))
        ttk.Button(method_bar, text="选择定量通道…", command=self.channel_settings).pack(side="left")
        ttk.Label(left, textvariable=self.strategy_label, style="Hint.TLabel", wraplength=430).pack(
            anchor="w", pady=(4, 0)
        )

        ttk.Label(right, text="分析参数", style="Title.TLabel").pack(anchor="w")
        params = ttk.Frame(right, style="Card.TFrame")
        params.pack(fill="x", pady=(7, 4))
        params.columnconfigure(0, weight=1)
        self.enroll_all = tk.BooleanVar(value=False)
        self.was_open = False
        self.fixed_all = False
        self.size_filter = tk.BooleanVar(value=False)
        fields = [
            ("samples", "固定入组数（1–500）", 70, ""),
            ("sample_seed", "原有随机抽样种子", Options.sample_seed, ""),
            ("diameter", "默认检测最小直径", 3.0, "µm / px"),
            ("core", "核心半径比例", 0.53, "0.15–0.80"),
            ("sensitivity", "检测灵敏度", 1.0, "0.65–1.50"),
            ("workers", "总进程上限", Options.workers, f"1–{models.MAX_WORKERS}"),
            ("scene_limit", "最多视野 / 文件", 0, "0 表示全部"),
            ("frame_limit", "最多分析帧数", 0, "0 表示全部"),
            ("interval", "时间间隔覆盖（分钟）", 0, "0 读取时间戳"),
        ]
        for row, (key, title, value, hint) in enumerate(fields):
            var = self.desk.worker_var if key == "workers" else tk.StringVar(self.root, value=str(value))
            self.params[key] = var
            ttk.Label(params, text=title, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=5)
            entry = ttk.Entry(params, textvariable=var, width=9)
            entry.grid(row=row, column=1, padx=5, pady=5)
            if key == "workers":
                # This is a desktop-wide budget. The project dock owns the active control.
                entry.configure(state="readonly")
            if key == "core":
                self.region_btn = ttk.Button(params, text="膜区设置…", command=self.edit_regions)
                self.region_btn.grid(row=row, column=2, sticky="w")
                control_hint(self.region_btn, "按原图像素设置膜区内宽、外宽和与内部的间隔。与智能分析共享。")
            if key == "diameter":
                self.detection_diameter = entry
            if key == "sample_seed":
                self.seed_entry = entry
                self.quality_button = ttk.Button(
                    params, text="转到按质量选球…", command=self.open_quality_selection
                )
                self.quality_button.grid(row=row, column=2, sticky="w")
            if key == "samples":
                self.sample_entry = entry
                self.all_box = ttk.Checkbutton(
                    params, text="最大可能数量", variable=self.enroll_all, command=self.refresh_sample_mode
                )
                self.all_box.grid(row=row, column=2, sticky="w")
            elif key != "sample_seed":
                control_hint(entry, hint)
        range_bar = ttk.Frame(right, style="Card.TFrame")
        range_bar.pack(fill="x", pady=(4, 3))
        self.range_box = ttk.Checkbutton(
            range_bar, text="限制候选尺寸", variable=self.size_filter, command=self.refresh_sample_mode
        )
        self.range_box.pack(side="left")
        self.size_unit = tk.StringVar(value="µm / px")
        self.diameter_entries = []
        for key, title, initial in (("diameter_min", "最小", "3.0"), ("diameter_max", "最大", "0")):
            self.params[key] = tk.StringVar(value=initial)
            ttk.Label(range_bar, text=title, style="Card.TLabel").pack(side="left", padx=(6, 2))
            entry = ttk.Entry(range_bar, width=5, textvariable=self.params[key])
            entry.pack(side="left")
            self.diameter_entries.append(entry)
        ttk.Label(range_bar, textvariable=self.size_unit, style="Hint.TLabel").pack(side="left", padx=4)
        preview_bar = ttk.Frame(right, style="Card.TFrame")
        preview_bar.pack(fill="x", pady=(1, 5))
        self.diameter_preview_btn = ttk.Button(
            preview_bar, text="预览候选大小", command=self.preview_diameter
        )
        self.diameter_preview_btn.pack(side="left")
        control_hint(self.diameter_preview_btn, "旧版预览使用候选估值。按正式统计等效直径筛选，请使用智能分析或复核页。")
        self.fit = tk.BooleanVar(value=True)
        self.fit_box = ttk.Checkbutton(right, text="用当帧图像找回漏检的入组 GUV", variable=self.fit)
        self.fit_box.pack(anchor="w", pady=(5, 9))
        defaults = Options()
        self.params.update(
            {
                key: tk.StringVar(value=str(getattr(defaults, key)))
                for key in ("csv_samples", "csv_diameter", "csv_group")
            }
        )
        export_bar = ttk.Frame(right, style="Card.TFrame")
        export_bar.pack(fill="x", pady=(0, 6))
        ttk.Button(export_bar, text="参考 CSV 设置", command=self.reference_settings).pack(side="left")
        self.reference_status = tk.StringVar()
        ttk.Label(export_bar, textvariable=self.reference_status, style="Hint.TLabel").pack(
            side="left", padx=(8, 0)
        )
        self.mode_note = tk.StringVar()
        self.refresh_sample_mode()
        control_hint(self.cohort_box, self.mode_note.get)
        ttk.Label(right, text="输出位置", style="Title.TLabel").pack(anchor="w", pady=(11, 6))
        out_box = ttk.Frame(right, style="Card.TFrame")
        out_box.pack(fill="x")
        self.directory = tk.StringVar(value=str(Path.home() / "Documents" / "GUV分析结果"))
        ttk.Entry(out_box, textvariable=self.directory).pack(side="left", fill="x", expand=True)
        ttk.Button(out_box, text="选择", command=self.choose_dir).pack(side="right", padx=(5, 0))

        self.status = tk.StringVar(value="等待添加数据")
        ttk.Label(footer, textvariable=self.status, style="Hint.TLabel", wraplength=910).pack(anchor="w")
        self.progress = ttk.Progressbar(footer, mode="determinate")
        self.progress.pack(fill="x", pady=(5, 8))
        buttons = ttk.Frame(footer, style="Card.TFrame")
        buttons.pack(fill="x")
        actions = ttk.Frame(buttons, style="Card.TFrame")
        results = ttk.Frame(buttons, style="Card.TFrame")
        actions.grid(row=0, column=0, sticky="w")
        buttons.columnconfigure(1, weight=1)

        def arrange_buttons(_=None):
            narrow = actions.winfo_reqwidth() + results.winfo_reqwidth() + 10 > buttons.winfo_width()
            results.grid(
                row=1 if narrow else 0,
                column=0 if narrow else 1,
                columnspan=2 if narrow else 1,
                sticky="e",
                pady=(3 if narrow else 0, 0),
            )

        buttons.bind("<Configure>", arrange_buttons)
        self.run_btn = ttk.Button(
            actions, text="按旧版格式运行", width=0, command=self.run
        )
        self.run_btn.pack(side="left")
        self.preflight_btn = ttk.Button(actions, text="实时预看3帧", width=0, command=self.live_preview)
        self.preflight_btn.pack(side="left", padx=(5, 0))
        self.report_btn = ttk.Button(actions, text="导出三帧报告", width=0, command=self.preflight)
        self.report_btn.pack(side="left", padx=(5, 0))
        self.cancel_btn = ttk.Button(
            actions, text="取消", width=0, command=self.request_cancel, state="disabled"
        )
        self.cancel_btn.pack(side="left", padx=5)
        self.reopen_preflight = ttk.Button(
            actions, text="重开报告", width=0, command=lambda: webbrowser.open(self.preflight_page.as_uri())
        )
        self.zip_btn = ttk.Button(results, text="打包结果 ZIP", width=0, command=self.pack, state="disabled")
        self.zip_btn.pack(side="right")
        self.open_btn = ttk.Button(
            results, text="打开复核页面", width=0, command=self.open_result, state="disabled"
        )
        self.open_btn.pack(side="right", padx=(0, 5))
        self.folder_btn = ttk.Button(
            results, text="结果文件夹", width=0, command=self.open_folder, state="disabled"
        )
        self.folder_btn.pack(side="right", padx=(0, 5))
        actions.bind("<Configure>", arrange_buttons)
        arrange_buttons()
        self.simple = SimplePanel(self)
        self.show_simple()

    def show_simple(self):
        if self.busy:
            return
        if self.advanced.winfo_ismapped():
            try:
                self.save_source()
            except ValueError as exc:
                messagebox.showwarning("请检查数据设置", str(exc), parent=self.root)
                return
        self.advanced.pack_forget()
        self.simple.pack(fill="both", expand=True)
        self.simple.sync_sources()
        self.simple.sync_controls()
        return True

    def open_quality_selection(self):
        from guvstudio.selection.best_tracks import validate_limit
        from guvstudio.selection.diameter_preview import validate_range

        if self.busy:
            return
        try:
            n = validate_limit(int(self.params["samples"].get()))
            ref = int(self.params["start_frame"].get())
            if ref < 1:
                raise ValueError("对照帧从 1 开始")
            limits = (
                validate_range(self.params["diameter_min"].get(), self.params["diameter_max"].get())
                if self.size_filter.get()
                else (0, 0)
            )
        except ValueError as exc:
            messagebox.showwarning("请检查固定数量、对照帧和直径范围", str(exc), parent=self.root)
            return
        if not self.show_simple():
            return
        if not self.simple.more.winfo_manager():
            self.simple.toggle_more()
        self.simple.limit_value.set(str(n))
        self.simple.limit_enabled.set(True)
        self.simple.reference_frames = {}
        self.simple.reference_frame = ref
        self.simple.scope_mode = "reference"
        self.simple.show_scope()
        self.simple.update_advanced_hint()
        for unit in self.simple.units:
            for var, value in zip(self.simple.ranges[unit], limits):
                var.set(f"{value:g}" if value else "")
        self.status.set(
            f"按整段质量选球 · 对照第 {ref} 帧，每个视野最多 {n} 个编号。可先试跑，随后按全段证据重排。"
        )

    def show_advanced(self):
        """Edit the current smart run. Never open a second analysis workspace."""
        if self.busy:
            return
        from guvstudio.desktop.smart_settings_ui import edit

        if not self.sources:
            # A reopened project can have a saved recipe but no local raw input.
            # Edit that recipe in the same review page, never the empty input form.
            trial = self.simple.detached_trial
            if trial or self.simple.finished:
                return self.open_simple_page(
                    trial or self.simple.finished, review=bool(trial), expert=True
                )
        dialog = getattr(self, "advanced_settings", None)
        if dialog is not None and dialog.winfo_exists():
            dialog.lift()
            dialog.focus_set()
            return dialog
        self.advanced_settings = edit(self.simple)
        return self.advanced_settings

    def open_legacy_tools(self):
        """Explicit compatibility route for reproduction of historical projects."""
        if not self.busy:
            selected = self.simple.source_tree.selection()
            if selected and self.tree.exists(selected[0]):
                self.tree.selection_set(selected[0])
                self.tree.see(selected[0])
                self.sync_source()
            self.simple.pack_forget()
            self.advanced.pack(fill="both", expand=True)

    def protocol_dialog(self, file=None, project=None):
        if self.busy:
            return
        from guvstudio.desktop.protocol import ProtocolDialog

        try:
            self.save_source()
            return ProtocolDialog(self, file, project)
        except ValueError as exc:
            messagebox.showwarning("请核对图像", str(exc), parent=self.root)

    def ready(self):
        from guvstudio.records.submission import require_sources

        if not self.sources:
            return True
        try:
            require_sources(list(self.sources.values()))
            return True
        except (ValueError, OSError) as exc:
            self.status.set(str(exc))
            self.protocol_dialog()
            return False

    def can_open(self, project):
        from guvstudio.records.submission import project_id

        try:
            project_id(project)
            return True
        except ValueError:
            if messagebox.askyesno("需要实验记录", "没有可用的已提交版本。旧项目需先载入对应原图并补录 PDF。现在补录？", parent=self.root):
                self.protocol_dialog(project=project)
            return False

    def open_simple_page(self, project, review=False, query=None, page=None, *, expert=False):
        from guvstudio.review.session import DesktopReviewServer

        try:
            if self.review_server is None:
                self.review_server = DesktopReviewServer(
                    activity=lambda state: self.messages.put(("web_activity", state)),
                    task_lock=self.task_lock,
                    workers=self.desk.workers,
                )
                self.review_server.on_draft = lambda path, value: self.messages.put(
                    ("web_draft", path, value)
                )
            target = page or ("GUV预览.html" if review else "单球原图与轨迹.html")
            if expert:
                fragment = "expert-controls" if review else "review-expert"
                return self.review_server.open(project, page=target, query=query, fragment=fragment)
            return self.review_server.open(project, page=target, query=query)
        except (ValueError, OSError, RuntimeError, webbrowser.Error) as exc:
            self.status.set("结果已保留 · 可从「打开项目」重试")
            messagebox.showerror("无法打开分析结果", f"{exc}\n\n项目位置\n{project}", parent=self.root)

    def open_projects(self):
        from guvstudio.desktop.projects import ProjectBrowser

        dialog = getattr(self, "project_browser", None)
        if dialog is not None and dialog.winfo_exists():
            dialog.lift()
            dialog.focus_set()
            return
        self.project_browser = ProjectBrowser(
            self.root, Path(self.directory.get()).expanduser(), self.browse_simple_project,
            legacy_tools=lambda: (self.desk.new() if self.busy else self).open_legacy_tools(),
        )

    def browse_simple_project(self, folder=None, *, routed=False):
        previous = Path(self.directory.get()).expanduser()
        folder = folder or filedialog.askdirectory(
            parent=self.root,
            title="打开 GUV 结果目录",
            mustexist=True,
            initialdir=str(previous) if previous.is_dir() else None,
        )
        if not folder:
            return
        from guvstudio.project.manifest import project_location

        project, formal = project_location(folder)
        if not routed:
            target = self.desk.for_result(project)
            if target is not self:
                return target.browse_simple_project(folder, routed=True)
        if self.busy or not self.can_open(project):
            return
        if (project / "data/study.js").is_file() and (project / "GUV预览.html").is_file():
            from guvstudio.project.manifest import saved_simple_config

            config = saved_simple_config(project) or {}
            if config and (project / "单球原图与轨迹.html").is_file():
                trial = config.get("stage") == "trial" or bool(config.get("trialFrames"))
                self.accept_project(project, trial)
                self.simple.sync_controls()
                page = (
                    "正式统计/index.html" if formal and (project / "正式统计/index.html").is_file() else None
                )
                self.status.set(f"已打开{'试跑' if trial else '复核'} · {project.name}")
                self.open_simple_page(project, review=trial, page=page)
                return
        if (project / "index.html").is_file():
            self.output = project
            webbrowser.open((project / "index.html").resolve().as_uri())
            self.status.set(f"已打开已有结果 · {project}")
        else:
            messagebox.showwarning(
                "请选择结果目录", "请选择包含 index.html 或 data/study.js 的 GUV 项目目录。", parent=self.root
            )

    def accept_project(self, project, trial):
        """Keep the active project in sync for both manual opens and browser jobs."""
        self.output = project
        if not self.sources:
            from guvstudio.project.manifest import inspect_project

            try:
                summary = inspect_project(project)
                self.loaded_name = summary.display_name if summary else ""
                self.loaded_summary = summary
            except (OSError, ValueError):
                self.loaded_name = ""
                self.loaded_summary = None
        self.full_project = None if trial else project
        self.trial_view = None
        self.simple.detached_trial = None
        if not trial:
            self.simple.finished = project
            self.simple.saved_run = None
            self.simple.adopt_browser_run(project, trial=False)
        elif self.sources:
            self.load_trial(project)
        else:
            self.simple.detached_trial = project
            self.simple.finished = self.simple.saved_run = None

    def enable_drop(self):
        self.drop_timer = None
        try:
            self.drop = attach(self.root, self.desk.route_files)
        except Exception:
            self.drop_panel.configure(text="点击添加显微图像或视频\n也可用图片序列与图片目录按钮")
            self.simple.drop_available = False
            self.simple.sync_sources()

    def browse(self, *, series=None):
        patterns = " ".join("*" + s for s in sorted(SUPPORTED_EXTENSIONS))
        files = filedialog.askopenfilenames(
            parent=self.root,
            title="选择独立分析的图片" if series is False else "选择数据（同一文件夹内按序列名与帧号分组）",
            filetypes=[("可分析数据", patterns), ("所有文件", "*.*")],
        )
        self.import_files(files, series=series)

    def browse_sequence(self):
        patterns = " ".join("*" + s for s in sorted(IMAGE_EXTENSIONS))
        files = filedialog.askopenfilenames(
            parent=self.root, title="选择组成同一序列的图片", filetypes=[("图片", patterns)]
        )
        self.import_files(files, series=True)

    def browse_folder(self):
        path = filedialog.askdirectory(parent=self.root, title="选择包含连续图片的目录", mustexist=True)
        if path:
            self.import_files([path])

    def import_files(self, files, series=None):
        """Desktop input callbacks never enumerate an acquisition on the Tk thread."""
        if self.busy or not files:
            return
        if len(files) == 1 and Path(files[0]).suffix.lower() == ".pdf":
            return self.protocol_dialog(files[0])
        project = dropped_project(files)
        if project:
            return self.browse_simple_project(project)
        if self.output and not self.sources:
            return self.desk.new().import_files(files, series)
        self.cancelling.clear()
        self.status.set("正在读取数据…")
        self.spawn(
            "intake",
            lambda: inspect_inputs(
                files,
                series,
                lambda i, n, msg: self.messages.put(("progress", i, n, msg)),
                self.cancelling.is_set,
            ),
        )

    def add(self, files, series=None):
        """Synchronous entry for programmatic callers."""
        if self.busy or not files:
            return
        self.finish_intake(*inspect_inputs(files, series))

    def finish_intake(self, records, errors):
        uncertain = [info for info in records if info.needs_order_confirmation]
        if uncertain:
            examples = [
                f"{info.path.name} · {len(info.files)} 张 · {info.files[0].name} → {info.files[-1].name}"
                for info in uncertain[:4]
            ]
            if len(uncertain) > 4:
                examples.append(f"另有 {len(uncertain) - 4} 组")
            combine = messagebox.askyesnocancel(
                "确认图片顺序",
                "以下图片没有明确的帧号，要按文件名顺序组成连续序列吗？\n导入后可点「帧顺序」调整。\n"
                + "\n".join(examples)
                + "\n\n是：每个文件夹各组成一段序列\n否：每张单独分析\n取消：本次全部不导入",
                default=messagebox.CANCEL,
                parent=self.root,
            )
            if combine is None:
                self.status.set("已取消载入")
                return
            if not combine:
                def separate():
                    keep, issues = [], list(errors)
                    for record in records:
                        if record.needs_order_confirmation:
                            images, skipped = inspect_inputs(
                                record.files, series=False, stopped=self.cancelling.is_set
                            )
                            keep.extend(images)
                            issues.extend(skipped)
                        else:
                            keep.append(record)
                    return keep, issues

                self.spawn("intake", separate)
                return
        before = len(self.sources)
        refreshed = 0
        last = None
        for info in records:
            # The same sequence can be supplied as a folder or as a list of files.
            key = info.key
            if info.files:
                key = next((k for k, old in self.source_info.items() if old.files == info.files), key)
            if (
                key not in self.sources
                or key not in self.source_info
                or self.source_info[key].revision != info.revision
            ):
                values = (info.name, len(info.scenes), info.count(info.source))
                if key in self.sources:
                    # Same names can point to a repaired or newly acquired series.
                    # Invalidate cached trials and contour parents even if channels match.
                    self.simple.source_signature = ()
                    self.tree.item(key, values=values)
                    refreshed += 1
                else:
                    self.tree.insert("", "end", iid=key, values=values)
                self.sources[key] = info.source
                self.source_info[key] = info if info.key == key else replace(info, key=key)
            last = key
        if last:
            self.tree.selection_set(last)
            self.tree.focus(last)
            self.tree.see(last)
            self.sync_source()
            self.simple.source_tree.selection_set(last)
            self.simple.source_tree.see(last)
            self.simple.show_locator_channel()
            added = len(self.sources) - before
            if refreshed:
                self.status.set(f"原图已更换 · 更新 {refreshed} 份 · 共 {len(self.sources)} 份")
            else:
                summary = f"已添加 {added} 份数据 · 共 {len(self.sources)} 份" if added else "这份数据已在列表中"
                notes = [info.sequence_note for info in records if info.sequence_note and len(info.files) <= 1]
                if notes:
                    summary += " · " + notes[0]
                elif len(records) > 1 and any(len(info.files) > 1 for info in records):
                    summary += " · 已按目录与序列分开，点击各行核对起止图片"
                self.status.set(summary)
        if errors:
            if not last:
                self.status.set("未能载入数据 · 可重新选择文件")
            lines = errors[:6]
            if len(errors) > len(lines):
                lines.append(f"还有 {len(errors) - len(lines)} 个文件无法载入")
            messagebox.showerror("文件无法添加", "\n".join(lines), parent=self.root)

    def metadata(self, key):
        return self.source_info.get(key) or source_io.source_data(self.sources[key])

    def labels_for(self, key):
        data = self.metadata(key)
        from guvstudio.imaging.brightfield import label

        bf = getattr(self.sources.get(key), "brightfield", None)
        return {
            i: f"{i + 1} · {label(data.channel_names[i]) if i == bf else data.channel_names[i]}"
            for i in data.channels
        }

    def edit_order(self, key):
        source = self.sources.get(key)
        if self.busy or source is None or len(source.files or ()) < 2:
            return
        if self.advanced.winfo_ismapped():
            try:
                self.save_source()
            except ValueError as exc:
                messagebox.showwarning("请检查数据设置", str(exc), parent=self.root)
                return
            source = self.sources[key]
        files = SequenceDialog(self.root, source.files).show()
        if not files or files == source.files or self.busy or self.sources.get(key) != source:
            return
        self.sources[key] = replace(source, files=files)
        self.tree.selection_set(key)
        self.sync_source()
        self.simple.source_tree.selection_set(key)
        self.simple.show_locator_channel()
        self.status.set("已更新帧顺序 · " + self.simple.source_detail.get())

    def sync_source(self):
        selected = self.tree.selection()
        if not selected:
            self.order_btn.pack_forget()
            self.current = None
            self.size_unit.set("µm / px")
            for name, control in self.entries.items():
                if name == "pixel":
                    control.delete(0, "end")
                else:
                    control.set("")
            if hasattr(self, "simple"):
                self.simple.sync_sources()
            return
        key = selected[0]
        self.current = key
        source = self.sources[key]
        if len(source.files or ()) > 1:
            self.order_btn.pack(side="right")
        else:
            self.order_btn.pack_forget()
        data = self.metadata(key)
        names = self.labels_for(key)
        self.entries["egfp"].configure(values=list(names.values()))
        self.entries["egfp"].set(names[source.egfp])
        self.entries["membrane"].configure(values=["无", *names.values()])
        self.entries["membrane"].set(names.get(source.membrane, "无"))
        self.entries["z"].configure(values=[str(z) for z in data.z])
        self.entries["z"].set(str(source.z))
        self.entries["pixel"].delete(0, "end")
        if source.pixel_um:
            self.entries["pixel"].insert(0, str(source.pixel_um))
        self.update_file_hint(data, source)

    def update_file_hint(self, data, source):
        channels = source_io.quant_channels(data, source)
        units = f"尺寸 {source_io.spatial_unit(source)} · 强度 {source_io.signal_unit(data)}"
        label = f"{getattr(data, 'kind', 'CZI')} · {len(channels)} 个定量通道 · {units}。"
        if getattr(data, "kind", None) == "图片序列":
            order = (
                data.detail(source)
                if hasattr(data, "detail")
                else f"{data.files[0].name} → {data.files[-1].name}"
            )
            label += f"\n{len(data.files)} 帧 · {order}"
        self.file_hint.configure(text=label)
        self.size_unit.set(source_io.spatial_unit(source))
        if hasattr(self, "simple"):
            self.simple.sync_sources()

    def save_source(self, silent=False):
        key = getattr(self, "current", None)
        if key is None or key not in self.sources:
            return
        names = {label: i for i, label in self.labels_for(key).items()}
        try:
            setting = self.entries["pixel"].get().strip()
            pixel = float(setting) if setting else None
            if pixel is not None and (not math.isfinite(pixel) or pixel <= 0):
                raise ValueError("输入正数，或留空以像素为单位")
            egfp = names[self.entries["egfp"].get()]
            membrane = names.get(self.entries["membrane"].get())
            z = int(self.entries["z"].get())
            self.sources[key] = replace(self.sources[key], egfp=egfp, membrane=membrane, z=z, pixel_um=pixel)
            data = self.metadata(key)
            frames = (
                data.count(self.sources[key])
                if key in self.source_info
                else len(data.times(data.scenes[0], z, source_io.tracking_channel(self.sources[key])))
            )
            self.tree.set(key, "frames", frames)
            self.update_file_hint(data, self.sources[key])
        except Exception as exc:
            if silent:
                return
            raise ValueError(f"请检查通道和像素大小 · {exc}") from exc

    def remove(self):
        if self.busy:
            return
        for key in self.tree.selection():
            self.sources.pop(key, None)
            self.source_info.pop(key, None)
            self.tree.delete(key)
        self.sync_source()
        self.status.set(f"已添加 {len(self.sources)} 个数据源")

    def channel_settings(self):
        if self.busy:
            return
        key = getattr(self, "current", None)
        if key not in self.sources:
            messagebox.showwarning("选择定量通道", "请先选中输入数据。", parent=self.root)
            return
        try:
            self.save_source()
        except ValueError as exc:
            messagebox.showwarning("请检查文件设置", str(exc), parent=self.root)
            return
        source = self.sources[key]
        data = self.metadata(key)
        selected = source_io.quant_channels(data, source)
        dialog = tk.Toplevel(self.root)
        dialog.title("选择定量通道")
        dialog.transient(self.root)
        panel = ttk.Frame(dialog, style="Card.TFrame", padding=16)
        panel.pack(fill="both", expand=True)
        ttk.Label(
            panel,
            text="按输入的通道名称导出像素强度。RGB 图像按颜色分通道。",
            style="Card.TLabel",
            wraplength=380,
        ).pack(anchor="w", pady=(0, 6))
        listbox = tk.Listbox(
            panel, selectmode="multiple", exportselection=False, height=min(len(data.channels), 12), width=44
        )
        names = self.labels_for(key)
        for i, channel in enumerate(data.channels):
            listbox.insert("end", names[channel] + ("（主定量）" if channel == source.egfp else ""))
            if channel in selected:
                listbox.selection_set(i)
        listbox.pack(fill="both", expand=True)

        def save():
            chosen = tuple(data.channels[i] for i in listbox.curselection())
            self.sources[key] = replace(source, channels=chosen)
            self.sync_source()
            dialog.destroy()

        ttk.Button(panel, text="保存定量通道", style="Primary.TButton", command=save).pack(
            anchor="e", pady=(8, 0)
        )
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()

    def show_reference_settings(self):
        rows = self.params["csv_samples"].get()
        label = (
            f"{rows} 行/帧"
            if rows != "0"
            else ("跟随视野全部入组数" if self.enroll_all.get() else "跟随目标样本数")
        )
        if rows == "0" and self.cohort_mode() == "all_frames":
            label = "跟随各帧定位数"
        self.reference_status.set(f"{label} · Group {self.params['csv_group'].get()}")

    def cohort_mode(self):
        if self.cohort_box.current() == 1:
            return "all_frames"
        return "reference" if self.direction_box.current() == 1 else "forward"

    def refresh_sample_mode(self):
        mode = self.cohort_mode()
        open_field = mode == "all_frames"
        if open_field != self.was_open:
            if open_field:
                self.fixed_all = self.enroll_all.get()
                self.enroll_all.set(True)
            else:
                self.enroll_all.set(self.fixed_all)
            self.was_open = open_field
        self.cohort_box.configure(state="disabled" if self.busy else "readonly")
        self.direction_box.configure(state="disabled" if self.busy or open_field else "readonly")
        self.reference_entry.configure(state="disabled" if self.busy or open_field else "normal")
        self.sample_entry.configure(state="disabled" if self.busy or self.enroll_all.get() else "normal")
        self.seed_entry.configure(state="disabled" if self.busy or self.enroll_all.get() else "normal")
        self.quality_button.configure(state="disabled" if self.busy or self.enroll_all.get() else "normal")
        self.all_box.configure(state="disabled" if self.busy or open_field else "normal")
        self.detection_diameter.configure(
            state="disabled" if self.busy or self.size_filter.get() else "normal"
        )
        self.range_box.configure(state="disabled" if self.busy else "normal")
        for entry in self.diameter_entries:
            entry.configure(state="normal" if self.size_filter.get() and not self.busy else "disabled")
        self.diameter_preview_btn.configure(state="disabled" if self.busy else "normal")
        self.fit_box.configure(state="disabled" if self.busy or open_field else "normal")
        self.mode_note.set(
            {
                "forward": "只在对照帧选球，从该帧向后找同一编号。",
                "reference": "只在对照帧选球，并在前后两侧寻找这组编号。结果按原始时间排序。",
                "all_frames": "从首帧开始逐帧检测全场候选并一对一关联。新出现的球可获得新编号。",
            }[mode]
        )
        self.refresh_strategy_label()
        self.show_reference_settings()

    def reference_settings(self):
        if self.busy:
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("参考 CSV 设置")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        panel = ttk.Frame(dialog, style="Card.TFrame", padding=16)
        panel.pack(fill="both", expand=True)
        settings = [
            ("csv_samples", "每帧行数", "0 跟随当前模式的样本数，逐帧全场时跟随各帧定位数。默认 60"),
            ("csv_diameter", "圆形测量区直径（µm）", "默认 4.418426007"),
            ("csv_group", "Group", "本次分析的组编号，默认 1"),
        ]
        inputs = {}
        for row, (key, title, hint) in enumerate(settings):
            ttk.Label(panel, text=title, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=4)
            entry = ttk.Entry(panel, width=14)
            entry.insert(0, self.params[key].get())
            entry.grid(row=row, column=1, padx=8, pady=4)
            ttk.Label(panel, text=hint, style="Hint.TLabel").grid(row=row, column=2, sticky="w")
            inputs[key] = entry
        ttk.Label(
            panel, text="Name 使用软件的 GUV 编号。缺测时保留编号，强度列留空。", style="Hint.TLabel"
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 8))

        def save():
            try:
                values = dict(
                    csv_samples=int(inputs["csv_samples"].get()),
                    csv_diameter=float(inputs["csv_diameter"].get()),
                    csv_group=int(inputs["csv_group"].get()),
                )
                Options(**values).validate()
            except ValueError:
                messagebox.showwarning(
                    "请检查 CSV 参数",
                    "行数需在 0–500，直径需在 0.1–250 µm，Group 需为 1–99999 的整数。",
                    parent=dialog,
                )
                return
            for key, value in values.items():
                self.params[key].set(str(value))
            self.show_reference_settings()
            dialog.destroy()

        ttk.Button(panel, text="保存", command=save, style="Primary.TButton").grid(
            row=4, column=2, sticky="e"
        )
        ttk.Button(panel, text="取消", command=dialog.destroy).grid(row=4, column=1, sticky="e")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Return>", lambda _: save())
        dialog.grab_set()
        inputs["csv_samples"].focus_set()

    def refresh_strategy_label(self):
        self.strategy_boxes["candidate_mode"].set(
            segmentation_modes.CANDIDATE_MODES[self.candidate_mode.get()]
        )
        self.strategy_boxes["segmentation_strategy"].set(
            boundaries.STRATEGIES[self.segmentation_strategy.get()]
        )
        self.strategy_boxes["area_boundary"].set(boundaries.AREA_BOUNDARIES[self.area_boundary.get()])
        self.strategy_boxes["center_method"].set(center_modes.CENTER_METHODS[self.center_method.get()])
        self.strategy_label.set(
            " · ".join(
                name
                for name, flag in (
                    ("双向寻回", self.verified_tracking),
                    ("尺度自适应追踪", self.scale_tracking),
                    ("原位邻域寻回", self.local_tracking),
                    ("整段连续追踪", self.sequence_tracking),
                    ("自动复核", self.auto_review),
                )
                if flag.get()
            )
        )
        if self.cohort_mode() == "all_frames":
            self.strategy_label.set("逐帧全场检测 · 一对一关联")

    def set_regions(self, widths):
        from guvstudio.measurement.region_signal import normalize

        self.region_widths = normalize(widths)
        self.region_caption.set("膜区 · 内 %g 外 %g 间隔 %g px" % self.region_widths)

    def edit_regions(self):
        if self.busy:
            return
        from guvstudio.measurement.region_signal import DEFAULT, normalize

        win = tk.Toplevel(self.root)
        win.title("膜区与内部荧光")
        win.transient(self.root)
        win.resizable(False, False)
        box = ttk.Frame(win, padding=18)
        box.pack(fill="both")
        fields = []
        note = tk.StringVar(win)

        def update(*_):
            try:
                a, b, g = normalize([float(x.get()) for x in fields])
                note.set(f"膜区总宽 {a + b:g} px · 内部距轮廓超过 {a + g:g} px")
                save.configure(state="normal")
            except ValueError:
                note.set("请填 0–20 的半像素倍数，内外宽不能同时为 0。")
                save.configure(state="disabled")

        def accept():
            if save.instate(["disabled"]):
                return
            self.set_regions([float(x.get()) for x in fields])
            win.destroy()
            self.simple.setting_changed()

        def reset():
            for x, v in zip(fields, DEFAULT):
                x.set(str(v))

        ttk.Label(box, text="沿每帧实测轮廓取样 · 原图像素").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
        )
        for i, (name, n) in enumerate(zip(("向内宽度", "向外宽度", "与内部的间隔"), self.region_widths), 1):
            v = tk.StringVar(win, str(n))
            fields.append(v)
            ttk.Label(box, text=name).grid(row=i, column=0, sticky="w", pady=5)
            ttk.Spinbox(box, from_=0, to=20, increment=0.5, textvariable=v, width=7).grid(
                row=i, column=1, padx=10
            )
            ttk.Label(box, text="px").grid(row=i, column=2, sticky="w")
        ttk.Label(box, textvariable=note, width=44).grid(row=4, column=0, columnspan=3, sticky="w", pady=8)
        ttk.Button(box, text="恢复默认", command=reset).grid(row=5, column=0, sticky="w")
        save = ttk.Button(box, text="确定", style="Primary.TButton", command=accept)
        save.grid(row=5, column=1, columnspan=2, sticky="e")
        for v in fields:
            v.trace_add("write", update)
        update()
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Return>", lambda e: accept())
        win.grab_set()
        self.root.wait_window(win)

    def worker_count(self):
        try:
            value = int(self.params["workers"].get())
        except ValueError:
            raise ValueError(f"并行进程数请输入 1–{models.MAX_WORKERS} 的整数") from None
        return models.validate_workers(value)

    def options(self, full=False):
        ints = {
            "start_frame",
            "samples",
            "sample_seed",
            "workers",
            "frame_limit",
            "scene_limit",
            "csv_samples",
            "csv_group",
        }
        values = {}
        mode = "all_frames" if full else self.cohort_mode()
        for key, var in self.params.items():
            if full and key in (
                "start_frame",
                "samples",
                "scene_limit",
                "frame_limit",
                "diameter",
                "diameter_min",
                "diameter_max",
            ):
                continue
            if mode == "all_frames" and key == "start_frame":
                values[key] = 1
                continue
            if (key in {"diameter_min", "diameter_max"} and not self.size_filter.get()) or (
                key == "diameter" and self.size_filter.get()
            ):
                continue
            if key == "samples" and self.enroll_all.get():
                # The fixed count only anchors existing numbers in all-candidate mode.
                try:
                    count = int(var.get())
                except ValueError:
                    count = Options.samples
                values[key] = count if 1 <= count <= 500 else Options.samples
                continue
            if key == "sample_seed" and (full or self.enroll_all.get()):
                try:
                    seed = int(var.get())
                except ValueError:
                    seed = Options.sample_seed
                values[key] = seed if 0 <= seed <= 2**32 - 1 else Options.sample_seed
                continue
            try:
                values[key] = (int if key in ints else float)(var.get())
            except ValueError as exc:
                raise ValueError("分析参数中有空白或无效数字") from exc
        opt = Options(
            **values,
            region_widths=self.region_widths,
            fit_membrane=self.fit.get(),
            candidate_mode=self.candidate_mode.get(),
            verified_tracking=self.verified_tracking.get(),
            scale_tracking=self.scale_tracking.get(),
            local_tracking=self.local_tracking.get(),
            sequence_tracking=self.sequence_tracking.get(),
            auto_review=self.auto_review.get(),
            review_change_pct=self.review_change_pct.get(),
            segmentation_strategy=self.segmentation_strategy.get(),
            center_method=self.center_method.get(),
            area_boundary=self.area_boundary.get(),
            enroll_all=full or self.enroll_all.get(),
            cohort_mode=mode,
            size_filter=not full and self.size_filter.get(),
        )
        opt.validate()
        return opt

    def choose_dir(self):
        path = filedialog.askdirectory(parent=self.root, title="选择输出目录")
        if path:
            self.directory.set(path)

    def preview_diameter(self):
        if self.busy:
            return
        try:
            self.save_source()
            if not self.ready():
                return
            source = self.sources.get(getattr(self, "current", None))
            if not source:
                raise ValueError("请先选中输入数据")
            options = self.options()
        except ValueError as exc:
            messagebox.showwarning("请检查参数", str(exc), parent=self.root)
            return
        from guvstudio.desktop.diameter_dialog import DiameterDialog
        from guvstudio.selection.diameter_preview import validate_range

        if not options.size_filter:
            try:
                low, high = validate_range(
                    self.params["diameter_min"].get(), self.params["diameter_max"].get()
                )
            except ValueError:
                low, high = options.diameter_min, options.diameter_max
            options = replace(options, diameter_min=low, diameter_max=high)

        def apply(low, high):
            self.params["diameter_min"].set(str(low))
            self.params["diameter_max"].set(str(high))
            self.size_filter.set(True)
            self.refresh_sample_mode()

        return DiameterDialog(self.root, source, options, apply)

    def set_busy(self, task=None):
        self.busy = bool(task)
        if task:
            self.trial_view = None
            self.started = monotonic()
            self.stage_count = ""
        self.refresh_sample_mode()
        self.task = task
        for b in (
            self.browse_btn,
            self.order_btn,
            self.sequence_btn,
            self.folder_input_btn,
            self.remove_btn,
            self.preview_btn,
            self.run_btn,
            self.region_btn,
            self.strategy_btn,
            self.preflight_btn,
            self.report_btn,
            self.smart_btn,
            self.full_btn,
            self.project_btn,
            self.compare_btn,
        ):
            b.configure(state="disabled" if task else "normal")
        for box in self.strategy_boxes.values():
            box.configure(state="disabled" if task else "readonly")
        self.cancel_btn.configure(state="normal" if task in CANCELLABLE else "disabled")
        self.reopen_preflight.configure(state="disabled" if task else "normal")
        for b in (self.folder_btn, self.zip_btn):
            b.configure(state="normal" if self.output and not task else "disabled")
        has_review = self.output and (has_comparison(self.output) or (self.output / "index.html").is_file())
        self.open_btn.configure(state="normal" if has_review and not task else "disabled")
        if task:
            self.draw_progress(0, 1)
        self.back_simple.configure(state="disabled" if task else "normal")
        self.simple.sync_controls(reset_progress=bool(task))
        self.simple.show_elapsed(self.started, self.busy)

    def begin_native(self, task):
        if self.busy or not self.task_lock.acquire(blocking=False):
            self.status.set("已有任务正在运行，请等待完成后再开始")
            return False
        # A short web job can finish between two Tk ticks. Let the UI adopt
        # that result before starting another job that would replace its state.
        if self.review_server and self.review_server.job != self.handled_web_job:
            self.task_lock.release()
            self.status.set("正在同步复核页的任务结果")
            return False
        self.set_busy(task)
        return True

    def spawn(self, task, action):
        if not self.begin_native(task):
            return

        def background():
            try:
                with self.desk.workers.bind():
                    result = action()
                if task == "simple_trial":
                    from guvstudio.selection.postselection import load_project

                    self.messages.put(("progress", 0, 1, "载入试跑画面"))
                    try:
                        result = (result, load_project(result), None)
                    except (KeyError, TypeError, ValueError, OSError) as exc:
                        result = (result, None, str(exc))
            except Exception as exc:
                self.messages.put(("error", exc, traceback.format_exc()))
            else:
                self.messages.put(("result", task, result))
            finally:
                self.task_lock.release()

        try:
            Thread(target=background, daemon=True).start()
        except RuntimeError:
            self.task_lock.release()
            self.set_busy()
            self.status.set("无法启动后台任务，请重试")

    def preview(self):
        if self.busy:
            return
        try:
            self.save_source()
            if not self.ready():
                return
            source = self.sources.get(getattr(self, "current", None))
            if not source:
                raise ValueError("请先选中输入数据")
            options = self.options()
        except ValueError as exc:
            messagebox.showwarning("请检查参数", str(exc), parent=self.root)
            return
        automatic = [
            name
            for name, method in (("找球", options.candidate_mode), ("轮廓", options.segmentation_strategy))
            if method in ("auto_select", "multiscale")
        ]
        activity = "比较" + "和".join(automatic) + "方案" if automatic else "试分割"
        self.status.set(f"正在用首个视野的原始第 {options.start_frame} 帧{activity}…")
        self.spawn("preview", lambda: preview_api.compare_previews(source, options))

    def preflight(self):
        if self.busy:
            return
        try:
            self.save_source()
            if not self.ready():
                return
            source = self.sources.get(getattr(self, "current", None))
            if not source or not self.directory.get().strip():
                raise ValueError("请选中输入数据并设置输出目录")
            source_number = list(self.sources).index(self.current) + 1
            options = self.options()
            destination = Path(self.directory.get()).expanduser()
        except ValueError as exc:
            messagebox.showwarning("请检查参数", str(exc), parent=self.root)
            return
        from guvstudio.pipeline import preflight

        self.cancelling.clear()
        context = {
            "all_frames": "从首帧逐帧找球",
            "reference": f"查看对照帧 {options.start_frame} 的相邻帧",
            "forward": f"从原始第 {options.start_frame} 帧向后查看",
        }[options.cohort_mode]
        self.status.set(f"正在预检选中数据的首个视野 · {context}…")

        def progress(done, total, message):
            self.messages.put(("progress", done, total, message))

        self.spawn(
            "preflight",
            lambda: preflight.run(
                source, options, destination, source_number, progress, self.cancelling.is_set
            ),
        )

    def live_preview(self):
        if self.live_dialog is not None:
            self.live_dialog.win.lift()
            return
        if self.busy:
            return
        try:
            self.save_source()
            if not self.ready():
                return
            key = getattr(self, "current", None)
            if key not in self.sources:
                raise ValueError("请先选中输入数据")
            source = self.sources[key]
            original = self.options()
        except ValueError as exc:
            messagebox.showwarning("请检查参数", str(exc), parent=self.root)
            return
        from guvstudio.desktop.live_preflight_ui import open_dialog

        previous = self.status.get()
        applied = False

        def apply(edited, settings):
            nonlocal applied
            if key not in self.sources or (edited.path, edited.files) != (source.path, source.files):
                raise ValueError("预览数据源发生变化，请重新打开预览")
            settings.validate()
            data = source_io.source_data(edited)
            if (
                edited.egfp not in data.channels
                or source_io.tracking_channel(edited) not in data.channels
                or edited.z not in data.z
            ):
                raise ValueError("所选主定量通道、定位通道或 Z 层不在当前数据中")
            if edited.pixel_um is not None and (not math.isfinite(edited.pixel_um) or edited.pixel_um <= 0):
                raise ValueError("像素大小须为正数，或留空使用 px")
            source_io.quant_channels(data, edited)
            frames = data.times(data.scenes[0], edited.z, source_io.tracking_channel(edited))
            if len(frames) == 0:
                raise ValueError("首个视野在所选通道和 Z 层没有图像")
            newly_active = set()
            if original.size_filter != settings.size_filter:
                newly_active.update(
                    ("diameter_min", "diameter_max") if settings.size_filter else ("diameter",)
                )
            if original.cohort_mode == "all_frames" and settings.cohort_mode != "all_frames":
                newly_active.add("start_frame")
            if original.enroll_all and not settings.enroll_all:
                newly_active.update(("samples", "sample_seed"))
            for name, var in self.params.items():
                if name in newly_active or getattr(original, name) != getattr(settings, name):
                    var.set(str(getattr(settings, name)))
            for name in (
                *self.strategy_boxes,
                "verified_tracking",
                "scale_tracking",
                "local_tracking",
                "sequence_tracking",
                "auto_review",
                "review_change_pct",
                "size_filter",
            ):
                getattr(self, name).set(getattr(settings, name))
            self.fit.set(settings.fit_membrane)
            if settings.cohort_mode != original.cohort_mode:
                self.cohort_box.current(int(settings.cohort_mode == "all_frames"))
                if settings.cohort_mode != "all_frames":
                    self.direction_box.current(int(settings.cohort_mode == "reference"))
                self.refresh_sample_mode()
            if settings.cohort_mode != "all_frames":
                self.enroll_all.set(settings.enroll_all)
            self.sources[key] = edited
            self.tree.set(key, "frames", len(frames))
            self.sync_source()
            self.refresh_sample_mode()
            applied = True
            self.status.set("已应用三帧预览参数，可开始分析")

        if not self.begin_native("live_preflight"):
            return
        try:
            dialog = open_dialog(
                self.root, source, original, apply, source_number=list(self.sources).index(key) + 1
            )
        except Exception as exc:
            self.task_lock.release()
            self.set_busy()
            messagebox.showerror("实时预览无法打开", str(exc), parent=self.root)
            return
        self.live_dialog = dialog
        self.status.set("正在预览三帧，可在预览窗口调整参数")

        def closed(event):
            if event.widget is dialog.win:
                self.live_dialog = None
                self.task_lock.release()
                self.set_busy()
                if not applied:
                    self.status.set(previous)

        dialog.win.bind("<Destroy>", closed, add="+")

    def run(self, full=False):
        if self.busy:
            return
        try:
            self.save_source()
            if not self.ready():
                return
            options = self.options(full=full)
            sources = list(self.sources.values())
            if not sources or not self.directory.get().strip():
                raise ValueError("请先添加图像或视频并设置输出目录")
            destination = Path(self.directory.get()).expanduser()
        except ValueError as exc:
            messagebox.showwarning("请检查参数", str(exc), parent=self.root)
            return
        self.status.set("正在建立全量项目，完成后可筛选并导出…" if full else "正在检查输入数据…")
        self.cancelling.clear()

        def progress(done, total, message):
            self.messages.put(("progress", done, total, message))

        method = runner.run_full_project if full else runner.run
        self.spawn(
            "full_project" if full else "analysis",
            lambda: method(sources, options, destination, progress, self.cancelling.is_set),
        )

    def run_smart(self):
        if self.busy:
            return
        if not self.sources:
            self.browse()
            if not self.sources:
                return
        try:
            self.save_source()
            if not self.ready():
                return
            workers = self.worker_count()
            if not self.directory.get().strip():
                raise ValueError("请先设置结果输出位置")
            destination = Path(self.directory.get()).expanduser()
        except ValueError as exc:
            messagebox.showwarning("请检查输入数据", str(exc), parent=self.root)
            return
        from guvstudio.desktop.smart_dialog import ask_ranges

        sources = list(self.sources.values())
        if not self.begin_native("smart_dialog"):
            return
        try:
            selection = ask_ranges(self.root, sources)
        finally:
            self.task_lock.release()
            self.set_busy()
        if selection is None:
            return
        ranges, clear_only, strictness, tracking_profile, review_compare = selection
        self.cancelling.clear()
        self.status.set(
            "正在分析各视野，随后将生成逐帧复核包…" if review_compare else "正在为各个视野选择定位与测量方法…"
        )

        def progress(done, total, message):
            self.messages.put(("progress", done, total, message))

        self.spawn(
            "smart_analysis",
            lambda: runner.run_smart(
                sources,
                ranges,
                destination,
                progress,
                self.cancelling.is_set,
                workers=workers,
                clear_only=clear_only,
                clear_strictness=strictness,
                tracking_profile=tracking_profile,
                region_widths=self.region_widths,
                review_compare=review_compare,
            ),
        )

    def review_compare(self):
        if self.busy:
            return
        from guvstudio.desktop.review_compare_ui import ask_review

        if not self.begin_native("review_dialog"):
            return
        try:
            request = ask_review(
                self.root, self.full_project, list(self.sources.values()), self.directory.get()
            )
        finally:
            self.task_lock.release()
            self.set_busy()
        if request is None:
            return
        self.review_origin = request.project
        self.cancelling.clear()

        def progress(done, total, message):
            self.messages.put(("progress", done, total, message))

        if request.action == "finalize":

            def confirmed():
                from guvstudio.reporting.confirmed_stats import default_selections, finalize

                def cancel():
                    if self.cancelling.is_set():
                        raise models.Cancelled("已取消任务")

                selected = request.selections
                if selected is None:
                    selected = default_selections(request.project, request.default_fields)
                cancel()
                return finalize(
                    request.project, selected, request.destination, progress=progress, cancel=cancel
                )

            self.status.set("正在按已确认的方案导出正式统计…")
            self.spawn("confirmed_stats", confirmed)
        else:
            from guvstudio.review import variants as review_variants

            preview = request.action == "preview"
            method = (
                review_variants.build_preview_for_project if preview else review_variants.build_for_project
            )
            self.status.set("正在核对原图并计算前三帧对比…" if preview else "正在核对原图并计算全帧对比…")
            self.spawn(
                "review_preview" if preview else "review_compare",
                lambda: method(
                    request.project,
                    request.sources,
                    request.destination,
                    progress,
                    self.cancelling.is_set,
                    custom=request.custom,
                ),
            )

    def open_project(self, path=None):
        if self.busy:
            return
        path = Path(path) if path is not None else self.full_project
        from guvstudio.desktop.postselection_ui import open_dialog

        def exported(output):
            if not self.busy:
                self.output = Path(output)
                self.status.set(f"已导出筛选结果 · {self.output}")
                self.set_busy()

        try:
            dialog = open_dialog(self.root, path, on_export=exported)
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法打开全量项目", str(exc), parent=self.root)
            return None
        if dialog is not None and path is not None:
            self.full_project = path
        return dialog

    def cancel_available(self):
        return self.task in CANCELLABLE

    def request_cancel(self):
        if self.task == "web_review" and (
            not self.review_server or not self.review_server.cancel(self.web_job)
        ):
            return
        self.cancelling.set()
        self.status.set(
            {"intake": "正在取消载入…", "archive": "正在取消打包…"}.get(
                self.task, "正在取消，等待当前图像任务结束…"
            )
        )
        self.cancel_btn.configure(state="disabled")
        self.simple.sync_controls()

    def show_preview(self, result):
        show_comparison(self, result)
        self.status.set(
            f"{result['field']} · 第 {result['frame']} 帧 · 已对比 {result['enrolled']} 个 GUV 的分割结果"
        )

    def draw_progress(self, done, total, *, working=False):
        self.stage_progress = (done, total, working)
        self.stage_count = f"{done}/{total}" if not working and total > 1 else ""
        self.desk.schedule()
        for bar in (self.progress, self.simple.progress):
            animated = str(bar.cget("mode")) == "indeterminate"
            if working:
                if not animated:
                    bar.configure(mode="indeterminate", maximum=100, value=0)
                    bar.start(60)
            else:
                if animated:
                    bar.stop()
                bar.configure(mode="determinate", maximum=max(1, total), value=done)

    def render_stage(self, heading, message, done, total, unit):
        counted = bool(unit) and total > 0
        self.draw_progress(done, total, working=not counted)
        count = f" · {unit} {done}/{total}" if counted else ""
        self.status.set(f"{heading}{message}{count}")

    def web_activity(self, state):
        # All Tk changes run in the UI thread. A delayed completion must never
        # overwrite an unrelated native task that has just claimed the worker.
        if self.busy and self.task != "web_review":
            return
        action = state["action"]
        job = state["job"]
        status = state["status"]
        heading = WEB_ACTIONS[action] + " · "
        if status == "running":
            if self.web_job != job:
                self.web_job = job
                self.cancelling.clear()
                self.set_busy("web_review")
            if not self.cancelling.is_set():
                self.render_stage(
                    heading, state["message"], state["completed"], state["total"], state["countLabel"]
                )
            return
        if self.web_job != job:
            return
        self.web_job = None
        self.handled_web_job = job
        self.draw_progress(int(status == "done"), 1)
        self.cancelling.clear()
        try:
            if status == "done":
                project = Path(state["output"])
                self.accept_project(project, action == "trial")
            self.status.set(heading + state["message"])
        finally:
            self.set_busy()

    def load_trial(self, project):
        """A browser job already published its result. Ignore stale preview loads."""
        from guvstudio.selection.postselection import load_project

        token = object()
        self.trial_view = token

        def read():
            try:
                loaded = load_project(project)
            except Exception as exc:
                self.messages.put(("trial_view", token, project, None, str(exc)))
            else:
                self.messages.put(("trial_view", token, project, loaded, None))

        Thread(target=read, daemon=True).start()

    def drain(self):
        # Merge adjacent updates without losing a transition to a different task.
        pending = None
        try:
            dispatch = getattr(self.drop, "dispatch", None)
            target = self.desk.active
            # Consecutive import batches belong to the same project. A file
            # dropped during analysis gets its own panel immediately instead
            # of being appended to whichever project is active much later.
            can_drop = target and (
                not target.busy or target.task in ("simple_trial", "simple_full", "web_review")
            )
            if dispatch and can_drop and self.root.grab_current() is None:
                dispatch()
            for _ in range(256):
                try:
                    event = self.messages.get_nowait()
                except Empty:
                    break
                if event[0] == "progress" or event[0] == "web_activity" and event[1]["status"] == "running":
                    if pending and pending[0] != event[0]:
                        self.receive(pending)
                    pending = event
                else:
                    if pending:
                        self.receive(pending)
                        pending = None
                    self.receive(event)
            if pending:
                self.receive(pending)
        finally:
            if not self.disposed and self.root.winfo_exists():
                self.poll_timer = self.root.after(80, self.drain)

    def receive(self, event):
        if event[0] == "web_draft":
            try:
                self.simple.sync_trial_draft(event[1], event[2])
            except (OSError, ValueError, KeyError, RuntimeError, TypeError):
                self.status.set("未能同步试跑页参数，请在网页核对后运行全段")
            return
        if event[0] == "trial_view":
            _, token, project, loaded, error = event
            if self.trial_view is token and not self.busy:
                self.trial_view = None
                if error:
                    self.status.set(f"试跑已保存，无法载入桌面画面 · {error}")
                else:
                    self.simple.adopt_browser_run(project, trial=True, loaded=loaded)
                    self.simple.sync_controls()
            return
        if event[0] == "web_activity":
            self.web_activity(event[1])
            return
        if event[0] == "progress":
            _, done, total, message = event
            if self.task in ("simple_full", "simple_trial", "analysis", "full_project", "smart_analysis"):
                from guvstudio.review.session import progress_unit

                if not self.cancelling.is_set():
                    self.render_stage("", message, done, total, progress_unit(message))
            elif not self.cancelling.is_set():
                self.draw_progress(done, total)
                self.status.set(message if self.task == "archive" else f"{done}/{total} · {message}")
            return
        if event[0] == "error":
            self.desk.batch.discard(self)
            _, exc, details = event
            self.draw_progress(0, 1)
            self.set_busy()
            if isinstance(exc, models.Cancelled):
                self.status.set("任务已取消")
            else:
                self.status.set(f"任务未完成 · {str(exc)[:90]}")
                if self.desk.active is self:
                    messagebox.showerror("任务未完成", str(exc) or details, parent=self.root)
            return
        _, task, value = event
        foreground = self.desk.active is self and self not in self.desk.batch
        self.desk.batch.discard(self)
        if task == "intake":
            self.draw_progress(0, 1)
            self.set_busy()
            if self.cancelling.is_set():
                self.status.set("载入已取消")
            else:
                self.finish_intake(*value)
            return
        # A last message without a frame count starts an animated progress bar.
        # Stop it in both panels before opening any results or compatibility tool.
        self.draw_progress(1, 1)
        if task == "simple_trial":
            self.set_busy()
            path, loaded, error = value
            self.output = path
            if error:
                self.status.set(f"试跑已保存，无法载入桌面画面 · {error}")
                if foreground:
                    self.open_simple_page(path, review=True)
            else:
                self.simple.show_trial(path, loaded=loaded, open_browser=foreground)
            return
        elif task == "simple_full":
            self.output = self.full_project = value
            self.simple.remember_full_run(value)
            self.status.set(f"全段追踪完成 · {Path(value).name}")
            if foreground:
                self.simple.open_review()
        elif task == "analysis":
            self.output = value
            self.status.set(f"旧版项目已完成 · {value}")
            self.set_busy()
            self.open_result()
            return
        elif task == "smart_analysis":
            self.output = self.full_project = value
            self.status.set(f"智能分析完成，可检查初步观测并进入调参复核 · {value}")
            webbrowser.open((value / "智能分析结果.html").resolve().as_uri())
        elif task == "review_compare":
            self.output = self.full_project = value
            page = value / COMPARE_PAGE
            self.status.set(f"逐帧复核包已完成，可打开方案对比 · {value}")
            webbrowser.open(page.resolve().as_uri())
        elif task in ("review_preview", "confirmed_stats"):
            self.output = value
            self.full_project = self.review_origin
            if task == "review_preview":
                self.status.set(f"前三帧小试已完成，可回到母项目继续调整和全帧重算 · {value}")
                page = value / COMPARE_PAGE
            else:
                self.status.set(f"已导出正式统计 · {value}")
                page = value / "index.html"
            webbrowser.open(page.resolve().as_uri())
        elif task == "full_project":
            self.output = self.full_project = value
            self.status.set(f"全量项目完成，可筛选并导出 · {value}")
            self.set_busy()
            self.open_project(value)
            return
        elif task == "archive":
            self.status.set(f"打包完成 · {value}")
        elif task == "preflight":
            self.preflight_page = value
            self.reopen_preflight.pack(side="left", after=self.cancel_btn)
            self.status.set(f"预检完成，可调整参数后再预看 · {value}")
            webbrowser.open(value.as_uri())
        elif task == "preview":
            self.show_preview(value)
        self.set_busy()

    def open_result(self):
        if self.output and self.can_open(self.output):
            if (self.output / "GUV预览.html").is_file():
                from guvstudio.project.manifest import saved_simple_config

                config = saved_simple_config(self.output)
                if isinstance(config, dict):
                    self.open_simple_page(
                        self.output, review=config.get("stage") == "trial" or bool(config.get("trialFrames"))
                    )
                    return
            for name in (COMPARE_PAGE, "index.html") if has_comparison(self.output) else ("index.html",):
                page = self.output / name
                if page.is_file():
                    webbrowser.open(page.resolve().as_uri())
                    return

    def open_folder(self):
        if self.output and self.can_open(self.output):
            open_local(self.output)

    def pack(self):
        if self.output and not self.busy:
            project = self.output
            self.cancelling.clear()
            self.status.set("正在压缩复核结果…")
            self.spawn(
                "archive",
                lambda: archive(
                    project,
                    lambda i, n, msg: self.messages.put(("progress", i, n, msg)),
                    self.cancelling.is_set,
                ),
            )

    def close(self):
        self.desk.close()

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        if self.update_window is not None:
            self.update_window.close()
        if self.live_dialog is not None:
            self.live_dialog.close()
        for key in ("advanced_settings", "project_browser"):
            dialog = getattr(self, key, None)
            if dialog is not None and dialog.winfo_exists():
                dialog.destroy()
        self.root.unbind("<MouseWheel>", self._wheel_binding)
        if self.drop:
            self.drop.close()
        if self.review_server is not None:
            self.review_server.close()
        # Tkinter registers each timer on its creating widget. Cancelling a panel
        # timer via root deletes its Tcl command twice during a fast close.
        for owner, handles in (
            (self.root, (self.poll_timer, self.drop_timer, self.initial_timer)),
            (self.simple, (self.simple.render_job, self.simple.elapsed_job)),
        ):
            for handle in handles:
                if handle:
                    owner.after_cancel(handle)
        self.host.destroy()
