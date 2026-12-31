"""Preview a few frames, review the whole acquisition, then publish confirmed statistics."""

import json
import sys
import tkinter as tk
from dataclasses import asdict, replace
from pathlib import Path
from time import monotonic
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from guvstudio import updates
from guvstudio.core.geometry import fixed_guv_id
from guvstudio.desktop import ranking_ui
from guvstudio.desktop import widgets as ui
from guvstudio.desktop.clear_strictness_ui import StrictnessPicker
from guvstudio.desktop.help_text import heading, hint
from guvstudio.desktop.jobs import RunSettings, resolved_cohort, run_snapshot, saved_settings
from guvstudio.desktop.layout import ScrollCard, logo, styles
from guvstudio.desktop.motion_ui import MotionOptions
from guvstudio.desktop.preview import FrameOverlay
from guvstudio.desktop.smart_settings_ui import calibration_label, edit_source
from guvstudio.desktop.update_ui import check_updates, open_link
from guvstudio.desktop.words import language, tr, use_language
from guvstudio.imaging.sources import spatial_unit
from guvstudio.selection import ranking_rule
from guvstudio.selection.diameter_preview import validate_range
from guvstudio.selection.postselection import FieldSelection, SelectionSpec, load_project
from guvstudio.selection.quality import from_config as saved_quality
from guvstudio.selection.quality import normalize as quality_profile
from guvstudio.selection.relink_settings import normalize as normalize_relink
from guvstudio.selection.track_control import relink_level, relink_settings, saved_stability

PROFILES = {
    "recommended": "自动推荐（按视野）",
    "conservative": "严格匹配（优先避免串号）",
    "adaptive": "允许较大位移和尺寸变化",
    "legacy": "传统基线（1.20）",
}


STABILITY_HINTS = {
    "cautious": "同号连续 3 帧可信才计入",
    "balanced": "同号连续 2 帧可信才计入",
    "flexible": "两次可信观测可空 1 帧",
    "trajectory": "同号两侧支持时保留弱边缘实测",
    "off": "基础追踪照常，单帧观测也可入选",
}


