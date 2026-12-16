"""Interactive post-analysis screening of saved, per-frame GUV observations."""

import json
import os
import tkinter as tk
from collections import Counter, OrderedDict
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import filedialog, ttk

import numpy as np
from PIL import Image, ImageTk

from guvstudio.desktop.clear_strictness_ui import StrictnessPicker
from guvstudio.selection import postselection

MODES = {"逐帧筛选": "per_frame", "对照帧固定编号": "reference"}
METRICS = {"正式实测轮廓等效直径": "measured", "检测等效直径": "detected"}
STATUS = {
    "selected": "保留",
    "missing": "保留编号，本帧缺测",
    "unmeasured": "筛选帧缺少尺寸",
    "out_of_range": "超出范围",
    "uncertain": "排除身份待定",
    "not_reference": "未在对照帧入选",
}
STATUS.update(
    shape_excluded="形态排除", shape_blocked="入组编号当帧形态排除", reference_shape="对照帧形态排除"
)
COLORS = {"shape": "#ff79c6", "selected": "#51e5a2", "excluded": "#ff8473", "unmeasured": "#65c6ff"}
SCOPES = ("当前视野", "同单位视野", "全部视野")
SAVED_SCOPE = "已载入的一组视野"


def open_dialog(parent, project_path=None, on_export=None):
    return PostselectionDialog(parent, project_path, on_export)


def _open_local(path):
    os.startfile(str(path))


def _frame_image(project, field, index, attachment=None):
    frame = field["frames"][index]
    side = int(project.study.get("preview", 976))
    native = float(field.get("native") or max(field["width"], field["height"]))
    width, height = int(field["width"]), int(field["height"])
    locator = field.get("locator")
    if attachment is not None:
        dataset, scene, z, channel = attachment
        raw = dataset.plane(scene, z, int(frame["sourceFrame"]) - 1, channel)
        if tuple(raw.shape) != (height, width):
            raise ValueError("原始定位帧尺寸与母项目不符")
        from guvstudio.imaging import display

        limits = np.percentile(raw[::4, ::4], [2, 99.6])
        pixels = np.empty(raw.shape, dtype="uint8")
        for row in range(0, height, 192):
            pixels[row : row + 192] = display.displayed(raw[row : row + 192].astype("float32"), limits)
        return Image.fromarray(pixels), "原始定位通道"
    if locator is None or locator not in frame.get("images", []):
        return None, "本帧定位通道图像缺测"
    key = field["key"]
    # Only read the expected project-relative frame path.
    base = (project.root / "frames").resolve()
    path = (base / key / f"{index + 1:02}_c{int(locator)}.webp").resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return None, "项目内缺少本帧定位通道图像"
    with Image.open(path) as saved:
        w = min(saved.width, max(1, round(width * side / native)))
        h = min(saved.height, max(1, round(height * side / native)))
        return saved.crop((0, 0, w, h)).convert("L"), "项目内定位通道预览"


