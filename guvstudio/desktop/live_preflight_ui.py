"""Interactive three-frame preview on the same measurements as the full analysis."""

import math
import tkinter as tk
from dataclasses import replace
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import ttk

from PIL import Image, ImageTk

from guvstudio.imaging import sources as source_io
from guvstudio.pipeline.live_preflight import PreviewCache
from guvstudio.segmentation.boundary import AREA_BOUNDARIES, STRATEGIES
from guvstudio.segmentation.centers import CENTER_METHODS
from guvstudio.segmentation.segment import CANDIDATE_MODES

MODES = {"forward": "固定对照帧，向后", "reference": "固定对照帧，双向", "all_frames": "每帧独立找球"}
VIEWS = ("当前结果", "与上次叠加", "上次结果", "只看原图")
CYAN, GOLD, PINK = "#44e6ea", "#ffbe5f", "#ff78bc"


def open_dialog(parent, source, options, on_apply, source_number=1):
    return LivePreflightDialog(parent, source, options, on_apply, source_number)


class LivePreflightDialog:
    def __init__(self, parent, source, options, on_apply, source_number):
        self.source, self.options = source, options
        self.source_number, self.on_apply = source_number, on_apply
        self.data = source_io.source_data(source)
        self.current = self.previous = self.working = self.pending = None
        self.revision = 0
        self.results = Queue()
        self.cache = PreviewCache()
        self.timer = self.poll_job = self.paint_job = None
        self.closed = False
        self.widgets, self.vars, self.choices = {}, {}, {}
        self.quant_vars = {}
        self.current_number = self.picked = self.drag = None
        self.zoom, self.focus = 1.0, (0.5, 0.5)
        self.transform = self.photo = None
        self.shown_objects = []
        self.win = tk.Toplevel(parent)
        self.win.title("三帧交互调参 · GUV Studio")
        self.win.transient(parent)
        w = min(1210, max(640, self.win.winfo_screenwidth() - 45))
        h = min(825, max(480, self.win.winfo_screenheight() - 110))
        self.win.geometry(f"{w}x{h}")
        self.win.minsize(min(w, 780), min(h, 535))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.status = tk.StringVar(self.win, "正在准备三帧预览…")
        self.stats = tk.StringVar(self.win)
        self.detail = tk.StringVar(self.win)
        self.unit = tk.StringVar(self.win, source_io.spatial_unit(source))
        self.view = tk.StringVar(self.win, VIEWS[0])
        self.frame_text = tk.StringVar(self.win)
        self.loc = tk.BooleanVar(self.win, True)
        self.area = tk.BooleanVar(self.win, True)
        self.core = tk.BooleanVar(self.win, False)
        self.center = tk.BooleanVar(self.win, False)
        self.labels = tk.BooleanVar(self.win, False)
        self.channel_names = {i: f"{i + 1} · {self.data.channel_names[i]}" for i in self.data.channels}
        self._build()
        for key, layer in (("core", self.core), ("center_method", self.center)):
            self.vars[key].trace_add("write", lambda *_, layer=layer: layer.set(True))
        for var in [*self.vars.values(), *self.quant_vars.values()]:
            var.trace_add("write", self._changed)
        self._sync_controls()
        self.win.grab_set()
        self._changed(immediate=True)
        self.poll_job = self.win.after(85, self._poll)

    def _build(self):
        root = ttk.Frame(self.win, padding=(10, 8))
        root.pack(fill="both", expand=True)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)
        ttk.Label(
            root,
            text=f"{Path(self.source.path).name}  ·  {self.data.scene_name(self.data.scenes[0])}",
            font=("Microsoft YaHei UI", 11, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 7))
        tabs = ttk.Notebook(root)
        tabs.grid(row=1, column=0, sticky="ns", padx=(0, 10))
        detect = self._tab(tabs, "找球与大小")
        track = self._tab(tabs, "追踪与轮廓")
        source = self._tab(tabs, "通道与标定")
        o, s = self.options, self.source
        self._combo(detect, "cohort_mode", "入组方式", MODES, o.cohort_mode)
        self._number(detect, "start_frame", "对照原始帧", o.start_frame)
        self._check(detect, "enroll_all", "固定队列选取最大可能数量", o.enroll_all)
        self._number(detect, "samples", "固定入组数", o.samples)
        self._combo(detect, "candidate_mode", "候选检测", CANDIDATE_MODES, o.candidate_mode)
        self._number(detect, "sensitivity", "检测灵敏度", o.sensitivity, (0.65, 1.5, 2))
        self._number(detect, "diameter", "默认检测最小直径", o.diameter, (0.1, max(40, o.diameter), 1))
        self._check(detect, "size_filter", "启用检测直径范围", o.size_filter)
        for k, title in (("diameter_min", "最小直径"), ("diameter_max", "最大直径（0 不限）")):
            value = getattr(o, k)
            self._number(detect, k, title, value, (0, max(100, value), 1))
        self._number(detect, "sample_seed", "抽样随机种子", o.sample_seed)
        ttk.Label(detect, textvariable=self.unit).pack(anchor="w", pady=(4, 0))

        self._combo(track, "segmentation_strategy", "定位轮廓策略", STRATEGIES, o.segmentation_strategy)
        self._combo(track, "area_boundary", "面积测量边界", AREA_BOUNDARIES, o.area_boundary)
        self._combo(track, "center_method", "测量圆心", CENTER_METHODS, o.center_method)
        self._number(track, "core", "定量核心半径比例", o.core, (0.15, 0.80, 2))
        for k, label in (
            ("fit_membrane", "用当帧图像找回漏检"),
            ("sequence_tracking", "整段原图连续追踪"),
            ("scale_tracking", "适应大小变化"),
            ("local_tracking", "原位邻域寻回"),
            ("verified_tracking", "纳入双向外观寻回结果"),
            ("auto_review", "自动图像复核"),
        ):
            self._check(track, k, label, getattr(o, k))
        self._number(track, "review_change_pct", "直径变化复核阈值（%）", o.review_change_pct, (1, 200, 1))
        ttk.Label(track, text="整段追踪会利用预览三帧以外的观测。", wraplength=270).pack(anchor="w", pady=6)

        self._combo(source, "egfp", "主定量通道", self.channel_names, s.egfp)
        self._combo(
            source, "membrane", "定位膜通道", {None: "无（使用主通道）", **self.channel_names}, s.membrane
        )
        self._combo(source, "z", "Z 层", {z: str(z) for z in self.data.z}, s.z)
        self._number(source, "pixel_um", "像素大小（µm / px）", s.pixel_um or "")
        ttk.Label(source, text="未标定时可留空，直径按原图像素计算。", wraplength=265).pack(anchor="w")
        ttk.Label(source, text="参与定量的通道").pack(anchor="w", pady=(12, 2))
        included = source_io.quant_channels(self.data, s)
        for c, label in self.channel_names.items():
            var = tk.BooleanVar(self.win, c in included)
            self.quant_vars[c] = var
            cb = ttk.Checkbutton(source, text=label, variable=var)
            cb.pack(anchor="w")
            self.widgets["channel_" + str(c)] = [cb]
        ttk.Label(source, text="主定量通道总会纳入。此处显示定位图及主通道读数。", wraplength=265).pack(
            anchor="w", pady=6
        )
        for key in self.widgets:
            for widget in self.widgets[key]:
                container = widget.master
                while container is not None and not isinstance(container, tk.Canvas):
                    container = container.master
                if container is not None and not isinstance(widget, ttk.Combobox):
                    widget.bind(
                        "<MouseWheel>",
                        lambda e, c=container: c.yview_scroll(-1 if e.delta > 0 else 1, "units"),
                    )
        self._build_image(root)
        footer = ttk.Frame(root)
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Label(
            footer,
            text="“开始分析”沿用本窗口的选球范围。“一次全量分析”使用全部帧和全部候选，沿用检测策略、灵敏度与面积边界。",
            wraplength=980,
            justify="left",
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 5))
        self.status_label = ttk.Label(footer, textvariable=self.status, wraplength=650, justify="left")
        self.status_label.grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Button(footer, text="重新计算", command=lambda: self._changed(immediate=True, force=True)).grid(
            row=1, column=1, padx=3
        )
        ttk.Button(footer, text="取消", command=self.close).grid(row=1, column=2, padx=4)
        self.apply_btn = ttk.Button(footer, text="应用到主界面", command=self._apply, state="disabled")
        self.apply_btn.grid(row=1, column=3)

    def _tab(self, book, name):
        container = ttk.Frame(book)
        book.add(container, text=name)
        surface = tk.Canvas(
            container,
            width=305,
            highlightthickness=0,
            background=ttk.Style(self.win).lookup("TFrame", "background") or "#f0f0f0",
        )
        bar = ttk.Scrollbar(container, orient="vertical", command=surface.yview)
        surface.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        surface.pack(side="left", fill="both", expand=True)
        box = ttk.Frame(surface, padding=(7, 5))
        item = surface.create_window((0, 0), window=box, anchor="nw")
        box.bind("<Configure>", lambda _: surface.configure(scrollregion=surface.bbox("all")))
        surface.bind("<Configure>", lambda e: surface.itemconfigure(item, width=e.width))
        return box

    def _combo(self, parent, key, label, choices, value):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label).pack(anchor="w")
        v = tk.StringVar(self.win, choices[value])
        w = ttk.Combobox(row, values=tuple(choices.values()), textvariable=v, state="readonly", width=22)
        w.pack(fill="x")
        self.vars[key] = v
        self.widgets[key] = [w]
        self.choices[key] = choices

    def _number(self, parent, key, label, value, slider=None):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label).pack(side="left")
        v = tk.StringVar(self.win, str(value))
        w = ttk.Entry(row, width=9, textvariable=v)
        w.pack(side="right")
        self.vars[key] = v
        self.widgets[key] = [w]
        if slider:
            low, high, places = slider
            ctl = ttk.Scale(
                parent,
                from_=low,
                to=high,
                orient="horizontal",
                command=lambda val: v.set(str(round(float(val), places))),
            )
            ctl.pack(fill="x")

            def synchronize(*_):
                try:
                    val = float(v.get())
                except ValueError:
                    return
                if math.isfinite(val):
                    # Write the linked Tcl scale variable to avoid invoking its command.
                    knob.set(min(high, max(low, val)))

            knob = tk.DoubleVar(self.win, value=float(value))
            ctl.configure(variable=knob)
            ctl._knob = knob
            v.trace_add("write", synchronize)
            self.widgets[key].append(ctl)

    def _check(self, parent, key, label, value):
        var = tk.BooleanVar(self.win, value)
        box = ttk.Checkbutton(parent, text=label, variable=var)
        box.pack(anchor="w", pady=2)
        self.vars[key] = var
        self.widgets[key] = [box]

    def _build_image(self, root):
        pane = ttk.Frame(root)
        pane.grid(row=1, column=1, sticky="nsew")
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(4, weight=1)
        nav = ttk.Frame(pane)
        nav.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(nav, text="原始帧").pack(side="left")
        self.frame_box = ttk.Combobox(nav, state="readonly", width=8, textvariable=self.frame_text)
        self.frame_box.pack(side="left", padx=(4, 6))
        self.frame_box.bind("<<ComboboxSelected>>", self._choose_frame)
        for delta, glyph in [(-1, "‹"), (1, "›")]:
            ttk.Button(nav, text=glyph, width=3, command=partial(self._step, delta)).pack(
                side="left", padx=(0, 2)
            )
        self.view_box = ttk.Combobox(nav, state="readonly", values=VIEWS, width=12, textvariable=self.view)
        self.view_box.pack(side="right")
        self.view_box.bind("<<ComboboxSelected>>", lambda _: self._redraw())
        tools = ttk.Frame(pane)
        tools.grid(row=1, column=0, sticky="ew")
        for label, var in [
            ("定位", self.loc),
            ("面积", self.area),
            ("核心区", self.core),
            ("圆心", self.center),
            ("编号", self.labels),
        ]:
            ttk.Checkbutton(tools, text=label, variable=var, command=self._redraw).pack(side="left")
        for label, callback in [
            ("适合", self._fit),
            ("＋", lambda: self._zoom(1.4)),
            ("－", lambda: self._zoom(1 / 1.4)),
        ]:
            ttk.Button(tools, text=label, width=4, command=callback).pack(side="right", padx=1)
        self.legend = ttk.Label(pane, text="青色 定位轮廓　金色 面积边界　粉色 上次轮廓")
        self.legend.grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.stats_label = ttk.Label(pane, textvariable=self.stats, wraplength=685, justify="left")
        self.stats_label.grid(row=3, column=0, sticky="w", pady=(4, 5))
        self.canvas = tk.Canvas(pane, background="#14242b", highlightthickness=0, cursor="crosshair")
        self.canvas.grid(row=4, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _: self._redraw())
        self.canvas.bind("<MouseWheel>", lambda e: self._zoom(1.28 if e.delta > 0 else 1 / 1.28, e.x, e.y))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._pan)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        ttk.Label(pane, textvariable=self.detail, wraplength=675, justify="left").grid(
            row=5, column=0, sticky="w", pady=(4, 0)
        )
        self.detail.set("滚轮缩放，拖动平移，点击球查看面积、直径和主通道固定核心平均荧光（原始）。")

    def _choice(self, key):
        value = self.vars[key].get()
        return next(k for k, label in self.choices[key].items() if label == value)

    def _enable(self, key, enabled):
        for w in self.widgets[key]:
            state = "readonly" if isinstance(w, ttk.Combobox) else "normal"
            w.configure(state=state if enabled else "disabled")

    def _sync_controls(self):
        fixed = self._choice("cohort_mode") != "all_frames"
        ranged = self.vars["size_filter"].get()
        for key in (
            "start_frame",
            "enroll_all",
            "fit_membrane",
            "sequence_tracking",
            "scale_tracking",
            "verified_tracking",
            "local_tracking",
        ):
            self._enable(key, fixed)
        some = fixed and not self.vars["enroll_all"].get()
        self._enable("samples", some)
        self._enable("sample_seed", some)
        self._enable("diameter", not ranged)
        self._enable("diameter_min", ranged)
        self._enable("diameter_max", ranged)
        self._enable("review_change_pct", self.vars["auto_review"].get())
        self.unit.set("直径单位  " + ("µm" if self.vars["pixel_um"].get().strip() else "px"))
        g = self._choice("egfp")
        for c, v in self.quant_vars.items():
            if c == g and not v.get():
                v.set(True)
            self._enable("channel_" + str(c), c != g)

    def _read(self):
        def number(key, convert=float):
            try:
                val = convert(self.vars[key].get())
            except (ValueError, OverflowError):
                raise ValueError("数值格式无效，请检查标出的参数输入。") from None
            if not math.isfinite(val):
                raise ValueError("请输入有限数值。")
            return val

        raw = self.vars["pixel_um"].get().strip()
        pixel_um = number("pixel_um") if raw else None
        if pixel_um is not None and pixel_um <= 0:
            raise ValueError("像素大小须大于 0，或留空使用像素。")
        g = self._choice("egfp")
        channels = tuple(c for c, var in self.quant_vars.items() if var.get() or c == g)
        old_channels = self.source.channels
        if set(channels) == set(self.data.channels if old_channels is None else old_channels):
            channels = old_channels
        source = replace(
            self.source,
            egfp=g,
            membrane=self._choice("membrane"),
            z=self._choice("z"),
            pixel_um=pixel_um,
            channels=channels,
        )
        updates = {
            k: self._choice(k)
            for k in (
                "cohort_mode",
                "candidate_mode",
                "segmentation_strategy",
                "area_boundary",
                "center_method",
            )
        }
        for k in (
            "size_filter",
            "enroll_all",
            "fit_membrane",
            "sequence_tracking",
            "scale_tracking",
            "local_tracking",
            "verified_tracking",
            "auto_review",
        ):
            updates[k] = self.vars[k].get()
        inactive_limits = {
            "review_change_pct": (1, 200),
            "diameter": (0.1, 8192),
            "diameter_min": (0, math.inf),
            "diameter_max": (0, math.inf),
            "start_frame": (1, 10**7),
            "samples": (1, 500),
            "sample_seed": (0, 2**32 - 1),
        }
        for k in (
            "core",
            "sensitivity",
            "review_change_pct",
            "diameter",
            "diameter_min",
            "diameter_max",
            "start_frame",
            "samples",
            "sample_seed",
        ):
            convert = int if k in {"start_frame", "samples", "sample_seed"} else float
            if str(self.widgets[k][0].cget("state")) != "disabled":
                updates[k] = number(k, convert)
                continue
            try:
                val = number(k, convert)
                lower, upper = inactive_limits[k]
                updates[k] = val if lower <= val <= upper else getattr(self.options, k)
            except ValueError:
                updates[k] = getattr(self.options, k)
        if updates["cohort_mode"] == "all_frames":
            updates["start_frame"] = 1
            updates["enroll_all"] = True
        opt = replace(self.options, **updates)
        opt.validate()
        return source, opt

    def _changed(self, *_, immediate=False, force=False):
        if self.closed:
            return
        self._sync_controls()
        self.revision += 1
        self.pending = None
        if self.timer:
            self.win.after_cancel(self.timer)
            self.timer = None
        if self.working:
            self.working[1].set()
        self.apply_btn.configure(state="disabled")
        try:
            src, opt = self._read()
        except ValueError as exc:
            self.status.set(str(exc) + "　图中保留上次完成结果。")
            return
        if not force and self.current and (src, opt) == self.current[:2]:
            self.status.set("当前参数已完成计算。")
            self.apply_btn.configure(state="normal")
            return
        self.pending = (self.revision, src, opt)
        self.status.set(
            "参数已改动，正在等待重算。图中保留上次完成结果。" if self.current else "正在准备按当前参数计算…"
        )
        self.timer = self.win.after(1 if immediate else 420, self._start)

    def _start(self):
        self.timer = None
        if self.closed or self.working or self.pending is None:
            return
        rev, src, opt = self.pending
        self.pending = None
        stop = Event()
        self.working = (rev, stop)
        self.status.set("正在按当前参数计算三帧…")
        results, source_number, cache = self.results, self.source_number, self.cache

        def worker():
            try:
                from guvstudio.pipeline.live_preflight import compute

                value = compute(
                    src,
                    opt,
                    source_number=source_number,
                    progress=lambda n, total, msg: results.put(("progress", rev, str(msg))),
                    stopped=stop.is_set,
                    cache=cache,
                )
                results.put(("done", rev, (src, opt, value)))
            except Exception as exc:
                results.put(("error", rev, str(exc) or type(exc).__name__))

        Thread(target=worker, name="GUV live preflight", daemon=True).start()

    def _poll(self):
        if self.closed:
            return
        while True:
            try:
                kind, rev, payload = self.results.get_nowait()
            except Empty:
                break
            if kind == "progress":
                if rev == self.revision:
                    self.status.set("正在计算 · " + payload)
                continue
            self.working = None
            if rev == self.revision:
                if kind == "error":
                    self.status.set("计算未完成 · " + payload + "　可调整参数后重试。")
                else:
                    try:
                        self._accept(payload)
                    except (ValueError, KeyError, TypeError, IndexError) as exc:
                        self.status.set("预览数据无法显示 · " + str(exc))
            if self.pending is not None and self.timer is None:
                self._start()
        self.poll_job = self.win.after(85, self._poll)

    @staticmethod
    def _frame(result, number):
        if result is None:
            return None
        return next((f for f in result[2]["frames"] if f["number"] == number), None)

    def _accept(self, result):
        src, opt, data = result
        if not data["frames"]:
            raise ValueError("所选数据没有可预览的帧。")
        old = self.current
        self.previous = old
        self.current = result
        numbers = [f["number"] for f in data["frames"]]
        preferred = self.current_number if self.current_number is not None else data.get("seed")
        self.current_number = (
            min(numbers, key=lambda n: abs(n - preferred)) if preferred is not None else numbers[0]
        )
        if old:
            self.picked = None
        self.frame_box.configure(values=[str(v) for v in numbers])
        self.frame_text.set(str(self.current_number))
        self.view_box.configure(values=VIEWS if old else (VIEWS[0], VIEWS[-1]))
        self.status.set("当前参数已完成计算。可以继续调参或应用到主界面。")
        self.apply_btn.configure(state="normal")
        self._redraw()

    def _choose_frame(self, _event=None):
        if self.frame_text.get():
            self.current_number = int(self.frame_text.get())
            self._redraw()

    def _step(self, step):
        if not self.current:
            return
        vals = [f["number"] for f in self.current[2]["frames"]]
        i = max(0, min(len(vals) - 1, vals.index(self.current_number) + step))
        self.frame_text.set(str(vals[i]))
        self._choose_frame()

    def _fit(self):
        self.zoom = 1.0
        self.focus = (0.5, 0.5)
        self._redraw()

    def _zoom(self, factor, x=None, y=None):
        if not self.transform:
            return
        scale, ox, oy, w, h = self.transform
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if x is None:
            x = cw / 2
            y = ch / 2
        ix, iy = (x - ox) / scale, (y - oy) / scale
        updated = max(1.0, min(24.0, self.zoom * factor))
        new_scale = scale * updated / self.zoom
        self.zoom = updated
        self.focus = ((ix + (cw / 2 - x) / new_scale) / w, (iy + (ch / 2 - y) / new_scale) / h)
        self._redraw()

    def _press(self, e):
        self.drag = (e.x, e.y, self.focus)

    def _pan(self, e):
        if not self.transform or self.drag is None:
            return
        sx, sy, (fx, fy) = self.drag
        scale, _, _, w, h = self.transform
        self.focus = (fx - (e.x - sx) / (scale * w), fy - (e.y - sy) / (scale * h))
        self._redraw()

    def _release(self, e):
        if not self.drag or not self.transform:
            return
        sx, sy, _ = self.drag
        self.drag = None
        if math.hypot(sx - e.x, sy - e.y) > 4:
            return
        scale, ox, oy, _, _ = self.transform
        x, y = (e.x - ox) / scale, (e.y - oy) / scale
        hits = []
        for o in self.shown_objects:
            xy = o.get("outline") or o.get("area_outline") or []
            r = max(4 / scale, (max(xy[::2]) - min(xy[::2])) / 2 if len(xy) >= 6 else 0)
            distance = math.hypot(x - o["x"], y - o["y"])
            if distance <= r + 3 / scale:
                hits.append((distance, o["id"]))
        self.picked = min(hits)[1] if hits else None
        self._redraw()

    def _redraw(self):
        if not self.closed and self.paint_job is None:
            self.paint_job = self.win.after_idle(self._paint)

    def _comparable(self):
        if not self.previous:
            return False
        a, _, ra = self.current
        b, _, rb = self.previous
        return (a.path, a.files, a.z, source_io.tracking_channel(a), ra["width"], ra["height"]) == (
            b.path,
            b.files,
            b.z,
            source_io.tracking_channel(b),
            rb["width"],
            rb["height"],
        )

    @staticmethod
    def _counts(label, frame):
        text = f"{label}  候选 {frame['candidates']}  ·  定位 {frame['located']}  ·  面积可测 {frame['measurable']}"
        if frame.get("provisional") is not None:
            text += f"  ·  身份待定 {frame['provisional']}"
        if frame.get("duplicates"):
            text += f"  ·  末步重圈合并 {frame['duplicates']}"
        return text

    def _paint(self):
        self.paint_job = None
        if self.closed:
            return
        cv = self.canvas
        cv.delete("all")
        self.shown_objects = []
        self.transform = None
        self.photo = None
        if not self.current:
            return
        mode = self.view.get()
        prior = self._frame(self.previous, self.current_number)
        current = self._frame(self.current, self.current_number)
        record = self.previous if mode == VIEWS[2] else self.current
        frame = prior if mode == VIEWS[2] else current
        cw, ch = max(1, cv.winfo_width()), max(1, cv.winfo_height())
        if frame is None:
            self.stats.set("上次计算未包含这一原始帧，无法对照。")
            cv.create_text(cw / 2, ch / 2, text=self.stats.get(), fill="white")
            self.detail.set("")
            return
        src, _, result = record
        text = self._counts("上次" if mode == VIEWS[2] else "当前", frame)
        if result["mode"] != "all_frames":
            text += f"  ·  固定队列 {result['cohort']}"
        overlay = mode == VIEWS[1] and prior is not None and self._comparable()
        if mode == VIEWS[1]:
            if overlay:
                text += "\n" + self._counts("上次", prior) + "　·　按位置对照轮廓"
            elif prior is None:
                text += "\n上次计算未包含这一原始帧，无法叠加。"
            else:
                text += "\n定位通道、Z 层或图像坐标不同，无法叠加。"
        self.stats.set(text)
        image = frame.get("image")
        if image is None:
            cv.create_text(cw / 2, ch / 2, text="此原始帧缺少定位图像。", fill="white")
            self.detail.set(f"原始第 {self.current_number} 帧　·　定位通道 {result['channel']}")
            return
        w, h = result["width"], result["height"]
        scale = min(cw / w, ch / h) * self.zoom

        def origin(view, pixels, relative):
            if pixels * scale <= view:
                return (view - pixels * scale) / 2
            return min(0, max(view - pixels * scale, view / 2 - relative * pixels * scale))

        ox, oy = origin(cw, w, self.focus[0]), origin(ch, h, self.focus[1])
        self.focus = ((cw / 2 - ox) / (scale * w), (ch / 2 - oy) / (scale * h))
        self.transform = (scale, ox, oy, w, h)
        left, top = max(0, math.floor(-ox / scale)), max(0, math.floor(-oy / scale))
        right, bottom = min(w, math.ceil((cw - ox) / scale)), min(h, math.ceil((ch - oy) / scale))
        if right <= left or bottom <= top:
            return
        tile = image.crop((left, top, right, bottom))
        tile = tile.resize(
            (max(1, round((right - left) * scale)), max(1, round((bottom - top) * scale))),
            Image.Resampling.BILINEAR,
        )
        self.photo = ImageTk.PhotoImage(tile, master=cv)
        cv.create_image(ox + left * scale, oy + top * scale, image=self.photo, anchor="nw")
        self.shown_objects = frame["objects"]
        if mode != VIEWS[-1]:
            self._marks(frame, scale, ox, oy, cw, ch, False)
            if overlay:
                self._marks(prior, scale, ox, oy, cw, ch, True)
        label = result.get("primary", self.data.channel_names[src.egfp])
        obj = next((o for o in frame["objects"] if o["id"] == self.picked), None)
        if obj:

            def fmt(key):
                return "缺测" if obj.get(key) is None else f"{obj[key]:.3f}".rstrip("0").rstrip(".")

            unit = result["unit"]
            self.detail.set(
                f"{obj['id']}　面积 {fmt('area')} {unit}²　直径 {fmt('diameter')} {unit}　{label} 固定核心平均荧光（原始） {fmt('intensity')} {result['signal_unit']}"
            )
        elif self.picked:
            self.detail.set(f"{self.picked} 在原始第 {self.current_number} 帧未定位。")
        else:
            self.detail.set(
                f"定位通道 {result['channel']}　·　Z {src.z}　·　{self.zoom:.1f}×　·　点击球查看单球数值，滚轮缩放，拖动平移。"
            )

    def _marks(self, frame, scale, ox, oy, cw, ch, old):
        cv = self.canvas
        for o in frame["objects"]:
            x, y = ox + o["x"] * scale, oy + o["y"] * scale
            # A visible edge can lie inside the viewport with its centre just outside it.
            poly = o.get("outline") or o.get("area_outline") or []
            if len(poly) >= 6:
                xs, ys = poly[::2], poly[1::2]
                if (
                    ox + max(xs) * scale < 0
                    or ox + min(xs) * scale > cw
                    or oy + max(ys) * scale < 0
                    or oy + min(ys) * scale > ch
                ):
                    continue
            elif not (-12 <= x <= cw + 12 and -12 <= y <= ch + 12):
                continue
            picked = not old and o["id"] == self.picked
            for key, on, color in (
                ("outline", self.loc.get(), CYAN),
                ("area_outline", self.area.get(), GOLD),
            ):
                points = o.get(key)
                if not on or points is None or len(points) < 6:
                    continue
                pts = [(ox if i % 2 == 0 else oy) + p * scale for i, p in enumerate(points)]
                dash = (4, 6) if old else ((4, 3) if key == "outline" and self.area.get() else ())
                cv.create_line(
                    *pts,
                    *pts[:2],
                    fill=PINK if old else color,
                    width=2 if picked or self.zoom >= 2 else 1,
                    dash=dash,
                )
            r = o.get("core_radius")
            if self.core.get() and r is not None and r > 0:
                r *= scale
                cv.create_oval(
                    x - r, y - r, x + r, y + r, outline=PINK if old else "#9bf798", dash=(3, 3) if old else ()
                )
            center = o.get("center")
            if self.center.get() and center is not None and len(center) == 2:
                cx, cy = ox + center[0] * scale, oy + center[1] * scale
                cv.create_line(cx - 3, cy, cx + 3, cy, fill=PINK if old else "#ffeb98")
                cv.create_line(cx, cy - 3, cx, cy + 3, fill=PINK if old else "#ffeb98")
            if not old and (self.labels.get() or picked):
                cv.create_text(x + 1, y + 1, text=o["id"].split("_")[-1], fill="#172027", anchor="s")
                cv.create_text(x, y, text=o["id"].split("_")[-1], fill="white", anchor="s")
            if picked and not old:
                cv.create_oval(x - 3, y - 3, x + 3, y + 3, outline="white", width=2)

    def _apply(self):
        if not self.current or self.closed:
            return
        try:
            request = self._read()
            if self.current[:2] != request:
                self.status.set("请等待当前参数计算完成，再应用。")
                return
            self.on_apply(*request)
        except Exception as exc:
            self.status.set("无法应用 · " + str(exc))
            return
        self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.pending = None
        if self.working:
            self.working[1].set()
        for job in (self.timer, self.poll_job, self.paint_job):
            if job:
                self.win.after_cancel(job)
        if self.win.grab_current() == self.win:
            self.win.grab_release()
        self.win.destroy()