class SimplePanel(ttk.Frame):
    scope_modes = {
        "all": "全段逐帧统计",
        "forward": "从指定帧重新追踪",
        "reference": "固定对照帧编号，查看全段",
        "since": "从指定帧起逐帧统计",
        "anchor": "固定对照帧编号，只向后统计",
    }

    def __init__(self, app):
        super().__init__(app.host)
        self.app = app
        self.clear_only = tk.BooleanVar(self, True)
        self.limit_enabled = tk.BooleanVar(self, False)
        self.limit_value = tk.StringVar(self, "70")
        self.quality = quality_profile()
        self.ranking_cache = None
        self.stability_cache = None
        self.use_trial = tk.BooleanVar(self, False)
        self.strategy = {}
        self.relink = normalize_relink()
        self.stability = "balanced"
        self.strength_value = tk.IntVar(self, 5)
        self.strength_label = tk.StringVar(self, "5 / 12 · 均衡")
        self.strength_hint = tk.StringVar(self, "同号连续 2 帧可信才计入 · 接回可空 2 帧")
        self.reference_frame = None
        self.reference_frames = {}
        self.scope_mode = "all"
        self.scope_number = tk.StringVar(self, "1")
        self.syncing_scope = False
        self.advanced_hint = tk.StringVar(self, "自动为每个视野选择检测方法")
        self.trial_count = tk.StringVar(self, "3")
        self.ranges = {}
        self.range_rows = {}
        self.units = ()
        self.source_signature = ()
        self.catalog_origin = None
        self.trial = None
        self.detached_trial = None
        self.finished = None
        self._formal_checked = None
        self._resolved_output = None
        self.saved_run = None
        self.saved_trial = None
        self.synced_trial = None
        self.page = "input"
        self.render_job = None
        self.photo = None
        self.image_key = None
        self.original_image = None
        self.frame_index = 0
        self.highlight = None
        self.drawn_assignment = None
        self.pick_points = []
        self.photo_key = None
        self.elapsed_job = None
        self.source_detail = tk.StringVar(self)
        self.source_calibration = tk.StringVar(self)
        self.source_help = ""
        self.elapsed_text = tk.StringVar(self)
        self.run_note = tk.StringVar(self)
        self.summary = tk.StringVar(self)
        self.parameter_summary = tk.StringVar(self)
        self.restoring = False
        self.manual_clarity = False
        self.drop_available = True
        styles(self)
        head = tk.Frame(self, bg="#112D34", padx=18, pady=11)
        head.pack(fill="x")
        brand = tk.Frame(head, bg="#112D34")
        actions = tk.Frame(head, bg="#112D34")
        brand.grid(row=0, column=0, sticky="w")
        head.columnconfigure(1, weight=1)
        actions.grid(row=0, column=1, sticky="e")
        logo(brand)
        ui.PlainLabel(brand, text="GUV Studio", bg="#112D34", fg="white", font=("Segoe UI", 19, "bold")).pack(
            side="left"
        )
        self.language_button = ttk.Button(
            actions, text="中文" if language() == "en" else "English", command=self.switch_language,
            style="Language.TButton", width=0,
        )
        self.language_button.pack(side="right")
        hint(self.language_button, lambda: "切换到中文。保留各项目和设置。" if language() == "en" else
             "Switch to English. Projects, analysis settings and saved results stay unchanged.")
        self.saved_button = ui.Button(
            actions, text="打开项目", style="Header.TButton", width=0, command=app.open_projects
        )
        self.saved_button.pack(side="right", padx=(0, 7))
        self.library_button = ui.Button(
            actions, text="项目库", style="Header.TButton", width=0, command=app.open_library
        )
        self.library_button.pack(side="right", padx=(0, 7))
        hint(self.library_button, "用于团队共享和归档。按实验人、条件和版本查找结果。只想继续本机分析时选「打开项目」。")
        hint(self.saved_button, "继续上次分析。按数据名或日期查找结果，打开后可继续复核，无需重新导入原图。")
        if sys.platform == "win32":
            self.update_button = ui.Button(
                actions, text="检查更新", style="Header.TButton", width=0, command=lambda: check_updates(app)
            )
            self.update_button.pack(side="right", padx=(0, 7))
            if app.desk.notice:
                app.desk.notice.register(self.update_button)
            hint(self.update_button, "可开启启动时检查。只提示版本，下载与安装须手动确认。")
        self.manual_button = ui.Button(
            actions, text="使用说明", style="Header.TButton", width=0, command=app.show_manual
        )
        self.manual_button.pack(side="right", padx=(0, 7))
        hint(self.manual_button, "离线查阅操作、参数、统计与 AI 接入方法（F1）。")
        self.feedback_button = ui.Button(
            actions,
            text="反馈",
            style="Header.TButton",
            width=0,
            command=lambda: open_link(app, updates.FEEDBACK),
        )
        self.feedback_button.pack(side="right", padx=(0, 7))
        hint(self.feedback_button, "到 GitHub 报告问题或提建议。内容公开，请先移除原图、样本名和本机路径。")

        def layout_header(event):
            wrap = (event.width if event else head.winfo_width()) < brand.winfo_reqwidth() + actions.winfo_reqwidth() + 48
            actions.grid_configure(
                row=1 if wrap else 0,
                column=0 if wrap else 1,
                columnspan=2 if wrap else 1,
                sticky="w" if wrap else "e",
                pady=(7 if wrap else 0, 0),
            )

        head.bind("<Configure>", layout_header)
        self._layout_header = lambda: layout_header(None)

        footer = ttk.Frame(self, style="Card.TFrame", padding=(16, 10))
        footer.pack(side="bottom", fill="x")
        activity = ttk.Frame(footer, style="Card.TFrame")
        activity.pack(fill="x")
        ui.Label(activity, textvariable=self.elapsed_text, style="Line.TLabel").pack(
            side="right", padx=(8, 0)
        )
        status = ui.Label(activity, textvariable=app.status, style="Hint.TLabel", anchor="w", wraplength=650)
        status.pack(side="left", fill="x", expand=True)
        activity.bind("<Configure>", lambda e: status.configure(wraplength=max(320, e.width - 120)))
        self.progress = ttk.Progressbar(footer, mode="determinate", style="Slim.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(6, 8))
        buttons = ttk.Frame(footer, style="Card.TFrame")
        buttons.pack(fill="x")
        self.buttons = buttons
        self.run_button = ui.Button(buttons, text="开始试跑", style="Primary.TButton", command=self.primary)
        self.run_button.pack(side="right")
        self.retry_button = ui.Button(buttons, text="重新试跑", command=lambda: self.start(trial=True))
        self.open_button = ui.Button(buttons, text="正式统计", width=0, command=self.open_result)
        self.review_button = ui.Button(buttons, text="打开复核", width=0, command=self.open_review)
        self.share_button = ui.Button(buttons, text="打包分享", width=0, command=self.share)
        self.cancel_button = ui.Button(buttons, text="取消任务", command=app.request_cancel)
        self.folder_result_button = ui.Button(buttons, text="结果目录", width=0, command=self.open_folder)
        self.note_label = ui.Label(buttons, textvariable=self.run_note, style="Line.TLabel", wraplength=380)
        self.note_label.pack(side="left", fill="x", expand=True, pady=(3,0))
        hint(self.run_button, self.run_note.get)
        hint(self.retry_button, self.retry_explanation)
        hint(self.review_button, "打开已完成的结果，预览当前筛选条件。")
        hint(self.share_button, "在项目旁生成 ZIP，包含复核页面、测量数据和已保存统计。分享前请核对接收人。")
        hint(self.folder_result_button, lambda: f"本版实际保存位置\n{self.finished}" if self.finished else "")
        self.build_body()
        from guvstudio.desktop.icons import decorate

        decorate(self)
        self.settings_card.protect_values()
        self.data_card.protect_values()
        self.clear_only.trace_add("write", self.setting_changed)
        self.limit_enabled.trace_add("write", self.setting_changed)
        self.limit_value.trace_add("write", self.setting_changed)
        self.advanced_hint.trace_add("write", self.setting_changed)
        self.trial_count.trace_add("write", self.setting_changed)
        self.use_trial.trace_add("write", self.setting_changed)
        app.directory.trace_add("write", self.setting_changed)

    def switch_language(self):
        """Keep jobs and drafts in place. Never recreate a project or write its settings."""
        try:
            use_language("zh" if language() == "en" else "en")
        except OSError:
            messagebox.showerror(tr("无法保存语言设置"), tr("请检查本机用户设置目录是否可写。"), parent=self)
            return
        desk = self.app.desk
        ui.refresh(desk.root)
        self.app.update_title()
        for app, card in desk.cards.items():
            panel = app.simple
            panel.language_button.configure(text="中文" if language() == "en" else "English")
            panel.group_menu.entryconfigure(0, label=tr("指定为同一序列…"))
            panel.group_menu.entryconfigure(1, label=tr("每张独立分析…"))
            for key, source in app.sources.items():
                if source.locator_channel is None and panel.source_tree.exists(key):
                    panel.source_tree.set(key, "locator", tr("自动选择"))
            card.last = None
            panel.after_idle(panel._layout_header)
            panel.settings_card.schedule_layout()
            panel.data_card.schedule_layout()
        desk.refresh()

    def build_body(self):
        app = self.app
        container = ttk.Frame(self, padding=(12, 11))
        container.pack(fill="both", expand=True)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=3)
        container.columnconfigure(1, weight=1, minsize=336)
        self.data_card = ScrollCard(container)
        self.data_card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self.settings_card = ScrollCard(container)
        self.settings_card.grid(row=0, column=1, sticky="nsew")
        left, settings = self.data_card.body, self.settings_card.body

        # Give extra width to the microscope image. Small screens retain both panes.
        def layout(event):
            target = min(
                round(event.width * 0.46),
                max(round(294 * app.ui_scale), min(round(390 * app.ui_scale), round(event.width * 0.38))),
            )
            if self.settings_card.winfo_width() != target:
                container.columnconfigure(1, minsize=target, weight=0)

        container.bind("<Configure>", layout)
        self.input = ttk.Frame(left, style="Card.TFrame")
        self.input.pack(fill="both", expand=True)
        self.saved_view = ttk.Frame(left, style="Card.TFrame", padding=(12, 14))
        self.saved_stage = ui.Label(self.saved_view, style="Badge.TLabel")
        self.saved_stage.pack(anchor="w")
        self.saved_name = ttk.Label(self.saved_view, style="Title.TLabel", wraplength=540)
        self.saved_name.pack(anchor="w", pady=(14, 4))
        self.saved_summary = ui.Label(self.saved_view, style="Line.TLabel")
        self.saved_summary.pack(anchor="w", pady=(0, 6))
        self.saved_path = ttk.Label(self.saved_view, style="Hint.TLabel", wraplength=540)
        self.saved_path.pack(anchor="w")
        self.saved_options = ui.Button(
            self.saved_view, text="在复核页调整参数", style="Action.TButton", command=app.show_advanced
        )
        self.saved_options.pack(anchor="w", pady=(18, 10))
        hint(self.saved_options, "从已保存的项目继续复核。调整筛选与追踪参数后，在复核页确认或更新结果。")
        title = ttk.Frame(self.input, style="Card.TFrame")
        title.pack(fill="x")
        ui.Label(title, text="1   导入数据", style="Title.TLabel", font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        ui.Label(title, textvariable=self.summary, style="Badge.TLabel").pack(side="right")
        self.drop_target = ui.PlainLabel(
            self.input,
            text="拖入图像、视频或文件夹，或点击选文件",
            bg="#EBF7F6",
            fg="#006C72",
            font=("Microsoft YaHei UI", 12, "bold"),
            pady=22, wraplength=440,
            cursor="hand2",
            takefocus=True,
            highlightthickness=1,
            highlightbackground="#A0CFCA",
            highlightcolor="#007776",
        )
        self.drop_target.bind("<Configure>", lambda e: self.drop_target.configure(wraplength=max(120,e.width-38)))
        self.drop_target.pack(fill="both", expand=True, pady=(12, 10))
        for event in ("<Button-1>", "<Return>", "<space>"):
            self.drop_target.bind(event, lambda _: None if app.busy else app.browse())
        hint(self.drop_target, "同一目录内的同名序列按帧号连续读取。不同文件夹、序列和通道分别载入。")
        self.drop_target.bind("<Enter>", lambda _: self.drop_target.configure(bg="#DCF1EF"), add="+")
        self.drop_target.bind("<Leave>", lambda _: self.drop_target.configure(bg="#EBF7F6"), add="+")
        actions = ttk.Frame(self.input, style="Card.TFrame")
        actions.pack(fill="x")
        self.add_button = ui.Button(actions, text="添加文件", command=app.browse, style="Action.TButton", width=0)
        self.add_button.pack(side="left")
        self.group_button = ui.Menubutton(actions, text="序列导入", width=0)
        self.group_menu = tk.Menu(self.group_button, tearoff=False)
        self.group_menu.add_command(label=tr("指定为同一序列…"), command=app.browse_sequence)
        self.group_menu.add_command(label=tr("每张独立分析…"), command=lambda: app.browse(series=False))
        self.group_button.configure(menu=self.group_menu)
        self.group_button.pack(side="left", padx=(3, 0))
        hint(self.group_button, "自动分组与预期不符时，移除相应条目，再从这里选择文件。不同目录始终分开。")
        self.folder_button = ui.Button(actions, text="添加文件夹", width=0, command=app.browse_folder)
        self.folder_button.pack(side="left", padx=5)
        self.remove_button = ui.Button(actions, text="移除", width=0, command=self.remove_source)
        self.remove_button.pack(side="right")
        hint(self.add_button, "一次选择同一序列的所有图片。软件按文件名中的帧号排序，导入后可调整顺序。")
        hint(self.folder_button, "选择存放连续图片的文件夹。不同文件夹和不同序列分别分析。")
        hint(self.remove_button, "从当前列表移除，原始文件保留。")
        self.empty_hint = ui.Label(
            self.input,
            text="连续图片按帧号排序。导入后可调整帧顺序、通道和比例尺。",
            style="Hint.TLabel",
            wraplength=470,
        )
        self.empty_hint.pack(anchor="w", pady=(9, 0))
        self.sources_frame = ttk.Frame(self.input, style="Card.TFrame")
        table = ttk.Frame(self.sources_frame, style="Card.TFrame")
        table.pack(fill="both", expand=True, pady=(8, 5))
        self.source_tree = ui.Table(
            table, show="headings", columns=("name", "frames", "locator"), selectmode="browse", height=3
        )
        self.source_tree.heading("name", text="数据源")
        self.source_tree.heading("frames", text="帧数")
        self.source_tree.column("name", width=155, minwidth=55)
        self.source_tree.column("frames", width=60, minwidth=50, stretch=False, anchor="center")
        self.source_tree.heading("locator", text="定位通道")
        self.source_tree.column("locator", width=108, minwidth=78, stretch=False, anchor="center")
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.source_tree.yview)
        self.source_tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.source_tree.pack(side="left", fill="both", expand=True)
        self.source_tree.bind("<Delete>", lambda _: self.remove_source())
        self.source_tree.bind("<Double-1>", self.input_options)
        self.source_tree.bind("<Return>", self.input_options)
        hint(self.source_tree, "帧数显示首个视野的定位通道帧数。双击数据源可设置主定量通道、Z 层和空间标定。")
        locator_row = ttk.Frame(self.sources_frame, style="Card.TFrame")
        locator_row.pack(fill="x", pady=(5, 3))
        ui.Label(locator_row, text="定位通道", style="Card.TLabel").pack(side="left")
        self.input_button = ui.Button(locator_row, text="通道与标定", width=0, command=self.input_options)
        self.input_button.pack(side="right", padx=(6, 0))
        hint(self.input_button, "核对文件标定，或手动填写每个原图像素对应的微米数。可同时设置通道和 Z 层。")
        self.locator_box = ui.Choice(locator_row, state="disabled", width=9)
        self.locator_box.pack(side="left", fill="x", expand=True, padx=(8, 0))
        hint(self.locator_box, "用哪个通道识别并追踪囊泡？\n优先选整段都清楚的膜通道。切换定位通道会影响轮廓和编号，其他定量通道仍分别测量。")
        self.locator_box.bind("<<ComboboxSelected>>", self.set_locator_channel)
        self.source_tree.bind("<<TreeviewSelect>>", self.show_locator_channel)
        calibration = ui.Label(
            self.sources_frame, textvariable=self.source_calibration, style="Line.TLabel", wraplength=315
        )
        calibration.pack(anchor="w", pady=(4, 0))
        hint(calibration, "有标定时，直径用 µm，面积用 µm²。点「通道与标定」可手动填写、恢复自动标定或改用 px。")
        detail_row = ttk.Frame(self.sources_frame, style="Card.TFrame")
        detail_row.pack(fill="x", pady=(2, 0))
        self.order_button = ui.Button(
            detail_row, text="帧顺序…", width=0, command=self.edit_order, style="Action.TButton"
        )
        hint(self.order_button, "查看每一帧的文件名，按自然升降序排列或手动移动。只影响选中序列的新分析。")
        self.detail_label = ui.Label(
            detail_row, textvariable=self.source_detail, style="Hint.TLabel", wraplength=315
        )
        self.detail_label.pack(side="left")
        hint(self.detail_label, lambda: self.source_help)
        self.return_trial = ui.Button(self.input, text="返回试跑画面", command=self.show_preview_card)
        self.preview = ttk.Frame(left, style="Card.TFrame")
        self.build_preview()

        section = ttk.Frame(settings, style="Card.TFrame")
        section.pack(fill="x", pady=(0, 12))
        self.analysis_title = ui.Label(section, text="2   检测设置", style="Title.TLabel", font=("Microsoft YaHei UI", 12, "bold"))
        self.analysis_title.pack(side="left")
        self.advanced_button = ui.Button(
            section, text="更多设置…", style="Action.TButton", width=0, command=app.show_advanced
        )
        self.advanced_button.pack(side="right")
        hint(self.advanced_button, "「分割与定量」可选找球方法、描边和面积边界。「追踪与接回」可选匹配策略。只修改设置不会启动计算。")
        from guvstudio.desktop.target_ui import TARGETS
        from guvstudio.pipeline.smart_overrides import DETECTION_POLICIES

        row = ttk.Frame(settings, style="Card.TFrame")
        row.pack(fill="x", pady=(0, 4))
        ui.Label(row, text="检测侧重", style="Card.TLabel").pack(side="left")
        self.detection_box = ui.Choice(
            row, state="readonly", width=18, values=tuple(DETECTION_POLICIES.values())
        )
        self.detection_box.current(0)
        self.detection_box.pack(side="right")
        self.detection_box.bind("<<ComboboxSelected>>", self.change_detection_policy)
        hint(
            self.detection_box,
            "第一次建议选「均衡」。\n「高质量」对圆球使用更严格的筛选。「尽可能多」扩大搜索范围并尝试分开相邻目标，可能增加误检。手动设置的筛选条件优先。",
        )
        preference_row = row
        row = ttk.Frame(settings, style="Card.TFrame")
        row.pack(before=preference_row, fill="x", pady=(0, 4))
        ui.Label(row, text="目标形状", style="Card.TLabel").pack(side="left")
        self.outline_box = ui.Choice(
            row, state="readonly", width=18, values=TARGETS
        )
        self.outline_box.current(0)
        self.outline_box.pack(side="right")
        self.outline_box.bind("<<ComboboxSelected>>", self.change_outline_mode)
        hint(
            self.outline_box,
            "看原图选形状。\n圆形囊泡选「圆球为主」。有细杆或变形囊泡时选「含杆状或异形」，按闭合轮廓检测。更改后需重新检测，编号可能改变。",
        )
        self.target_note = ui.Label(settings, style="Hint.TLabel", wraplength=310, justify="left")
        self.target_note.pack(fill="x", pady=(1, 0))
        self.include_irregular = ui.Button(
            settings, text="关闭清晰单球筛选", style="Action.TButton", command=self.include_irregular_targets
        )
        hint(self.include_irregular, "取消圆度和清晰度限制。可在「筛选与追踪」里重新启用。")
        self.more_button = ui.Button(
            settings, text="筛选与追踪（可选）  ▸", style="Action.TButton", command=self.toggle_more
        )
        hint(self.more_button, "可以先用默认值完成分析，再在复核页按直径、清晰度和轨迹筛选。调整筛选不会删除原始检测结果。")
        self.more = ttk.Frame(settings, style="Card.TFrame")
        ui.Label(self.more, text="统计范围", style="Caption.TLabel").pack(anchor="w", pady=(8, 2))
        self.scope_box = ui.Choice(
            self.more,
            state="readonly",
            values=tuple(self.scope_modes.values()),
        )
        self.scope_box.current(0)
        self.scope_box.pack(fill="x")
        self.scope_row = ttk.Frame(self.more, style="Card.TFrame")
        ui.Label(self.scope_row, text="原始帧号", style="Card.TLabel").pack(side="left")
        self.scope_entry = ttk.Spinbox(
            self.scope_row, from_=1, to=10000000, width=9, textvariable=self.scope_number
        )
        self.scope_entry.pack(side="left", padx=(6, 2))
        hint(
            self.scope_box,
            "要数每帧有多少颗，选逐帧统计。\n要看同一批球的变化，固定入组帧。只有「从指定帧重新追踪」会从该帧重新编号。",
        )
        self.scope_box.bind("<<ComboboxSelected>>", self.edit_scope)
        self.scope_number.trace_add("write", self.edit_scope)
        heading(self.more, "断轨接回力度", self.strength_help)
        row = ttk.Frame(self.more, style="Card.TFrame")
        row.pack(fill="x")
        self.strength_box = tk.Scale(
            row,
            from_=0,
            to=12,
            resolution=1,
            orient="horizontal",
            showvalue=False,
            variable=self.strength_value,
            takefocus=True,
            background="#007779",
            activebackground="#005E65",
            troughcolor="#D6E9E9",
            highlightthickness=1,
            highlightbackground="white",
            borderwidth=0,
            width=13,
            sliderlength=19,
        )
        self.strength_box.pack(side="left", fill="x", expand=True)
        ui.Label(row, textvariable=self.strength_label, style="Card.TLabel", width=16, anchor="e").pack(
            side="right"
        )
        self.strength_value.trace_add("write", self.change_strength)
        self.strength_box.bind("<ButtonRelease-1>", self.change_strength)
        hint(self.strength_box, self.strength_help)
        row = ttk.Frame(self.more, style="Card.TFrame")
        row.pack(fill="x")
        ui.Label(row, text="最少实测帧", style="Card.TLabel").pack(side="left")
        self.admission_modes = ("balanced", "cautious", "flexible", "off", "trajectory")
        self.admission_box = ui.Choice(
            row,
            state="readonly",
            width=17,
            values=("连续 2 帧", "连续 3 帧", "2 次实测，可空 1 帧", "单帧合格即可", "按轨迹保留"),
        )
        self.admission_box.current(self.admission_modes.index(self.stability))
        self.admission_box.pack(side="right")
        self.admission_box.bind("<<ComboboxSelected>>", self.change_admission)
        hint(self.admission_box, "同一编号出现几次才计入统计？\n连续 2 帧可排除孤立检出。只有一张图时选「单帧合格即可」。此项不修改编号或补画缺失帧。")
        heading(
            self.more, "GUV 等效直径", "等效直径是与实测面积相同的圆的直径。\n固定名单只检查入组帧，逐帧统计则每帧检查。填 0 或留空表示不限。无标定时单位为 px。"
        )
        self.range_panel = ttk.Frame(self.more, style="Card.TFrame")
        self.range_panel.pack(fill="x")
        self.unit_hint = ui.Label(
            self.range_panel, text="添加数据后设置直径范围", style="Hint.TLabel", wraplength=240
        )
        self.unit_hint.grid(row=0, column=0, columnspan=4, sticky="w", pady=3)

        heading(
            self.more, "单球筛选", "依据边缘完整性和形状排除重叠、粘连或变形的球。提高严格度会收紧边缘要求。"
        )
        shape = ttk.Frame(self.more, style="Card.TFrame")
        shape.pack(anchor="w")
        self.clear_box = ui.Checkbutton(
            shape, text="只选清晰单球", variable=self.clear_only, command=self.clarity_changed
        )
        self.clear_box.pack(side="left", padx=(0, 9))
        hint(self.clear_box, "关闭后保留其它形态的候选。宽松容许边缘小缺口，严格要求更完整的边界。")
        self.strictness = StrictnessPicker(shape, self.clarity_changed, card=True, show_label=False)
        self.strictness.pack(side="left")
        self.motion = MotionOptions(settings, self.strategy, changed=self.change_motion, card=True)
        self.motion.pack(fill="x", pady=(9, 0))
        test = ttk.Frame(settings, style="Card.TFrame")
        test.pack(fill="x", pady=(7, 4))
        self.trial_box = ui.Checkbutton(test, text="先试跑", variable=self.use_trial)
        self.trial_box.pack(side="left")
        self.count_box = ttk.Spinbox(test, from_=3, to=10, textvariable=self.trial_count, width=4)
        self.count_box.pack(side="left", padx=(3, 5))
        ui.Label(test, text="帧（3–10）", style="Card.TLabel").pack(side="left")
        for widget in (self.trial_box, self.count_box):
            hint(
                widget,
                "先检查轮廓是否贴合。\n只计算每份数据首个视野的 3–10 帧。有指定帧时优先看该位置。满意后可沿用设置分析全段。",
            )
        self.worker_box = app.desk.worker_box
        ttk.Separator(settings).pack(fill="x", pady=(12, 10))
        self.more_button.pack(fill="x")
        self.summary_label = ui.Label(
            settings, textvariable=self.parameter_summary, style="Hint.TLabel", wraplength=260
        )
        self.summary_label.pack(anchor="w", pady=(7, 0))
        settings.bind("<Configure>", lambda e: [label.configure(wraplength=max(120, e.width-34)) for label in (self.target_note,self.summary_label)])
        hint(self.summary_label, self.advanced_hint.get)
        ui.Label(self.more, text="追踪匹配策略", style="Card.TLabel").pack(anchor="w")
        self.profile_box = ui.Choice(self.more, state="readonly", values=tuple(PROFILES.values()))
        self.profile_box.current(0)
        self.profile_box.pack(fill="x")
        self.profile_box.bind("<<ComboboxSelected>>", self.setting_changed)
        ranked = ttk.Frame(self.more, style="Card.TFrame")
        ranked.pack(after=self.scope_box, fill="x", pady=(8, 3))
        self.top_box = ui.Checkbutton(ranked, text="按质量优选", variable=self.limit_enabled)
        self.top_box.pack(anchor="w")
        hint(self.top_box, ranking_ui.HELP)
        self.rank_input = ranking_ui.RankingInput(ranked, self.limit_enabled, self.limit_value, card=True)
        if self.limit_enabled.get():
            self.rank_input.pack(fill="x", pady=(3, 0))
        self.top_entry = self.rank_input.entry
        app.set_regions(app.region_widths)
        self.region_button = ui.Button(
            self.more, textvariable=app.region_caption, style="Action.TButton", command=app.edit_regions
        )
        self.region_button.pack(anchor="w", pady=(5, 1))
        hint(self.region_button, "按原图像素设置膜区内宽、外宽和与内部的间隔。只改膜区时可沿用保存的轨迹。")
        ui.Label(self.more, textvariable=self.advanced_hint, style="Hint.TLabel", wraplength=260).pack(
            anchor="w"
        )
        ttk.Separator(settings).pack(fill="x", pady=12)
        ui.Label(settings, text="3   保存位置", style="Caption.TLabel", font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
        out = ttk.Frame(settings, style="Card.TFrame")
        out.pack(fill="x", pady=(4, 0))
        self.output_entry = ttk.Entry(out, width=10, textvariable=app.directory)
        self.output_entry.pack(side="left", fill="x", expand=True)
        hint(self.output_entry, lambda: app.directory.get() + "\n新项目会保存到这里。选择共享文件夹前，请核对可访问的成员。")
        self.choose_output = ui.Button(out, text="选择", width=0, command=app.choose_dir)
        self.choose_output.pack(side="right", padx=(4, 0))

    def build_preview(self):
        top = ttk.Frame(self.preview, style="Card.TFrame")
        top.pack(fill="x")
        ui.Label(top, text="试跑预览", style="Title.TLabel").pack(side="left")
        ui.Button(top, text="查看数据源", command=self.show_input_card).pack(side="right")
        self.field_box = ttk.Combobox(self.preview, width=15, state="readonly")
        self.field_box.pack(fill="x", pady=(6, 3))
        self.field_box.bind("<<ComboboxSelected>>", self.change_field)
        self.canvas = tk.Canvas(
            self.preview,
            width=190,
            height=150,
            background="#132528",
            takefocus=True,
            highlightthickness=1,
            highlightbackground="#132528",
            highlightcolor="#009A87",
        )
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.queue_draw)
        self.canvas.bind("<Button-1>", self.pick_object)
        self.canvas.bind("<Left>", lambda e: self.move_frame(-1))
        self.canvas.bind("<Right>", lambda e: self.move_frame(1))
        self.canvas.bind("<Escape>", lambda e: self.clear_highlight())
        self.canvas.bind("<KeyPress-space>", lambda e: self.toggle_outlines())
        self.canvas.bind("<KeyRelease-space>", lambda e: self.toggle_outlines(True))
        self.canvas.bind("<FocusOut>", lambda e: self.toggle_outlines(True))
        self.overlay = FrameOverlay(self.canvas)
        bar = ttk.Frame(self.preview, style="Card.TFrame")
        bar.pack(fill="x", pady=3)
        self.prev_button = ui.Button(bar, text="上一帧", width=0, command=lambda: self.move_frame(-1))
        self.prev_button.pack(side="left")
        self.next_button = ui.Button(bar, text="下一帧", width=0, command=lambda: self.move_frame(1))
        self.next_button.pack(side="left", padx=3)
        self.frame_label = ui.Label(bar, style="Hint.TLabel")
        self.frame_label.pack(side="left")
        self.preview_review_button = ui.Button(bar, text="试跑与对比", width=0, command=self.open_preview)
        self.preview_review_button.pack(side="right")
        hint(self.preview_review_button, "在同一批试跑帧并排对比找球效果。选择方案后，可直接运行全段。")
        legend = ttk.Frame(self.preview, style="Card.TFrame")
        legend.pack(fill="x", pady=(4, 3))
        for text, color in [("入选", "#008364"), ("待定", "#AC6811"), ("排除", "#B55744")]:
            ui.Label(legend, text="● " + text, style="Hint.TLabel", foreground=color).pack(
                side="left", padx=(0, 8)
            )
        self.raw_button = ui.Button(legend, text="查看原图", style="Action.TButton", command=self.toggle_raw)
        self.raw_button.pack(side="right")
        hint(self.raw_button, "点击切换原图与标记图。点选画布后可按住空格查看原图，左右方向键翻帧。")
        self.counts_label = ui.Label(self.preview, style="Line.TLabel", wraplength=350)
        self.counts_label.pack(anchor="w")
        self.track_label = ui.Label(self.preview, style="Hint.TLabel", wraplength=350)
        self.track_label.pack(anchor="w")
        self.stale_label = ui.Label(self.preview, style="Card.TLabel", foreground="#925914", wraplength=335)
        self.stale_label.pack(anchor="w")
        self.preview.bind("<Configure>", self.preview_width)

    def preview_width(self, event):
        for label in (self.counts_label, self.track_label, self.stale_label):
            label.configure(wraplength=max(160, event.width - 4))

    def toggle_raw(self):
        self.toggle_outlines(not self.overlay.visible)

    def toggle_outlines(self, visible=False):
        self.overlay.visibility(visible)
        self.raw_button.configure(text="查看原图" if visible else "显示轮廓")

    def clear_highlight(self):
        self.highlight = None
        self.queue_draw()

    def input_options(self, event=None):
        selected = self.source_tree.selection()
        if self.app.busy or not selected:
            return
        edit_source(self, selected[0])

    def show_elapsed(self, started, busy):
        if self.elapsed_job:
            self.after_cancel(self.elapsed_job)
            self.elapsed_job = None
        if started is None:
            self.elapsed_text.set("")
            return
        duration = max(0, int(monotonic() - started))
        mins, seconds = divmod(duration, 60)
        self.elapsed_text.set(f"{'用时' if not busy else '已运行'} {mins:02}:{seconds:02}")
        if busy:
            self.elapsed_job = self.after(1000, lambda: self.show_elapsed(started, True))

    def edit_order(self):
        keys = self.source_tree.selection()
        if keys:
            self.app.edit_order(keys[0])

    def show_locator_channel(self, event=None):
        keys = self.source_tree.selection()
        source = self.app.sources.get(keys[0]) if keys else None
        if source and len(source.files or ()) > 1:
            self.order_button.configure(state="disabled" if self.app.busy else "normal")
            self.order_button.pack(side="right", before=self.detail_label, padx=(4, 0))
            self.detail_label.configure(wraplength=220)
        else:
            self.order_button.pack_forget()
            self.detail_label.configure(wraplength=315)
        if source is None:
            self.source_detail.set("")
            self.source_calibration.set("")
            self.source_help = ""
            self.locator_box.set("自动选择")
            self.locator_box.configure(state="disabled", values=("自动选择",))
            return
        info = self.app.source_info.get(keys[0])
        self.source_detail.set(info.detail(source) if info else "")
        self.source_help = info.tooltip(source) if info else ""
        original = info.source.pixel_um if info else self.app.metadata(keys[0]).pixel_um
        self.source_calibration.set(
            calibration_label(source.pixel_um, original, getattr(info, "calibration_note", ""))
        )
        labels = self.app.labels_for(keys[0])
        self.locator_box.configure(
            values=("自动选择", *labels.values()), state="disabled" if self.app.busy else "readonly"
        )
        self.locator_box.set(labels.get(source.locator_channel, "自动选择"))

    def set_locator_channel(self, event=None):
        keys = self.source_tree.selection()
        if self.app.busy or not keys:
            return
        key = keys[0]
        source = self.app.sources.get(key)
        if source is None:
            return
        labels = self.app.labels_for(key)
        channel = (None, *labels)[self.locator_box.current()]
        if channel != source.locator_channel:
            self.app.sources[key] = replace(source, locator_channel=channel)
            self.sync_sources()

    def sync_sources(self):
        app = self.app
        signature = tuple(app.sources.items())
        if signature != self.source_signature:
            app.trial_view = None

            def physical(items):
                return [(s.path, tuple(s.files or ()), s.z) for _, s in items]

            related = self.finished if self.saved_run and self.saved_run[0] == self.finished else None
            self.catalog_origin = (
                (related or (self.trial.root if self.trial else self.catalog_origin))
                if physical(signature) == physical(self.source_signature)
                else None
            )
            if self.finished or self.trial or self.detached_trial:
                # New inputs no longer own the previous results. The saved
                # project on disk remains available via Open project.
                app.output = app.full_project = None
                app.has_formal = False
                self._formal_checked = None
                app.loaded_name = ""
            self.trial = None
            self.detached_trial = None
            self.finished = None
            self.saved_run = None
            self.saved_trial = None
            self.synced_trial = None
            if self.reference_frames:
                starts = set(self.reference_frames.values())
                self.reference_frame = next(iter(starts)) if len(starts) == 1 else None
                if self.reference_frame is None:
                    self.scope_mode = "all"
            self.reference_frames = {}
            self.show_scope()
            self.original_image = self.photo = self.image_key = self.photo_key = None
            self.overlay.clear()
            self.stability_cache = self.ranking_cache = None
            self.drawn_assignment = None
            self.pick_points = []
            self.show_input_card()
        self.source_signature = signature
        if signature:
            self.summary.set(f"已载入 {len(signature)} 份")
            self.empty_hint.pack_forget()
            self.sources_frame.pack(fill="both", expand=True)
            self.drop_target.pack_configure(fill="x", expand=False)
            self.drop_target.configure(
                pady=16, text="拖入或点击添加更多文件" if self.drop_available else "点击添加更多文件"
            )
        else:
            self.summary.set("等待载入")
            self.sources_frame.pack_forget()
            self.empty_hint.pack(anchor="w", pady=(9, 0))
            self.drop_target.pack_configure(fill="both", expand=True)
            title = (
                "拖入图像、视频或文件夹，或点击选文件" if self.drop_available else "点击选择显微图像、视频或连续图片"
            )
            self.drop_target.configure(pady=25, text=title + "\n\nCZI  ·  TIFF  ·  PNG  ·  MP4  ·  AVI")
        self.data_card.schedule_layout()
        old = set(self.source_tree.get_children())
        for key in app.sources:
            values = app.tree.item(key, "values")
            source = app.sources[key]
            channel = source.locator_channel
            label = "自动选择" if channel is None else app.labels_for(key)[channel]
            info = app.source_info.get(key)
            frames = info.count(source) if info else values[2]
            row = (values[0], frames, label if channel is not None else tr(label))
            if key in old:
                self.source_tree.item(key, values=row)
            else:
                self.source_tree.insert("", "end", iid=key, values=row)
        for key in old.difference(app.sources):
            self.source_tree.delete(key)
        selected = self.source_tree.selection() or app.tree.selection() or self.source_tree.get_children()[:1]
        if selected and self.source_tree.exists(selected[0]):
            self.source_tree.selection_set(selected[0])
        self.show_locator_channel()
        units = tuple(dict.fromkeys(spatial_unit(s) for s in app.sources.values()))
        if units != self.units:
            self.units = units
            for row in self.range_rows.values():
                row.destroy()
            self.range_rows.clear()
            if units:
                self.unit_hint.grid_remove()
            else:
                self.unit_hint.grid()
            for i, unit in enumerate(units):
                row = ttk.Frame(self.range_panel, style="Card.TFrame")
                row.grid(row=i, column=0, sticky="w", pady=2)
                self.range_rows[unit] = row
                if unit not in self.ranges:
                    self.ranges[unit] = (tk.StringVar(self), tk.StringVar(self))
                    for var in self.ranges[unit]:
                        var.trace_add("write", self.setting_changed)
                lo, hi = self.ranges[unit]
                for label, var in (("最小", lo), ("最大", hi)):
                    ui.Label(row, text=label, style="Hint.TLabel").pack(side="left")
                    box = ttk.Entry(row, textvariable=var, width=6)
                    box.pack(side="left", padx=(3, 8))
                    hint(box, "与正式统计使用同一等效直径。留空或填 0 表示该端不限。")
                ui.Label(row, text=unit, style="Card.TLabel").pack(side="left")
        self.sync_controls()

    def remove_source(self):
        selected = self.source_tree.selection()
        if not self.app.busy and selected:
            self.app.tree.selection_set(selected[0])
            self.app.remove()

    def show_input_card(self):
        self.page = "input"
        self.preview.pack_forget()
        self.data_card.view.yview_moveto(0)
        self.input.pack(fill="both", expand=True)
        self.data_card.schedule_layout()
        if self.trial:
            self.return_trial.pack(anchor="w")
        else:
            self.return_trial.pack_forget()

    def show_preview_card(self):
        self.page = "preview"
        self.input.pack_forget()
        self.preview.pack(fill="both", expand=True)
        self.data_card.view.yview_moveto(0)
        self.data_card.schedule_layout()
        self.queue_draw()

    @property
    def profile(self):
        return tuple(PROFILES)[self.profile_box.current()]

    def limits(self, unit):
        try:
            return validate_range(*(v.get().strip() or 0 for v in self.ranges[unit]))
        except ValueError as exc:
            raise ValueError(f"{unit} 的直径范围无效，请填写非负数且上限不小于下限，或留空。") from exc

    def selected_count(self):
        try:
            count = int(self.trial_count.get())
            if 3 <= count <= 10:
                return count
        except ValueError:
            pass
        raise ValueError("试跑帧数请输入 3 至 10 的整数。")

    def setting_changed(self, *_):
        if self.restoring:
            return
        self.sync_controls()
        self.queue_draw()

    def show_scope(self):
        self.syncing_scope = True
        try:
            self.scope_box.current(tuple(self.scope_modes).index(self.scope_mode))
            saved = set(self.reference_frames.values())
            self.scope_number.set(
                str(
                    self.reference_frame
                    or (next(iter(saved)) if len(saved) == 1 else "各视野" if saved else 1)
                )
            )
            if self.scope_mode == "all":
                self.scope_row.pack_forget()
            else:
                self.scope_row.pack(after=self.scope_box, anchor="w", pady=(4, 0))
        finally:
            self.syncing_scope = False

    def edit_scope(self, event=None, *_):
        if self.syncing_scope:
            return
        mode = tuple(self.scope_modes)[self.scope_box.current()]
        self.scope_mode = mode
        raw = self.scope_number.get().strip()
        if raw != "各视野" or mode == "all":
            self.reference_frames = {}
            self.reference_frame = (
                int(raw) if mode != "all" and raw.isascii() and raw.isdigit() and len(raw) <= 8 else None
            )
        if mode == "all":
            self.scope_row.pack_forget()
        else:
            self.scope_row.pack(after=self.scope_box, anchor="w", pady=(4, 0))
        self.update_advanced_hint()
        self.setting_changed()

    def toggle_more(self):
        if self.more.winfo_manager():
            self.more.pack_forget()
            self.more_button.configure(text="筛选与追踪（可选）  ▸")
            self.summary_label.pack(after=self.more_button, anchor="w", pady=(7, 0))
        else:
            self.more.pack(after=self.more_button, fill="x", pady=(2, 4))
            self.more_button.configure(text="收起筛选与追踪  ▾")
            self.summary_label.pack_forget()
        self.settings_card.schedule_layout()

    def strength_help(self):
        if not self.relink["enabled"]:
            return "断轨接回已关闭。仍会逐帧追踪，但不额外合并中断的编号。"
        return (f"同一颗球短暂消失后再出现，可尝试沿用原编号。\n"
                f"当前最多跨过 {self.relink['max_gap']} 帧。提高力度可接回更多轨迹，但相邻囊泡更容易串号。缺测帧不会用插值填充。")

    def change_admission(self, *_):
        self.stability = self.admission_modes[self.admission_box.current()]
        self.setting_changed()

    def change_strength(self, *_):
        level = self.strength_value.get()
        if level == relink_level(self.relink):
            return
        next_setting = relink_settings(level)
        if "same_id_gap" in self.relink:
            next_setting["same_id_gap"] = self.relink["same_id_gap"]
        self.relink = next_setting
        self.update_advanced_hint()
        self.setting_changed()

    def quality_limit(self):
        return self.rank_input.get()

    def run_settings(self, *, validate=False):
        try:
            folder = self.app.directory.get().strip()
            if not folder:
                raise ValueError("请选择结果输出目录。")
            # Do not repeatedly resolve a shared path while a slider moves.
            if validate or not self._resolved_output or self._resolved_output[0] != folder:
                self._resolved_output = (folder, Path(folder).expanduser().resolve())
            destination = self._resolved_output[1]
            counts = [int(self.app.tree.item(key, "values")[1]) for key, _ in self.source_signature]
            cohort = resolved_cohort(self.scope_mode, self.reference_frames, self.reference_frame, counts)
            return RunSettings(
                inputs=self.source_signature,
                destination=destination,
                strategy=dict(self.strategy),
                fit=self.profile,
                cohort=cohort,
                relink=dict(self.relink),
                clear=self.clear_only.get(),
                strictness=self.strictness.get(),
                stability=self.stability,
                ranges={unit: self.limits(unit) for unit in self.units},
                top_n=self.quality_limit(),
                quality=dict(self.quality),
                regions=tuple(self.app.region_widths),
            )
        except (OSError, ValueError, RuntimeError) as exc:
            if validate:
                raise ValueError(str(exc)) from exc
            return None

    def remember_full_run(self, project):
        self.detached_trial = None
        self.finished = Path(project)
        self.saved_run = (self.finished, self.run_settings())
        self.use_trial.set(False)
        self.show_input_card()

    def can_continue_review(self):
        if self.finished is None:
            return False
        if not self.app.sources:
            return True
        current = self.run_settings()
        return current is not None and self.saved_run == (self.finished, current)

    def update_source(self, trial, snapshot):
        saved = self.saved_trial if trial else self.saved_run
        path = (self.trial.root if self.trial else None) if trial else self.finished
        if (
            saved
            and saved[0] == path
            and snapshot
            and snapshot.same_context(saved[1])
            and path.parent == snapshot.destination
        ):
            return path
        return None

    def retry_explanation(self):
        """Only inspect the already loaded trial, never parse a full study on hover."""
        snapshot = self.run_settings()
        if self.update_source(True, snapshot):
            from guvstudio.review.plan import plan_update

            try:
                planned = plan_update(
                    self.trial, snapshot.payload(self.selected_count()), workers=self.app.worker_count()
                )
            except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                pass
            else:
                return f"{planned.label}\n{planned.reason}"
        return "按当前设置更新试跑。改变检测策略或试跑范围时会重新核对原图。"

    def clarity_changed(self, *_):
        self.manual_clarity = True
        self.setting_changed()

    def include_irregular_targets(self):
        self.manual_clarity = True
        self.clear_only.set(False)
        self.setting_changed()

    def apply_clarity_preset(self):
        from guvstudio.pipeline.smart_overrides import clarity_preset

        if not self.manual_clarity:
            clear, level = clarity_preset(
                self.strategy.get("detection_policy", "balanced"), self.strategy.get("candidate_mode")
            )
            self.clear_only.set(clear)
            self.strictness.set(level)

    def change_detection_policy(self, event=None):
        from guvstudio.pipeline.smart_overrides import DETECTION_POLICIES

        policy = tuple(DETECTION_POLICIES)[self.detection_box.current()]
        if policy == "balanced":
            self.strategy.pop("detection_policy", None)
        else:
            self.strategy["detection_policy"] = policy
        self.apply_clarity_preset()
        self.update_advanced_hint()
        self.setting_changed()

    def change_outline_mode(self, event=None):
        if self.outline_box.current() == 1:
            self.strategy["candidate_mode"] = "free_outline"
        elif self.outline_box.current() == 0:
            self.strategy.pop("candidate_mode", None)
        self.apply_clarity_preset()
        self.update_advanced_hint()
        self.setting_changed()

    def change_motion(self):
        self.motion.write_to(self.strategy)
        self.setting_changed()

    def sync_saved_view(self):
        """A reopened project has its own recipe. Never display the new-input defaults."""
        root = self.detached_trial or self.finished
        if self.app.sources or not root:
            if self.saved_view.winfo_manager():
                self.saved_view.pack_forget()
                self.data_card.grid_configure(columnspan=1)
                self.settings_card.grid()
                self.show_input_card()
            return
        summary = getattr(self.app, "loaded_summary", None)
        stage = "试跑待调整" if self.detached_trial else "全段待复核"
        if summary and summary.has_report:
            stage = "已有正式统计"
        self.summary.set(stage)
        self.saved_stage.configure(text=stage)
        self.saved_name.configure(text=getattr(self.app, "loaded_name", "") or Path(root).name)
        parts = []
        if summary:
            if summary.fields:
                parts.append(f"{summary.fields} 个视野")
            if summary.frames is not None:
                parts.append(f"共 {summary.frames} 帧")
            if summary.observations is not None:
                parts.append(f"{summary.observations} 条逐球观测")
        self.saved_summary.configure(text=" · ".join(parts))
        self.saved_path.configure(text=str(root))
        self.saved_options.configure(state="disabled" if self.app.busy else "normal")
        self.settings_card.grid_remove()
        self.data_card.grid_configure(columnspan=2)
        self.input.pack_forget()
        self.preview.pack_forget()
        self.saved_view.pack(fill="both", expand=True)
        self.data_card.schedule_layout()

    def sync_controls(self, reset_progress=False):
        app = self.app
        busy = app.busy
        self.sync_saved_view()
        self.analysis_title.configure(text="试跑参数" if self.trial and not self.finished else "2   检测设置")
        self.show_locator_channel()
        for btn in (
            self.add_button,
            self.folder_button,
            self.group_button,
            self.clear_box,
            self.top_box,
            self.trial_box,
            *self.motion.buttons.values(),
            self.advanced_button,
            self.more_button,
            self.choose_output,
            self.output_entry,
        ):
            btn.configure(state="disabled" if busy else "normal")
        for row in self.range_rows.values():
            for widget in row.winfo_children():
                if isinstance(widget, ttk.Entry):
                    widget.configure(state="disabled" if busy else "normal")
        self.remove_button.configure(state="normal" if app.sources and not busy else "disabled")
        self.detection_box.configure(state="disabled" if busy else "readonly")
        self.outline_box.configure(state="disabled" if busy else "readonly")
        from guvstudio.desktop.target_ui import target_choices, target_note

        mode = self.strategy.get("candidate_mode")
        options = target_choices(mode)
        self.outline_box.configure(values=options)
        self.outline_box.current(2 if len(options) > 2 else int(mode == "free_outline"))
        self.target_note.configure(text=target_note(self.strategy, self.clear_only.get()))
        if mode == "free_outline" and self.clear_only.get():
            self.include_irregular.configure(state="disabled" if busy else "normal")
            self.include_irregular.pack(after=self.target_note, anchor="w", pady=(2, 0))
        else:
            self.include_irregular.pack_forget()
        self.input_button.configure(state="normal" if app.sources and not busy else "disabled")
        self.preview_review_button.configure(state="disabled" if busy else "normal")
        self.scope_box.configure(state="disabled" if busy else "readonly")
        self.scope_entry.configure(state="disabled" if busy else "normal")
        self.profile_box.configure(state="disabled" if busy else "readonly")
        self.region_button.configure(state="disabled" if busy else "normal")
        self.app.desk.schedule()
        self.admission_box.configure(state="disabled" if busy else "readonly")
        self.strength_box.configure(state="disabled" if busy else "normal")
        self.strictness.enable(self.clear_only.get() and not busy)
        self.count_box.configure(state="normal" if self.use_trial.get() and not busy else "disabled")
        self.rank_input.lock(busy)
        if self.limit_enabled.get() and not self.rank_input.winfo_manager():
            self.rank_input.pack(fill="x", pady=(3, 0))
        elif not self.limit_enabled.get():
            self.rank_input.pack_forget()
        snapshot = self.run_settings()
        resume = self.can_continue_review()
        preview = self.use_trial.get() and (self.trial is None or self.finished is not None)
        previous = self.update_source(False, snapshot)
        brief = " · ".join(
            (
                "清晰单球" if self.clear_only.get() else "不限形态",
                self.admission_box.choices[self.admission_modes.index(self.stability)],
                f"接回力度 {self.strength_value.get()}"
                if self.strength_label.get() != "自定义"
                else "自定义接回",
                self.rank_input.label(),
            )
        )
        self.parameter_summary.set(brief)
        title = "运行全段并复核"
        note = "全段检测完成后，在复核页确认入选名单。"
        if not app.sources:
            note = "继续分析已有结果，请点「打开项目」。"
            if self.detached_trial:
                title = "继续试跑复核"
                note = "可在试跑复核页调整设置并运行全段"
        if preview and app.sources:
            title = "开始试跑"
            note = "先看少数帧的结果，确认后再分析全段。"
        elif resume:
            title = "继续复核"
            note = "已保存全段结果"
        elif previous:
            title, note = snapshot.update_action(self.saved_run[1])
        elif self.trial and self.finished is None:
            note = "全段沿用当前参数 · 试跑与对比可继续调整"
        if app.sources and (preview or not resume) and not busy:
            note = self.motion.notice(self.scope_mode, self.trial_count.get() if preview else None) or note
        if snapshot is None and app.sources:
            note = "请检查统计范围、筛选参数和保存位置"
        if busy:
            title = {
                "intake": "正在载入",
                "simple_trial": "正在试跑",
                "simple_full": "正在运行全段",
                "archive": "正在打包",
                "web_review": "复核处理中",
            }.get(app.task, "正在处理")
            if app.cancelling.is_set():
                title = "正在取消"
        if busy and not self.progress.winfo_manager():
            self.progress.pack(fill="x", pady=(6, 8), before=self.buttons)
        if not busy:
            self.progress.pack_forget()
        self.run_note.set("" if busy else note)
        ready = app.sources or resume or self.detached_trial
        self.run_button.configure(text=title, state="normal" if ready and not busy else "disabled")
        if self.trial and self.use_trial.get() and not self.finished:
            self.retry_button.pack(side="right", before=self.run_button, padx=6)
            self.retry_button.configure(state="disabled" if busy else "normal")
        else:
            self.retry_button.pack_forget()
        for btn in (
            self.share_button,
            self.review_button,
            self.open_button,
            self.folder_result_button,
            self.cancel_button,
        ):
            btn.pack_forget()
        if self.finished and not busy:
            if not resume or preview:
                self.review_button.pack(side="left", before=self.note_label, padx=(0, 4))
            report_key = (self.finished, app.handled_web_job)
            if self._formal_checked != report_key:
                app.has_formal = (Path(self.finished) / "正式统计/index.html").is_file()
                self._formal_checked = report_key
            if app.has_formal:
                self.open_button.pack(side="left", before=self.note_label, padx=(0, 4))
            self.folder_result_button.pack(side="left", before=self.note_label, padx=(0, 4))
            self.share_button.pack(side="left", before=self.note_label, padx=(0, 6))
            self.note_label.configure(wraplength=215)
        else:
            self.note_label.configure(wraplength=340)
        if app.task in ("intake", "archive", "simple_trial", "simple_full", "web_review"):
            self.cancel_button.pack(side="left", before=self.note_label, padx=4)
            self.cancel_button.configure(state="disabled" if app.cancelling.is_set() else "normal")
        if reset_progress:
            self.progress.configure(value=0)
        self.settings_card.schedule_layout()

    def primary(self):
        if self.app.busy:
            return
        if not self.app.sources and self.detached_trial:
            self.app.open_simple_page(self.detached_trial, review=True)
            return
        self.launch(bool(self.use_trial.get() and self.app.sources and (not self.trial or self.finished)))

    def launch(self, trial):
        if self.app.busy:
            return
        if not trial and self.can_continue_review():
            self.open_review()
        else:
            self.start(trial=trial)

    def start(self, trial):
        app = self.app
        if app.busy or not app.sources:
            return
        if not self.check_trial_draft():
            return
        try:
            snapshot = self.run_settings(validate=True)
            count = self.selected_count() if trial else None
            workers = app.worker_count()
        except ValueError as exc:
            messagebox.showwarning(tr("请检查分析设置"), tr(str(exc)), parent=app.root)
            return

        def progress(done, total, message):
            app.messages.put(("progress", done, total, message))

        existing = self.update_source(trial, snapshot)
        trial_project = self.trial if self.update_source(True, snapshot) else None
        parent_path = self.update_source(False, snapshot) or (trial_project.root if trial_project else None)
        if (
            parent_path is None
            and self.catalog_origin
            and Path(self.catalog_origin).parent == snapshot.destination
        ):
            parent_path = self.catalog_origin
        app.cancelling.clear()
        if existing:
            app.status.set("正在核对已保存的参数与可复用的实测…")
        elif trial:
            app.status.set(f"正在试跑每份数据首个视野的 {count} 帧…")
        else:
            app.status.set("正在准备全段追踪…")
        app.spawn(
            "simple_trial" if trial else "simple_full",
            lambda: run_snapshot(
                snapshot,
                workers=workers,
                count=count,
                existing=existing,
                trial_project=trial_project,
                parent_path=parent_path,
                progress=progress,
                stopped=app.cancelling.is_set,
            ),
        )

    def show_trial(self, path, *, loaded=None, open_browser=True):
        try:
            self.trial = loaded or load_project(path)
        except (OSError, ValueError) as exc:
            self.app.status.set(f"试跑已保存，无法载入桌面画面 · {exc}")
            self.app.open_simple_page(path, review=True)
            return
        config = self.trial.study.get("simpleAnalysis") or {}
        self.app.set_regions(config.get("regionWidths"))
        self.stability = saved_stability(self.trial.study)
        self.relink = normalize_relink(config.get("relink"), legacy="relink" not in config)
        self.update_advanced_hint()
        self.finished = None
        self.trial_settings = (
            config.get("trackingFit", self.profile),
            config.get("trialFrames") or self.selected_count(),
        )
        self.saved_trial = (self.trial.root, self.run_settings())
        self.synced_trial = self.saved_trial[1]
        self.image_key = self.photo_key = None
        self.overlay.clear()
        self.stability_cache = self.ranking_cache = None
        self.field_box.configure(
            values=[f"{f['key']} · {f['source']} · {f['label']}" for f in self.trial.fields]
        )
        self.field_box.current(0)
        self.change_field()
        self.show_preview_card()
        self.app.status.set("试跑完成 · 试跑页调整的分析参数会同步到本项目")
        self.sync_controls()
        if open_browser:
            self.open_preview()

    def update_advanced_hint(self):
        level = relink_level(self.relink)
        if level is None:
            self.strength_label.set("自定义")
        else:
            if self.strength_value.get() != level:
                self.strength_value.set(level)
            anchor = {0: " · 基础追踪", 1: " · 谨慎", 5: " · 均衡", 10: " · 积极", 11: " · 加强", 12: " · 长缺口"}.get(level, "")
            self.strength_label.set(f"{level} / 12{anchor}")
        link = f"接回可空 {self.relink['max_gap']} 帧" if self.relink["enabled"] else "额外接回已关闭"
        bracket = ""
        if self.relink["enabled"] and self.strategy.get("candidate_mode") != "free_outline":
            gap = max(self.relink.get("same_id_gap", 0), self.relink["max_gap"])
            bracket = f" · 原图环边补测最多 {gap} 帧"
            if level in (10, 11, 12):
                bracket += "，另查单帧缺口"
        self.admission_box.current(self.admission_modes.index(self.stability))
        self.strength_hint.set(f"{link}{bracket}。11、12 级容许更长缺口，接回后请核对邻球。")
        scope_label = (
            "统计起点"
            if self.scope_mode == "since"
            else "起始关键帧"
            if self.scope_mode == "forward"
            else "对照帧"
        )
        refs = (
            ("沿用各视野" + scope_label)
            if self.reference_frames
            else (f"{scope_label} {self.reference_frame}" if self.reference_frame is not None else "")
        )
        count = len(self.strategy.keys() - self.motion.variables.keys())
        overrides = f"手动指定 {count} 项" if count else ""
        self.advanced_hint.set(" · ".join(filter(None, (refs, overrides))) or "自动为每个视野选择检测方法")

    def adopt_browser_run(self, path, *, trial, loaded=None):
        """Update the native controls only when the browser was analysing these same inputs."""
        if not self.app.sources:
            return
        from guvstudio.measurement.region_signal import normalize as normalize_regions
        from guvstudio.pipeline.smart_overrides import normalize
        from guvstudio.project.registry import _local_record
        from guvstudio.selection.clear_rules import saved as saved_clarity
        from guvstudio.selection.cohort import normalize as normalize_cohort

        try:
            data = loaded.study if loaded else saved_settings(path)
            registered = json.loads(_local_record(data["study"]).read_text("utf8"))
            for src in registered:
                src.setdefault("brightfield", None)
            current = [dict(asdict(s), channels=None) for s in self.app.sources.values()]
            if json.loads(json.dumps(current)) != registered:
                return
            config = data["simpleAnalysis"]
            settings = data["smartAnalysis"]
            strategy = normalize(config.get("strategy"))
            quality = saved_quality(config)
            scope = normalize_cohort(config.get("cohort"))
            relink = normalize_relink(config.get("relink"), legacy="relink" not in config)
            stability = saved_stability(data)
            fit = config.get("trackingFit", "recommended")
            if fit not in PROFILES:
                return
            widths = normalize_regions(config.get("regionWidths"))
            strictness = saved_clarity(data)
            if trial and (loaded is None or not config.get("trialFrames")):
                return
            ranges = {unit: validate_range(*settings["ranges"][unit]) for unit in self.units}
            clear = settings["clearOnly"]
        except (ValueError, TypeError, OSError, KeyError, AttributeError):
            return
        self.restoring = True
        try:
            if "workers" in config and len(self.app.desk.cards) == 1:
                self.app.params["workers"].set(str(config["workers"]))
            self.restore_analysis(RunSettings(
                inputs=self.source_signature, destination=Path(path).parent, strategy=strategy,
                fit=fit, cohort=scope, relink=relink, clear=clear, strictness=strictness,
                stability=stability, ranges=ranges, top_n=config.get("topN"), regions=widths,
                quality=quality,
            ))
            if trial:
                self.trial_count.set(str(config["trialFrames"]))
                self.use_trial.set(True)
                self.show_trial(path, loaded=loaded, open_browser=False)
            else:
                self.remember_full_run(path)
        finally:
            self.restoring = False
            self.sync_controls()

    def restore_analysis(self, snapshot):
        """Restore exactly the controls that participate in an analysis recipe."""
        from guvstudio.pipeline.smart_overrides import DETECTION_POLICIES

        self.app.set_regions(snapshot.regions)
        self.strategy = dict(snapshot.strategy)
        self.motion.restore(self.strategy)
        policy = self.strategy.get("detection_policy", "balanced")
        self.detection_box.current(tuple(DETECTION_POLICIES).index(policy))
        self.relink = dict(snapshot.relink)
        self.stability = snapshot.stability
        self.scope_mode = snapshot.cohort["mode"]
        self.reference_frames = dict(snapshot.cohort["frames"])
        self.reference_frame = None
        self.show_scope()
        self.update_advanced_hint()
        self.profile_box.current(tuple(PROFILES).index(snapshot.fit))
        self.strictness.set(snapshot.strictness)
        self.clear_only.set(snapshot.clear)
        self.manual_clarity = True
        self.quality = dict(snapshot.quality)
        self.limit_enabled.set(snapshot.top_n is not None)
        self.rank_input.restore(snapshot.top_n)
        for unit, limits in snapshot.ranges.items():
            for var, value in zip(self.ranges[unit], limits):
                var.set(str(value) if value else "")

    def sync_trial_draft(self, root, value, *, launching=False):
        """Apply a browser edit on the Tk thread, scoped to this exact trial."""
        if (self.app.busy or self.finished or not self.saved_trial or not self.trial
                or self.saved_trial[0] != root or self.trial.root != root or not self.synced_trial):
            return True
        web = self.saved_trial[1].with_web_draft(value.get("draft"))
        if web == self.synced_trial:
            return True
        current = self.run_settings()
        if not current or current.inputs != web.inputs:
            if launching:
                raise ValueError("请先核对桌面参数和保存位置，再与试跑页同步。")
            return False
        local = replace(current, destination=web.destination)
        editor = getattr(self.app, "advanced_settings", None)
        if local != web and (local != self.synced_trial or (editor and editor.winfo_exists())):
            self.app.status.set("桌面与试跑页均有改动 · 开始前请选择沿用哪一套")
            if not launching:
                return False
            changed = "、".join(web.changed(local)) or "分析设置"
            decision = messagebox.askyesnocancel(
                tr("选择本次分析参数"),
                tr(f"桌面和试跑页都改过参数，差异项为 {changed}。\n\n"
                "是：使用试跑网页的参数\n否：使用当前桌面参数\n取消：返回检查"),
                parent=self.app.root,
            )
            if decision is None:
                return False
            if not decision:
                self.synced_trial = web
                return True
        if local != web:
            self.restoring = True
            try:
                self.restore_analysis(web)
            finally:
                self.restoring = False
            self.setting_changed()
            self.app.status.set("已同步试跑页 · " + "、".join(web.changed(local) or ("分析设置",)))
        self.synced_trial = web
        return True

    def check_trial_draft(self):
        """Also check at launch: the most recent callback could still be in the UI queue."""
        if self.finished or not self.trial or not self.synced_trial or not self.app.review_server:
            return True
        from guvstudio.review.drafts import read_draft

        root = self.trial.root
        try:
            return self.sync_trial_draft(root, read_draft(root), launching=True)
        except (OSError, ValueError, KeyError, RuntimeError, TypeError) as exc:
            messagebox.showwarning(
                tr("未能核对试跑参数"), tr(f"{exc}\n请在试跑网页核对后运行全段。"), parent=self.app.root
            )
            return False

    def change_field(self, *_):
        self.frame_index = 0
        self.highlight = None
        self.drawn_assignment = None
        self.queue_draw()

    def move_frame(self, step):
        n = len(self.trial.fields[self.field_box.current()]["frames"])
        self.frame_index = max(0, min(n - 1, self.frame_index + step))
        self.queue_draw()

    def queue_draw(self, *_):
        if self.trial and self.page == "preview":
            if self.render_job:
                self.after_cancel(self.render_job)
            self.render_job = self.after(45, self.draw)

    def pick_object(self, event):
        self.canvas.focus_set()
        if not self.overlay.visible:
            return
        hits = [
            (d / max(1, r), id_)
            for x, y, r, id_ in self.pick_points
            if (d := ((event.x - x) ** 2 + (event.y - y) ** 2) ** 0.5) <= max(4, r)
        ]
        self.highlight = min(hits)[1] if hits else None
        self.queue_draw()

    def draw(self):
        self.render_job = None
        if not self.trial or self.page != "preview":
            return
        field = self.trial.fields[self.field_box.current()]
        n = self.frame_index
        frames = field["frames"]
        frame = frames[n]
        self.prev_button.configure(state="normal" if n else "disabled")
        self.next_button.configure(state="normal" if n + 1 < len(frames) else "disabled")
        self.frame_label.configure(text=f"第 {frame['sourceFrame']} 帧 · 共 {len(frames)} 帧")
        self.track_label.configure(text="")
        self.pick_points = []
        profile, count = self.trial_settings
        fits = field.get("simpleFits") or {}
        actual = fits.get("recommended") if self.profile == "recommended" else self.profile
        mapped = (fits.get("profiles") or {}).get(actual)
        config = self.trial.study.get("simpleAnalysis", {})
        changed_relink = self.relink != normalize_relink(config.get("relink"), legacy="relink" not in config)
        audit = (
            field.get("relinkAudit")
            if actual == fits.get("current")
            else fits.get("relinkAudits", {}).get(actual)
        )
        if changed_relink and audit is not None:
            mapped = self.project_relink(field, mapped, audit)
        signed = mapped[n] if mapped is not None else None
        if signed is not None and len(signed) != len(frame["objects"]):
            signed = None
        cached = (bool(actual) and actual == fits.get("current")) or signed is not None
        previous = config.get("strategy") or {}
        changes = {k for k in self.strategy.keys() | previous.keys() if self.strategy.get(k) != previous.get(k)}
        if changed_relink and audit is None:
            note = "缩略图沿用已保存编号。请重新试跑以生成断轨接回证据。"
        elif self.profile != profile and not cached:
            note = "缩略图沿用试跑时的编号。重新试跑可更新追踪。"
        elif changes - self.motion.variables.keys():
            note = "检测或测量设置已改，重新试跑可更新边界和信号。"
        elif "drift_tracking" in changes:
            note = "缩略图沿用试跑编号。重新试跑或运行全段后更新追踪。"
        elif "split_detection" in changes:
            note = "分裂检测设置将在下次运行时生效。"
        elif self.use_trial.get() and self.trial_count.get().strip() != str(count):
            note = "已更改试跑帧数，重新试跑可查看新的帧段。"
        else:
            note = self.motion.notice(self.scope_mode, len(frames))
        from guvstudio.review.plan import bracket_required

        if len(frames) >= 3 and bool((field.get("bracketRecovery") or {}).get("enabled")) != bracket_required(
            field, self.relink
        ):
            note = "当前显示已保存的观测。重新试跑或运行全段后，可查看本档的单帧缺口补测结果。"
        snapshot = self.run_settings()
        if snapshot and self.saved_trial:
            saved = self.saved_trial[1]
            if (
                snapshot.same_context(saved)
                and snapshot.cohort != saved.cohort
                and "forward" in (snapshot.cohort["mode"], saved.cohort["mode"])
            ):
                note = "追踪起点已改。需要更新试跑后才能查看新的编号。"
            elif snapshot.same_context(saved) and snapshot.regions != saved.regions and not note:
                note = "膜区已改。重新试跑或运行全段时会更新区域荧光。"
        self.stale_label.configure(text=note)
        if note:
            self.stale_label.pack(anchor="w")
        else:
            self.stale_label.pack_forget()
        try:
            lo, hi = self.limits(field["spatialUnit"])
            top_n = self.quality_limit()
        except ValueError as exc:
            self.overlay.clear()
            self.counts_label.configure(text=str(exc))
            return
        if field["locator"] not in frame["images"]:
            self.overlay.clear()
            self.counts_label.configure(text="这一帧缺少定位原图。")
            return
        path = self.trial.root / "frames" / field["key"] / f"{n + 1:02}_c{field['locator']}.webp"
        ratio = self.trial.study["preview"] / field["native"]
        if self.image_key != path:
            try:
                with Image.open(path) as opened:
                    self.original_image = opened.crop(
                        (0, 0, max(1, round(field["width"] * ratio)), max(1, round(field["height"] * ratio)))
                    )
            except (ValueError, OSError):
                self.overlay.clear()
                self.counts_label.configure(text="缺少预览文件，请检查项目文件夹或重新试跑。")
                return
            self.image_key = path
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        orig = self.original_image
        scale = min(w / orig.width, h / orig.height)
        nw, nh = max(1, round(orig.width * scale)), max(1, round(orig.height * scale))
        x0, y0 = (w - nw) / 2, (h - nh) / 2
        photo_key = (path, nw, nh)
        if self.photo_key != photo_key or self.photo is None:
            self.photo = ImageTk.PhotoImage(
                orig.resize((nw, nh), Image.Resampling.BILINEAR), master=self.canvas
            )
            self.photo_key = photo_key
        self.overlay.prepare((path, w, h), self.photo, x0, y0, scale)

        def empty_overlay():
            self.overlay.clear()
            self.canvas.create_image(x0, y0, image=self.photo, anchor="nw")

        strictness = self.strictness.get()
        spec = SelectionSpec(
            metric="measured",
            minimum=lo or None,
            maximum=hi or None,
            clear_only=self.clear_only.get(),
            clear_strictness=strictness,
        )
        choice = FieldSelection(field, spec)
        ids = (
            [fixed_guv_id(field["key"], abs(v)) for v in signed]
            if signed is not None
            else [o[0] for o in frame["objects"]]
        )
        from guvstudio.selection.track_stability import evaluate

        target_ref = (
            self.reference_frames.get(field["key"], frames[0]["sourceFrame"])
            if self.reference_frames
            else self.reference_frame
        )
        start_index = 0
        if self.scope_mode != "all" and not target_ref:
            empty_overlay()
            self.counts_label.configure(text="请输入从 1 开始的原始帧号。")
            return
        if self.scope_mode in ("since", "forward", "anchor") and target_ref is not None:
            if frame["sourceFrame"] < target_ref:
                empty_overlay()
                self.counts_label.configure(text=f"早于统计起点第 {target_ref} 帧，本帧不参与统计。")
                self.track_label.configure(text="")
                return
            start_index = next(i for i, f in enumerate(frames) if f["sourceFrame"] >= target_ref)
            if self.scope_mode == "since":
                target_ref = None
        work_field = dict(field, frames=frames[start_index:]) if start_index else field
        work_ids = mapped[start_index:] if mapped is not None else None
        local_index = n - start_index
        stable_key = (
            self.trial.root,
            field["key"],
            start_index,
            self.stability,
            self.clear_only.get(),
            strictness,
            actual,
            tuple(self.relink.items()),
        )
        if self.stability_cache is None or self.stability_cache[0] != stable_key:
            stable = evaluate(
                work_field,
                self.stability,
                clear_only=self.clear_only.get(),
                clear_strictness=strictness,
                id_frames=work_ids,
            )
            self.stability_cache = stable_key, stable
        stable = self.stability_cache[1]
        stable_rows = set(stable["kept"][local_index])
        members = None
        if target_ref is not None:
            ref_index = next(
                (i for i, f in enumerate(work_field["frames"]) if f["sourceFrame"] == target_ref), None
            )
            if ref_index is None:
                empty_overlay()
                self.counts_label.configure(
                    text=f"对照第 {target_ref} 帧超出本次试跑，重新试跑即可查看入组编号。"
                )
                self.track_label.configure(text="")
                return
            anchors = work_field["frames"][ref_index]["objects"]
            anchor_ids = (
                [fixed_guv_id(field["key"], abs(v)) for v in work_ids[ref_index]]
                if signed is not None
                else [obj[0] for obj in anchors]
            )
            members = {
                guv
                for guv, obj in zip(anchor_ids, anchors, strict=True)
                if choice.disposition(obj) == "selected"
            }
            stable_members = members & {anchor_ids[j] for j in stable["kept"][ref_index]}
            shape_choice = FieldSelection(
                field, SelectionSpec(clear_only=self.clear_only.get(), clear_strictness=strictness)
            )
        ranked_rows = None
        if top_n is not None:
            from guvstudio.selection.best_tracks import rank

            cache_key = (stable_key, ranking_rule.parts(top_n), lo, hi, target_ref, tuple(self.quality.items()))
            if self.ranking_cache is None or self.ranking_cache[0] != cache_key:
                ranking = rank(
                    work_field,
                    top_n=top_n,
                    quality=self.quality,
                    clear_only=self.clear_only.get(),
                    clear_strictness=strictness,
                    size_range=(lo, hi),
                    reference_frame=target_ref,
                    id_frames=work_ids,
                    stability=self.stability,
                    stability_result=stable,
                )
                self.ranking_cache = cache_key, ranking
            ranking = self.ranking_cache[1]
            ranked_rows = set(ranking["kept"][local_index])
        if self.highlight and self.drawn_assignment:
            old_key, old_n, old_profile, old_ids = self.drawn_assignment
            if old_profile != (self.profile, tuple(self.relink.items())):
                same_observations = old_key == field["key"] and old_n == n
                self.highlight = (
                    ids[old_ids.index(self.highlight)]
                    if same_observations and self.highlight in old_ids
                    else None
                )
        self.drawn_assignment = field["key"], n, (self.profile, tuple(self.relink.items())), ids
        self.track_label.configure(
            text=f"{self.highlight} · 本帧缺测" if self.highlight else "点击球可查看编号，翻帧跟随同一编号。"
        )
        selected = deferred = 0
        for i, obj in enumerate(frame["objects"]):
            guv = ids[i]
            reason = (
                choice.disposition(obj)
                if members is None
                else (shape_choice.disposition(obj) if guv in members else "not_reference")
            )
            if reason == "selected" and i not in stable_rows:
                reason = "stability_pending"
                deferred += 1
            elif reason == "selected" and members is not None and guv not in stable_members:
                reason = "reference_unstable"
            if ranked_rows is not None:
                if i in ranked_rows:
                    reason = "selected"
                elif reason == "selected":
                    reason = "quality_excluded"
            keep = reason == "selected"
            selected += int(keep)
            poly = obj[21] or obj[10]
            active = guv == self.highlight
            color = (
                "#fff359"
                if active
                else "#55f5a8"
                if keep
                else "#efb351"
                if reason == "stability_pending"
                else "#ee9379"
            )
            circle = obj[18] if field.get("circleSize") and obj[4] and obj[4] > 0 else None
            cx, cy = circle[:2] if circle else obj[1:3]
            x = x0 + ((cx + 0.5) * ratio - 0.5) * scale
            y = y0 + ((cy + 0.5) * ratio - 0.5) * scale
            d = choice.diameter(obj)
            radius = d * ratio * scale / (2 * field["pixelScale"]) if d else 2
            if circle:
                radius = circle[2] * ratio * scale
            self.pick_points.append((x, y, radius, guv))
            self.overlay.paint(i, x, y, radius, circle, poly, color, active)
            if active:
                detail = {
                    "selected": "保留",
                    "out_of_range": "直径超出范围",
                    "unmeasured": "缺少筛选直径",
                    "quality_excluded": "本帧未入选，复核页可查看排名与原因",
                    "not_reference": "未在对照帧入组",
                    "reference_unstable": "对照帧稳定证据不足",
                    "stability_pending": {
                        "provisional": "身份待定",
                        "invalid_geometry": "圆心或尺寸证据不足",
                        "missing_edge": "原图边缘证据不足",
                        "short_segment": "同一编号的可信观测帧数不足",
                    }.get(stable["reasons"][local_index][i], "稳定证据不足"),
                }.get(reason, "形态排除")
                diameter = f"{d:.2f} {field['spatialUnit']}" if d is not None else "缺测"
                provisional = signed[i] < 0 if signed is not None else choice.provisional(obj)
                pending = " · 身份待定" if provisional else ""
                recovered = " · 弱边缘补检" if "弱边缘补检" in (obj[9] or "") else ""
                self.track_label.configure(text=f"{guv} · 等效直径 {diameter} · {detail}{pending}{recovered}")
        prefix = (f"{ranking_rule.label(top_n)} · 可排名 {ranking['eligible']} 条 · "
                  f"试跑入选 {len(ranking['selected'])} 条 · " if ranked_rows is not None else "")
        count = f"检出 {len(frame['objects'])} · 入选 {selected} · 待定 {deferred} · 排除 {len(frame['objects']) - selected - deferred}"
        recovered = sum("弱边缘补检" in (obj[9] or "") for obj in frame["objects"])
        if recovered:
            count += f" · 补检 {recovered}"
        if self.stability != "off" and not stable["assessable"]:
            count += " · 单帧无法判定跨帧稳定"
        self.counts_label.configure(text=prefix + count)

    def project_relink(self, field, mapped, audit):
        from guvstudio.tracking.track_relink import passes

        rows = (
            [row.copy() for row in mapped]
            if mapped is not None
            else [
                [
                    int(obj[0].rsplit("_G", 1)[1]) * (-1 if obj[8] == "身份待定" else 1)
                    for obj in fr["objects"]
                ]
                for fr in field["frames"]
            ]
        )
        by_frame = {fr["sourceFrame"]: row for fr, row in zip(field["frames"], rows, strict=True)}
        if audit.get("version") == 2:
            from guvstudio.tracking.track_relink import resolve

            targets = resolve(audit, self.relink)
            for p in audit["proposals"]:
                for frame, j, source in zip(
                    p["frames"], p["observationIndices"], p["sourceIds"], strict=True
                ):
                    by_frame[frame][j] = targets.get(p["fragment"], source)
            return rows
        for p in audit["proposals"]:
            if p.get("blocked") or p["accepted"] == passes(p, self.relink):
                continue
            for frame, j, source in zip(p["frames"], p["observationIndices"], p["sourceIds"], strict=True):
                by_frame[frame][j] = source if p["accepted"] else p["old"]
        return rows

    def open_folder(self):
        if self.finished and not self.app.busy:
            self.app.output = self.finished
            self.app.open_folder()

    def open_result(self):
        if self.finished:
            self.app.open_simple_page(self.finished, page="正式统计/index.html")

    def share(self):
        if self.finished and not self.app.busy:
            self.app.output = self.finished
            self.app.pack()

    def open_review(self):
        if not self.finished:
            return
        current = self.run_settings()
        prior = self.saved_run[1] if self.saved_run and self.saved_run[0] == self.finished else None
        params = None
        if prior and current and current.inputs == prior.inputs:
            # Do not load a possibly gigabyte-sized study to find its first frame.
            # Omit redundant filters so an existing browser draft can still be restored.
            params = {"workers": self.app.worker_count()}
            if current.changed(prior):
                first = {"key": "01_00", "spatialUnit": self.units[0]}
                frame = prior.cohort["frames"].get("01_00", 1) if prior.cohort["mode"] == "forward" else 1
                params = current.query(first, frame, self.app.worker_count())
        self.app.open_simple_page(self.finished, query=params)

    def review_params(self, project, field, source_frame):
        snapshot = self.run_settings(validate=True)
        n = self.selected_count() if project is self.trial and self.use_trial.get() else None
        return snapshot.query(field, source_frame, self.app.worker_count(), n)

    def open_preview(self):
        if self.trial:
            if not self.check_trial_draft():
                return
            field = self.trial.fields[self.field_box.current()]
            try:
                params = self.review_params(
                    self.trial, field, field["frames"][self.frame_index]["sourceFrame"]
                )
                if self.synced_trial and self.run_settings() == self.synced_trial:
                    params = {k: v for k, v in params.items() if k in ("field", "frame", "workers", "trialFrames")}
            except ValueError as exc:
                messagebox.showwarning(tr("请检查分析设置"), tr(str(exc)), parent=self.app.root)
                return
            if self.highlight:
                params["guv"] = self.highlight
            self.app.open_simple_page(self.trial.root, review=True, query=params)