class ImagePane:
    def __init__(self, parent, on_pick):
        self.canvas = tk.Canvas(parent, background="#14242a", highlightthickness=0)
        self.on_pick = on_pick
        self.image = self.photo = None
        self.field = None
        self.rows = []
        self.side = 976
        self.zoom = 1.0
        self.center = (0.0, 0.0)
        self.transform = self.press = None
        self.highlight = None
        self.overlay = True
        self.show_rejected = True
        self.message = ""
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<MouseWheel>", lambda e: self.scale(1.3 if e.delta > 0 else 1 / 1.3, e.x, e.y))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)

    def set_field(self, field, side):
        self.field, self.side = field, side
        self.image = self.photo = None
        self.rows = []
        self.highlight = None
        self.fit()

    def fit(self):
        self.zoom = 1.0
        if self.field:
            self.center = (self.field["width"] / 2, self.field["height"] / 2)
        self.draw()

    def scale(self, factor, x=None, y=None):
        if not self.transform:
            return
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        x, y = w / 2 if x is None else x, h / 2 if y is None else y
        sc, left, top = self.transform
        new = min(48.0, max(1.0, self.zoom * factor))
        ns = sc * new / self.zoom
        self.center = (left + x / sc - (x - w / 2) / ns, top + y / sc - (y - h / 2) / ns)
        self.zoom = new
        self.draw()

    def draw(self):
        c = self.canvas
        c.delete("all")
        if not self.field:
            c.create_text(
                max(1, c.winfo_width()) / 2,
                max(1, c.winfo_height()) / 2,
                text="打开逐帧全场分析项目后，可查看原图与筛选结果",
                fill="#bbcece",
            )
            return
        w, h = max(1, c.winfo_width()), max(1, c.winfo_height())
        W, H = self.field["width"], self.field["height"]
        scale = self.zoom * min(w / W, h / H)
        vw, vh = w / scale, h / scale
        cx = W / 2 if vw >= W else min(W - vw / 2, max(vw / 2, self.center[0]))
        cy = H / 2 if vh >= H else min(H - vh / 2, max(vh / 2, self.center[1]))
        left, top = cx - vw / 2, cy - vh / 2
        self.transform = scale, left, top
        self.center = cx, cy
        if self.image:
            fx, fy = self.image.width / W, self.image.height / H
            extent = (left * fx, top * fy, (left + vw) * fx, (top + vh) * fy)
            shown = self.image.transform(
                (w, h), Image.Transform.EXTENT, extent, resample=Image.Resampling.BILINEAR, fillcolor=18
            )
            self.photo = ImageTk.PhotoImage(shown, master=c)
            c.create_image(0, 0, image=self.photo, anchor="nw")
        if not self.image:
            c.create_text(w / 2, h / 2, text=self.message or "正在读取图像…", fill="#d5e1e0")
        if self.overlay:
            self.draw_rows()

    def draw_rows(self):
        c = self.canvas
        c.delete("outline")
        if not self.field or not self.transform or not self.overlay:
            return
        scale, left, top = self.transform
        native = self.field.get("native") or max(self.field["width"], self.field["height"])
        factor = native / self.side
        for row in self.rows:
            if not self.show_rejected and row["status"] != "selected":
                continue
            obj = row["object"]
            if obj is None or obj[1] is None or obj[2] is None:
                continue
            x = (obj[1] - left) * scale
            y = (obj[2] - top) * scale
            selected = row["id"] == self.highlight
            kind = (
                "shape"
                if "shape" in row["status"]
                else (
                    "selected"
                    if row["selected"]
                    else ("unmeasured" if row["status"] == "unmeasured" else "excluded")
                )
            )
            color = COLORS[kind]
            width = 3.5 if selected else 1.4
            # Prefer the measured contour when available, then the stored localization contour.
            poly = (obj[21] if len(obj) > 21 and obj[21] else None) or (obj[10] if len(obj) > 10 else None)
            draw_options = dict(fill=color, width=width, tags=("outline", row["id"]))
            if row["diameter"] is None:
                draw_options["dash"] = (4, 3)
            if poly and len(poly) >= 6:
                pts = (np.asarray(poly).reshape(-1, 2) + 0.5) * factor - 0.5
                pts = (pts - (left, top)) * scale
                if (
                    pts[:, 0].max() < 0
                    or pts[:, 1].max() < 0
                    or pts[:, 0].min() > c.winfo_width()
                    or pts[:, 1].min() > c.winfo_height()
                ):
                    continue
                c.create_line(np.vstack((pts, pts[0])).ravel().tolist(), **draw_options)
            else:
                # A cross denotes a recorded center without assigning an invented boundary.
                c.create_line(x - 4, y, x + 4, y, **draw_options)
                c.create_line(x, y - 4, x, y + 4, **draw_options)
            if selected:
                c.create_text(x + 6, y - 6, text=row["id"], fill="white", anchor="sw", tags="outline")

    def _press(self, e):
        self.press = (e.x, e.y, self.center)

    def _drag(self, e):
        if self.press and self.transform and self.zoom > 1:
            x, y, center = self.press
            self.center = (
                center[0] + (x - e.x) / self.transform[0],
                center[1] + (y - e.y) / self.transform[0],
            )
            self.draw()

    def _release(self, e):
        if not self.press or not self.transform:
            return
        x, y, _ = self.press
        self.press = None
        if not self.overlay:
            return
        if abs(e.x - x) + abs(e.y - y) > 5:
            return
        sc, left, top = self.transform
        px, py = left + e.x / sc, top + e.y / sc
        choices = []
        for row in self.rows:
            if not self.show_rejected and row["status"] != "selected":
                continue
            obj = row["object"]
            if obj is None or obj[1] is None:
                continue
            d = ((px - obj[1]) ** 2 + (py - obj[2]) ** 2) ** 0.5
            diam = row["diameter"] or (obj[4] if len(obj) > 4 else None)
            r = float(diam) / (2 * (self.field.get("pixelUm") or 1)) if diam else 0
            if d <= max(7 / sc, r * 1.3):
                choices.append((d, row["id"]))
        if choices:
            self.on_pick(min(choices)[1])


class PostselectionDialog:
    def __init__(self, parent, project_path, on_export):
        self.win = tk.Toplevel(parent)
        self.win.title("GUV 后筛 · 已分析项目")
        self.win.transient(parent)
        self.win.geometry(
            f"{min(1220, self.win.winfo_screenwidth() - 55)}x{min(850, self.win.winfo_screenheight() - 90)}"
        )
        self.win.minsize(
            min(820, self.win.winfo_screenwidth() - 65), min(580, self.win.winfo_screenheight() - 100)
        )
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.on_export = on_export
        self.project = self.selection = self.field = None
        self.saved_keys = []
        self.preview = {"rows": [], "counts": {}}
        self.times = []
        self.index = 0
        self.queue = Queue()
        self.closed = False
        self.load_ticket = self.img_ticket = 0
        self.exporting = False
        self.stop_export = Event()
        self.latest = None
        self.cache = OrderedDict()
        self.attachments = {}
        self.timer = self.settings_timer = None
        self.changing = False

        def var(value=""):
            return tk.StringVar(self.win, value)

        self.project_label = var("尚未打开母项目")
        self.location = var()
        self.field_label = var()
        self.mode = var(next(iter(MODES)))
        self.metric = var(next(iter(METRICS)))
        self.low = var()
        self.high = var()
        self.ref = var("1")
        self.frame = var("1")
        self.exclude = tk.BooleanVar(self.win, False)
        self.clear_only = tk.BooleanVar(self.win, False)
        self.shape_supported = False
        self.clear_preference = False
        self.show_rejected = tk.BooleanVar(self.win, True)
        self.show_outline = tk.BooleanVar(self.win, True)
        self.scope = var(SCOPES[0])
        self.unit = var()
        self.selected_id = var()
        self.detail = var("点击轮廓，或输入 GUV 编号并按回车。")
        self.counts = var()
        self.status = var("请选择含 data/study.js 的逐帧全场分析项目。")
        self.image_info = var()
        self.metric_note = var()
        self._build()
        self.win.bind("<Control-Return>", self._export_key)
        for v in (self.low, self.high, self.ref, self.exclude, self.clear_only, self.mode, self.metric):
            v.trace_add("write", self._schedule)
        self.timer = self.win.after(50, self._poll)
        if project_path:
            self.open_project(project_path)
        self.win.grab_set()

    def _build(self):
        p = ttk.Frame(self.win, padding=9)
        p.pack(fill="both", expand=True)
        p.columnconfigure(0, weight=1)
        p.rowconfigure(2, weight=1)
        top = ttk.Frame(p)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Button(top, text="打开结果文件夹…", command=self.choose_project).pack(side="left")
        ttk.Button(top, text="选择项目文件…", command=self.choose_file).pack(side="left", padx=4)
        ttk.Label(top, textvariable=self.project_label).pack(side="left", padx=8)
        self.load_rules = ttk.Button(top, text="载入筛选条件…", command=self.choose_settings)
        self.load_rules.pack(side="right", padx=4)
        self.load_rules.state(["disabled"])
        self.project_notes = ttk.Button(top, text="母项目范围说明", command=self.show_notes)
        self.project_notes.pack(side="right")
        self.project_notes.state(["disabled"])
        nav = ttk.Frame(p)
        nav.grid(row=1, column=0, sticky="ew", pady=(0, 5))
        ttk.Label(nav, text="视野").pack(side="left")
        self.field_box = ttk.Combobox(nav, textvariable=self.field_label, state="readonly", width=32)
        self.field_box.pack(side="left", padx=(4, 9))
        self.field_box.bind("<<ComboboxSelected>>", lambda _: self._set_field())
        ttk.Label(nav, text="查看原始帧").pack(side="left")
        ttk.Button(nav, text="‹", width=3, command=partial(self._step, -1)).pack(side="left", padx=(4, 0))
        fr = ttk.Entry(nav, textvariable=self.frame, width=5, justify="center")
        fr.pack(side="left")
        fr.bind("<Return>", lambda _: self._goto())
        ttk.Button(nav, text="›", width=3, command=partial(self._step, 1)).pack(side="left")
        ttk.Button(nav, text="转到", command=self._goto).pack(side="left", padx=4)
        self.timeline = ttk.Scale(nav, from_=0, to=1, command=self._slide)
        self.timeline.pack(side="left", fill="x", expand=True, padx=5)
        center = ttk.Panedwindow(p, orient="horizontal")
        center.grid(row=2, column=0, sticky="nsew")
        left = ttk.Frame(center)
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        center.add(left, weight=4)
        tint = ttk.Frame(left)
        tint.grid(row=0, column=0, sticky="ew", pady=(0, 3))
        ttk.Checkbutton(tint, text="轮廓", variable=self.show_outline, command=self._toggle).pack(side="left")
        ttk.Checkbutton(tint, text="显示未选", variable=self.show_rejected, command=self._toggle).pack(
            side="left"
        )
        for color, title in (
            (COLORS["shape"], "形态排除"),
            (COLORS["selected"], "保留"),
            (COLORS["excluded"], "不符合"),
            (COLORS["unmeasured"], "缺尺寸"),
        ):
            tk.Label(tint, text=title, bg="#163239", fg=color, padx=6, pady=2).pack(side="left", padx=1)
        ttk.Button(tint, text="全图", command=lambda: self.view.fit()).pack(side="right")
        ttk.Button(tint, text="＋", width=3, command=lambda: self.view.scale(1.4)).pack(side="right")
        ttk.Button(tint, text="－", width=3, command=lambda: self.view.scale(1 / 1.4)).pack(side="right")
        self.view = ImagePane(left, self._pick)
        self.view.canvas.grid(row=1, column=0, sticky="nsew")
        info = ttk.Frame(left)
        info.grid(row=2, column=0, sticky="ew")
        ttk.Label(info, textvariable=self.image_info).pack(side="left")
        ttk.Button(info, text="关联原始数据…", command=self.attach_original).pack(side="right")
        right = ttk.Frame(center, width=315, padding=(14, 4, 3, 0))
        center.add(right, weight=0)
        right.columnconfigure(0, weight=1)
        r = 0

        def title(txt):
            nonlocal r
            ttk.Label(right, text=txt).grid(row=r, column=0, sticky="w", pady=(5, 1))
            r += 1

        def box(var, values):
            nonlocal r
            item = ttk.Combobox(right, textvariable=var, values=values, state="readonly", width=31)
            item.grid(row=r, column=0, sticky="ew")
            r += 1
            return item

        title("筛选方式")
        box(self.mode, tuple(MODES))
        title("直径口径")
        box(self.metric, tuple(METRICS))
        title("直径范围（留空或 0 表示该端不限）")
        band = ttk.Frame(right)
        band.grid(row=r, column=0, sticky="w")
        r += 1
        for txt, var in (("最小", self.low), ("最大", self.high)):
            ttk.Label(band, text=txt).pack(side="left")
            ttk.Entry(band, textvariable=var, width=8).pack(side="left", padx=(3, 6))
        ttk.Label(band, textvariable=self.unit).pack(side="left")
        title("固定成员的对照原始帧")
        line = ttk.Frame(right)
        line.grid(row=r, column=0, sticky="ew")
        r += 1
        self.ref_entry = ttk.Entry(line, textvariable=self.ref, width=7)
        self.ref_entry.pack(side="left")
        self.ref_btn = ttk.Button(line, text="使用查看帧", command=lambda: self.ref.set(self.frame.get()))
        self.ref_btn.pack(side="left", padx=4)
        ttk.Checkbutton(right, text="排除身份待定的编号", variable=self.exclude).grid(
            row=r, column=0, sticky="w"
        )
        r += 1
        self.clear_box = ttk.Checkbutton(
            right, text="只统计清晰近圆的单球", variable=self.clear_only, command=self._change_quality
        )
        self.clear_box.grid(row=r, column=0, sticky="w")
        self.clear_box.state(["disabled"])
        r += 1
        self.strictness = StrictnessPicker(right, self._schedule)
        self.strictness.grid(row=r, column=0, sticky="w")
        r += 1
        self.strictness.enable(False)
        ttk.Label(right, textvariable=self.metric_note, wraplength=288, foreground="#496266").grid(
            row=r, column=0, sticky="ew", pady=(0, 6)
        )
        r += 1
        ttk.Separator(right).grid(row=r, column=0, sticky="ew", pady=4)
        r += 1
        ttk.Label(right, textvariable=self.counts, wraplength=285, justify="left").grid(
            row=r, column=0, sticky="w"
        )
        r += 1
        title("跟随 GUV 编号")
        self.id_box = ttk.Combobox(right, textvariable=self.selected_id, width=28)
        self.id_box.grid(row=r, column=0, sticky="ew")
        r += 1
        self.id_box.bind("<<ComboboxSelected>>", lambda _: self._locate_id())
        self.id_box.bind("<Return>", lambda _: self._locate_id())
        ttk.Label(right, textvariable=self.detail, wraplength=288, justify="left").grid(
            row=r, column=0, sticky="ew", pady=(4, 0)
        )
        export = ttk.Frame(p)
        export.grid(row=3, column=0, sticky="ew", pady=(8, 3))
        export.columnconfigure(4, weight=1)
        ttk.Label(export, text="导出").grid(row=0, column=0)
        self.scope_box = ttk.Combobox(
            export, textvariable=self.scope, values=SCOPES, state="readonly", width=15
        )
        self.scope_box.grid(row=0, column=1, padx=4)
        ttk.Button(export, text="保存位置…", command=self.choose_destination).grid(row=0, column=2, padx=4)
        ttk.Entry(export, textvariable=self.location).grid(row=0, column=4, sticky="ew", padx=4)
        self.export_button = ttk.Button(export, text="导出新结果", command=self.export)
        self.export_button.grid(row=0, column=5, padx=3)
        self.export_button.state(["disabled"])
        self.cancel_button = ttk.Button(export, text="取消导出", command=self.stop_export.set)
        self.cancel_button.grid(row=0, column=6, padx=3)
        self.cancel_button.state(["disabled"])
        self.open_button = ttk.Button(export, text="查看导出", command=self.open_result)
        self.open_button.grid(row=0, column=7)
        self.open_button.state(["disabled"])
        ttk.Label(p, textvariable=self.status, foreground="#25565b", wraplength=1040).grid(
            row=4, column=0, sticky="w"
        )

    def choose_project(self):
        path = filedialog.askdirectory(parent=self.win, title="选择逐帧全场结果文件夹", mustexist=True)
        if path:
            self.open_project(path)

    def choose_file(self):
        path = filedialog.askopenfilename(
            parent=self.win,
            title="选择结果入口或 data/study.js",
            filetypes=[("GUV 项目入口", "index.html study.js"), ("HTML 或 JS", "*.html *.js")],
        )
        if path:
            self.open_project(path)

    def open_project(self, path):
        if self.exporting:
            self.status.set("当前导出完成后即可打开其他母项目。")
            return
        self.load_ticket += 1
        ticket = self.load_ticket
        self.img_ticket += 1
        self.project = self.field = self.selection = None
        self.preview = {"rows": [], "counts": {}}
        self.times = []
        self.view.set_field(None, 976)
        self.cache.clear()
        self.attachments.clear()
        self.field_box.configure(values=())
        self.field_label.set("")
        self.counts.set("")
        self.image_info.set("")
        self.export_button.state(["disabled"])
        self.project_notes.state(["disabled"])
        self.load_rules.state(["disabled"])
        self.project_label.set("正在读取母项目…")
        self.status.set(str(path))

        def load():
            try:
                self.queue.put(("project", ticket, postselection.load_project(path), None))
            except Exception as exc:
                self.queue.put(("project", ticket, None, str(exc)))

        Thread(target=load, daemon=True).start()

    def _loaded(self, project):
        self.project = project
        smart = project.study.get("smartAnalysis")
        self.clear_preference = isinstance(smart, dict) and smart.get("clearOnly") is True
        self.strictness.set((smart or {}).get("clearStrictness", "standard"))
        self.project_label.set(project.root.name)
        self.project_notes.state(["!disabled"])
        self.load_rules.state(["!disabled"])
        self.saved_keys = []
        self.scope_box.configure(values=SCOPES)
        self.scope.set(SCOPES[0])
        self.changing = True
        self.ref.set("")
        self.changing = False
        self.location.set(str(project.root.parent / "GUV后筛结果"))
        values = [f"{f['key']} · {f['label']} · {f.get('source', '')}" for f in project.fields]
        self.field_box.configure(values=values)
        if not values:
            self.status.set("项目中没有可后筛的逐帧全场视野。")
            return
        self.status.set("调整范围后可另存新结果。成像时未保存的帧、候选或测量值无法通过后筛补入。")
        self.field_box.current(0)
        self._set_field()

    def _set_field(self, reset_smart_range=True):
        if not self.project or self.field_box.current() < 0:
            return
        self.field = self.project.fields[self.field_box.current()]
        self.view.set_field(self.field, int(self.project.study.get("preview", 976)))
        self.times = [int(f.get("sourceFrame", i + 1)) for i, f in enumerate(self.field["frames"])]
        if not self.times:
            self.status.set("此视野没有保存任何分析帧。")
            return
        self.selection = None
        self.changing = True
        self.shape_supported = postselection.shape_available(self.field)
        self.clear_box.state(["!disabled"] if self.shape_supported else ["disabled"])
        self.clear_only.set(self.shape_supported and self.clear_preference)
        self.strictness.enable(self.clear_only.get())
        self.show_rejected.set(not self.clear_only.get())
        self.view.show_rejected = self.show_rejected.get()
        if reset_smart_range and self.project.study.get("smartAnalysis") and self.field.get("smartSizeRange"):
            lo, hi = self.field["smartSizeRange"]
            self.low.set(str(lo) if lo else "")
            self.high.set(str(hi) if hi else "")
            self.metric.set(next(label for label, key in METRICS.items() if key == "detected"))
        if self.ref.get() == "":
            self.ref.set(str(self.times[0]))
        self.selected_id.set("")
        ids = self.field.get("cohort") or sorted({o[0] for f in self.field["frames"] for o in f["objects"]})
        self.ids = tuple(ids)
        self.id_box.configure(values=self.ids)
        self.unit.set(self.field.get("spatialUnit", "px"))
        self.timeline.configure(to=max(1, len(self.times) - 1))
        try:
            current = self.times.index(int(self.frame.get()))
        except (ValueError, TypeError):
            current = 0
        self.index = current
        self.frame.set(str(self.times[current]))
        self.timeline.set(current)
        self.changing = False
        self.has_detected = any(
            len(o) > 23 and o[23] is not None for f in self.field["frames"] for o in f["objects"]
        )
        self._request_image()
        self._apply_filters()

    def _goto(self):
        if not self.times:
            return
        try:
            t = int(self.frame.get())
            i = self.times.index(t)
        except ValueError:
            self.status.set("所填原始帧不在这个视野的已保存帧中。")
            return
        self._set_index(i)

    def _step(self, direction):
        if self.times:
            self._set_index(self.index + direction)

    def _slide(self, value):
        if not self.changing and self.times:
            self._set_index(round(float(value)))

    def _set_index(self, i):
        i = max(0, min(len(self.times) - 1, i))
        if self.index == i and self.frame.get() == str(self.times[i]):
            return
        self.index = i
        self.changing = True
        self.frame.set(str(self.times[i]))
        self.timeline.set(i)
        self.changing = False
        self._request_image()
        self._show_selection()

    def _toggle(self):
        self.view.overlay = self.show_outline.get()
        self.view.show_rejected = self.show_rejected.get()
        self.view.draw_rows()

    def _change_quality(self):
        self.clear_preference = self.clear_only.get()
        self.strictness.enable(self.clear_preference)
        self.show_rejected.set(not self.clear_preference)
        self._toggle()

    def _schedule(self, *args):
        if self.changing or self.closed:
            return
        self.selection = None
        self.export_button.state(["disabled"])
        if self.settings_timer:
            self.win.after_cancel(self.settings_timer)
        self.settings_timer = self.win.after(140, self._apply_filters)

    def _spec(self):
        def limit(v):
            text = v.get().strip()
            return None if text == "" else float(text)

        mode = MODES[self.mode.get()]
        ref = int(self.ref.get()) if mode == "reference" else self.times[0]
        return postselection.SelectionSpec(
            mode=mode,
            metric=METRICS[self.metric.get()],
            minimum=limit(self.low),
            maximum=limit(self.high),
            reference_frame=ref,
            include_provisional=not self.exclude.get(),
            clear_only=self.clear_only.get(),
            clear_strictness=self.strictness.get(),
        )

    def _apply_filters(self):
        self.settings_timer = None
        reference = self.mode.get() == "对照帧固定编号"
        for w in (self.ref_entry, self.ref_btn):
            w.state(["!disabled"] if reference else ["disabled"])
        if not self.field or not self.times:
            return
        metric = METRICS[self.metric.get()]
        info = (
            (
                "新版本保存的检测等效直径。"
                if self.has_detected
                else "该旧项目未保存检测等效直径。可选正式实测口径，或清空范围。"
            )
            if metric == "detected"
            else "按正式实测轮廓等效直径筛选。"
        )
        if metric == "measured" and not self.has_detected:
            info += " 旧项目缺少检测直径。"
        if not self.shape_supported:
            info += " 此视野缺少形态证据，重新分析原始图像可启用清晰单球。"
        self.metric_note.set(info + " 虚线表示当前直径缺测。")
        try:
            self.selection = postselection.prepare_field(self.field, self._spec())
        except (ValueError, KeyError, TypeError) as exc:
            self.selection = None
            self.counts.set("")
            self.status.set(str(exc))
            self.view.rows = []
            self.view.draw_rows()
            self.export_button.state(["disabled"])
            return
        if not self.exporting:
            self.export_button.state(["!disabled"])
            self.status.set("各视野按自身的 µm 或 px 筛选。有尺寸范围时，可一起导出相同单位的视野。")
        self._show_selection()

    def _show_selection(self):
        if not self.selection or not self.times:
            return
        try:
            self.preview = self.selection.preview(self.times[self.index])
        except ValueError as exc:
            self.status.set(str(exc))
            return
        rows = self.preview["rows"]
        c = self.preview["counts"]
        self.view.rows = rows
        self.view.highlight = self.selected_id.get()
        self.view.draw_rows()
        lines = [
            f"本帧观测 {c['observed']}　入选有位置 {c['selected_present']}",
            f"范围外 {c['out_of_range']}　缺尺寸排除 {c['unmeasured']}　待定排除 {c['uncertain']}",
            f"非对照成员 {c['not_reference']}　入组缺测 {c['missing']}",
        ]
        if self.clear_only.get():
            lines.append(
                f"大小入围 {c['size_eligible']}　单球形态合格 {c['strict_accepted']}　形态排除 {c['shape_excluded']}"
            )
            if self.selection.spec.mode == "reference":
                lines.append(
                    f"入组当帧形态排除 {c['shape_blocked']}　对照帧形态未入组 {c['reference_shape']}"
                )
            reasons = Counter(
                k
                for row in rows
                if row["status"] in ("shape_blocked", "shape_excluded")
                for k in row["shape_reasons"]
            )
            if reasons:
                lines.append(
                    "、".join(
                        f"{postselection.shape_labels(self.field, [k])[0]} {n}"
                        for k, n in reasons.most_common(3)
                    )
                )
        self.counts.set("\n".join(lines))
        self._describe()

    def _locate_id(self):
        value = self.selected_id.get().strip()
        if not value:
            self._pick("")
            return
        if value not in self.ids:
            matches = [k for k in self.ids if k.split("_")[-1].casefold() == value.casefold()]
            if len(matches) != 1:
                self.detail.set("此视野没有找到这个 GUV 编号。")
                return
            value = matches[0]
        self._pick(value)

    def _pick(self, identifier):
        self.selected_id.set(identifier)
        self.view.highlight = identifier
        self.view.draw_rows()
        self._describe()

    def _describe(self):
        identifier = self.selected_id.get()
        if not identifier:
            self.detail.set("点击轮廓，或输入 GUV 编号并按回车。")
            return
        row = next((r for r in self.preview["rows"] if r["id"] == identifier), None)
        if row is None:
            self.detail.set(f"{identifier} · 本帧没有该编号的定位记录。")
            return

        def fmt(v):
            return "缺测" if v is None else f"{v:.5g} {self.unit.get()}"

        text = f"{identifier} · {STATUS.get(row['status'], row['status'])}\n当前直径 {fmt(row['diameter'])}"
        if MODES[self.mode.get()] == "reference":
            text += f"　对照直径 {fmt(row['reference_diameter'])}"
        if row.get("shape_reasons"):
            text += "\n" + "、".join(postselection.shape_labels(self.field, row["shape_reasons"]))
        if row["provisional"]:
            text += "　身份待定"
        self.detail.set(text)

    def _request_image(self):
        key = (self.field["key"], self.index, self.field["key"] in self.attachments)
        self.img_ticket += 1
        ticket = self.img_ticket
        if key in self.cache:
            self.cache.move_to_end(key)
            self._image_ready(*self.cache[key])
            return
        self.view.image = None
        self.view.message = "正在读取定位通道图像…"
        self.view.draw()
        self.image_info.set(f"原始第 {self.times[self.index]} 帧 · 正在读取")
        if not hasattr(self, "image_jobs"):
            self.image_jobs = Queue()
            Thread(target=self._image_worker, daemon=True).start()
        self.image_jobs.put(
            (ticket, key, self.project, self.field, self.index, self.attachments.get(self.field["key"]))
        )

    def _image_worker(self):
        while True:
            job = self.image_jobs.get()
            if job is None:
                return
            ticket, key, project, field, i, attachment = job
            if ticket != self.img_ticket:
                continue
            try:
                image, label = _frame_image(project, field, i, attachment)
            except Exception as exc:
                image, label = None, str(exc)
            if ticket == self.img_ticket:
                self.queue.put(("image", ticket, key, image, label))

    def _image_ready(self, image, label):
        self.view.image = image
        self.view.message = label
        self.view.draw()
        self.image_info.set(f"原始第 {self.times[self.index]} 帧 · {label}")

    def attach_original(self):
        if not self.project or self.field is None:
            return
        field = self.field
        project = self.project
        ticket = self.load_ticket
        p = project.root / "分析参数.json"
        try:
            inputs = json.loads(p.read_text("utf-8-sig"))["inputs"]
            number = int(field["file"]) - 1
            matches = [s for s in inputs if s.get("path") == field.get("source")]
            cfg = inputs[number] if 0 <= number < len(inputs) and inputs[number] in matches else matches[0]
        except (OSError, IndexError, KeyError, ValueError, TypeError):
            self.status.set("此项目没有可核实的原始输入信息，仍可使用项目内定位通道预览。")
            return
        names = [Path(n).name for n in cfg.get("files") or ()]
        hint = (
            f"选择原图系列中的任一帧（共 {len(names)} 个文件）"
            if names
            else "选择原始文件 " + str(cfg["path"])
        )
        chosen = filedialog.askopenfilename(parent=self.win, title=hint)
        if not chosen:
            return
        path = Path(chosen)
        self.status.set("正在核对原始文件和定位通道…")

        def read():
            try:
                from guvstudio.imaging.media import load_dataset

                if names:
                    if path.name not in names:
                        raise ValueError("所选文件名不属于母项目记录的这组图像。")
                    files = tuple(str(path.parent / n) for n in names)
                    if any(not Path(f).is_file() for f in files):
                        raise ValueError("系列文件不完整，请选择含原始帧的文件夹。")
                    data = load_dataset(str(path.parent), files)
                else:
                    if path.name.casefold() != Path(cfg["path"]).name.casefold():
                        raise ValueError("文件名与母项目记录的原始源不同。")
                    data = load_dataset(str(path))
                attached = {}
                for f in project.fields:
                    if f["file"] != field["file"]:
                        continue
                    which = int(f["key"].split("_")[-1])
                    scene = data.scenes[which]
                    z = int(cfg.get("z", 0))
                    channel = int(f["locator"])
                    first = next((fr for fr in f["frames"] if channel in fr.get("images", [])), None)
                    if first is None:
                        continue
                    plane = data.check_plane((scene, z, int(first["sourceFrame"]) - 1, channel))
                    if (plane.width, plane.height) != (f["width"], f["height"]):
                        raise ValueError("原始图尺寸与项目保存的尺寸不一致。")
                    attached[f["key"]] = (data, scene, z, channel)
                if field["key"] not in attached:
                    raise ValueError("该原始源缺少所选视野的定位通道。")
                self.queue.put(("attached", ticket, attached, None))
            except Exception as exc:
                self.queue.put(("attached", ticket, None, str(exc)))

        Thread(target=read, daemon=True).start()

    def show_notes(self):
        if not self.project:
            return
        from tkinter import messagebox

        text = (
            "本次只使用已保存的候选、帧和视野。\n原图上显示项目保存的轮廓，颜色来自当前选择的筛选口径。\n"
            + (
                "\n".join(self.project.warnings)
                if self.project.warnings
                else "该全量项目支持逐帧或按对照帧固定成员后筛。"
            )
        )
        messagebox.showinfo("母项目范围", text, parent=self.win)

    def choose_settings(self):
        chosen = filedialog.askopenfilename(
            parent=self.win,
            title="选择以前导出的重筛参数.json",
            filetypes=[("筛选参数", "重筛参数.json"), ("JSON 文件", "*.json")],
        )
        if chosen:
            self.load_settings(chosen)

    def load_settings(self, path):
        if self.project is None or self.exporting:
            return
        path = Path(path)
        if path.is_dir():
            path = path / "重筛参数.json"
        try:
            payload = json.loads(path.read_text("utf-8-sig"))
            config = payload["selection"]
            if not isinstance(config, dict) or not {"mode", "metric"} <= config.keys():
                raise ValueError("文件缺少筛选方式或直径口径")
            spec = postselection.SelectionSpec(**config)
            saved = payload.get("fields", [])
            if not isinstance(saved, list) or any(
                not isinstance(f, dict) or not isinstance(f.get("key"), str) for f in saved
            ):
                raise ValueError("文件中的视野清单无效")
        except (ValueError, TypeError, KeyError, OSError) as exc:
            self.status.set(f"无法载入筛选条件。{exc}")
            return
        study = payload.get("sourceStudy")
        same = (
            bool(study and study == self.project.study.get("study"))
            if study
            else payload.get("sourceProject") == self.project.root.name
        )
        by_key = {f["key"]: f for f in self.project.fields}
        same = (
            same
            and bool(saved)
            and all(
                f["key"] in by_key
                and (not f.get("source") or f.get("source") == by_key[f["key"]].get("source"))
                for f in saved
            )
        )
        if self.settings_timer:
            self.win.after_cancel(self.settings_timer)
            self.settings_timer = None
        selected_fields = [by_key[f["key"]] for f in saved] if same else [self.field]
        if spec.clear_only and any(not postselection.shape_available(f) for f in selected_fields):
            self.status.set("无法载入清晰单球条件。所选视野缺少形态证据，请重新分析原始图像。")
            return
        self.changing = True
        try:
            self.clear_preference = spec.clear_only
            self.clear_only.set(spec.clear_only)
            self.strictness.set(spec.clear_strictness)
            self.strictness.enable(spec.clear_only)
            self.show_rejected.set(not spec.clear_only)
            self.view.show_rejected = self.show_rejected.get()
            self.mode.set(next(k for k, v in MODES.items() if v == spec.mode))
            self.metric.set(next(k for k, v in METRICS.items() if v == spec.metric))
            self.low.set("" if spec.minimum is None else str(spec.minimum))
            self.high.set("" if spec.maximum is None else str(spec.maximum))
            self.exclude.set(not spec.include_provisional)
            self.ref.set(str(spec.reference_frame))
            self.saved_keys = [f["key"] for f in saved] if same else []
            self.scope_box.configure(values=SCOPES)
            scope = SCOPES[0]
            if same:
                keys = set(self.saved_keys)
                if self.field["key"] not in keys:
                    self.field_box.current(
                        next(i for i, f in enumerate(self.project.fields) if f["key"] == self.saved_keys[0])
                    )
                    self._set_field(reset_smart_range=False)
                if len(keys) > 1:
                    if keys == set(by_key):
                        scope = SCOPES[2]
                    elif keys == {
                        k for k, f in by_key.items() if f["spatialUnit"] == self.field["spatialUnit"]
                    }:
                        scope = SCOPES[1]
                    else:
                        scope = SAVED_SCOPE
                        self.scope_box.configure(values=(*SCOPES, SAVED_SCOPE))
            self.scope.set(scope)
        finally:
            self.changing = False
        self._apply_filters()
        note = (
            f"已载入筛选条件与 {len(self.saved_keys)} 个适用视野。"
            if same
            else "该条件来自不同母项目或视野清单不同。已应用参数，仅选择当前母项目的当前视野。"
        )
        if not self.selection:
            note += " " + self.status.get()
        self.status.set(note)

    def _export_key(self, event=None):
        if self.settings_timer:
            self.win.after_cancel(self.settings_timer)
            self.settings_timer = None
            self._apply_filters()
        self.export()
        return "break"

    def choose_destination(self):
        dest = filedialog.askdirectory(parent=self.win, title="选择新结果的保存位置", mustexist=True)
        if dest:
            self.location.set(dest)

    def export(self):
        if self.exporting or not self.selection or not self.project:
            return
        try:
            spec = self._spec()
            dest = self.location.get().strip()
            if not dest:
                raise ValueError("请先选择新结果的保存位置。")
            scope = self.scope.get()
            if scope == SCOPES[0]:
                fields = [self.field]
            elif scope == SCOPES[1]:
                fields = [
                    f for f in self.project.fields if f.get("spatialUnit") == self.field.get("spatialUnit")
                ]
            elif scope == SAVED_SCOPE:
                fields = [f for f in self.project.fields if f["key"] in self.saved_keys]
            else:
                fields = self.project.fields
            keys = [f["key"] for f in fields]
            if (spec.minimum or spec.maximum) and len({f.get("spatialUnit") for f in fields}) > 1:
                raise ValueError("这些视野含 µm 和 px 两种单位。有尺寸范围时请选择“同单位视野”，或分别导出。")
        except (ValueError, TypeError) as exc:
            self.status.set(str(exc))
            return
        project = self.project
        self.exporting = True
        self.stop_export.clear()
        self.export_button.state(["disabled"])
        self.cancel_button.state(["!disabled"])
        self.status.set(f"正在将 {len(fields)} 个视野另存到 {dest}…")

        def write():
            def cancel():
                if self.stop_export.is_set():
                    raise RuntimeError("已取消此次后筛导出")

            def report(done, total, message):
                self.queue.put(("progress", f"{done}/{total} · {message}"))

            try:
                folder = postselection.export_selection(
                    project, spec, Path(dest), field_keys=keys, progress=report, cancel=cancel
                )
                self.queue.put(("export", Path(folder), None))
            except Exception as exc:
                self.queue.put(("export", None, str(exc)))

        Thread(target=write, daemon=True).start()

    def open_result(self):
        if self.latest is not None:
            index = self.latest / "index.html"
            _open_local(index if index.is_file() else self.latest)

    def _poll(self):
        while not self.closed:
            try:
                msg = self.queue.get_nowait()
            except Empty:
                break
            kind = msg[0]
            if kind == "project" and msg[1] == self.load_ticket:
                if msg[3]:
                    self.project_label.set("打开失败")
                    self.status.set(msg[3])
                else:
                    self._loaded(msg[2])
            elif kind == "image" and msg[1] == self.img_ticket:
                key, image, label = msg[2:]
                self.cache[key] = image, label
                while len(self.cache) > 4 or (
                    len(self.cache) > 1
                    and sum(im.width * im.height for im, _ in self.cache.values() if im is not None)
                    > 64 * 1024**2
                ):
                    self.cache.popitem(last=False)
                self._image_ready(image, label)
            elif kind == "attached" and msg[1] == self.load_ticket:
                if msg[3]:
                    self.status.set(msg[3])
                else:
                    self.attachments.update(msg[2])
                    self.cache.clear()
                    self.status.set("已关联原始定位通道。")
                    self._request_image()
            elif kind == "progress" and self.exporting:
                self.status.set(msg[1])
            elif kind == "export":
                self.exporting = False
                self.cancel_button.state(["disabled"])
                if self.selection:
                    self.export_button.state(["!disabled"])
                if msg[2]:
                    self.status.set(msg[2])
                else:
                    self.latest = msg[1]
                    self.open_button.state(["!disabled"])
                    self.status.set(f"新结果已保存到 {self.latest}")
                    if self.on_export:
                        self.on_export(self.latest)
        if not self.closed:
            self.timer = self.win.after(60, self._poll)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.load_ticket += 1
        self.img_ticket += 1
        self.stop_export.set()
        if hasattr(self, "image_jobs"):
            self.image_jobs.put(None)
        if self.timer:
            self.win.after_cancel(self.timer)
        if self.settings_timer:
            self.win.after_cancel(self.settings_timer)
        self.view.image = self.view.photo = None
        self.win.destroy()
