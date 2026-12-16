"""Tk viewer for adjusting the inclusion diameters on the selected locator channel."""

import tkinter as tk
from bisect import bisect_left
from collections import Counter, OrderedDict
from dataclasses import replace
from functools import partial
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import ttk

import numpy as np
from PIL import Image, ImageTk

from guvstudio.core import geometry, models
from guvstudio.imaging import display
from guvstudio.imaging import sources as source_io
from guvstudio.segmentation import detection
from guvstudio.selection.diameter_preview import classify_diameter, validate_range

COLORS = {"keep": "#43e6a3", "small": "#ffbc57", "large": "#fc78bb"}
NAMES = {"keep": "保留", "small": "太小", "large": "太大"}


class DiameterDialog:
    def __init__(self, parent, source, options, on_apply):
        self.source = source
        self.options = replace(options, size_filter=True)
        self.on_apply = on_apply
        self.data = source_io.source_data(source)
        self.locator = source_io.tracking_channel(source)
        self.scenes = self.data.scenes
        if not self.scenes:
            raise ValueError("当前源没有可预览的视野")
        self.win = tk.Toplevel(parent)
        self.win.title("GUV 直径范围 · 原图预览")
        self.win.transient(parent)
        w = min(1130, self.win.winfo_screenwidth() - 60)
        h = min(850, self.win.winfo_screenheight() - 95)
        self.win.geometry(f"{w}x{h}")
        self.win.minsize(min(740, w), min(520, h))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _: self.close())

        self.tasks, self.results = Queue(), Queue()
        self.cache = OrderedDict()
        self.active = None
        self.pending = None
        self.timer = self.redraw_job = None
        self.closed = False
        self.control_update = False
        self.raw_image = self.photo = None
        self.objects = []
        self.polys = []
        self.selected = None
        self.transform = None
        self.drag = None
        self.unit = "µm" if source.pixel_um else "px"
        self.unit_choice = tk.StringVar(self.win, self.unit)
        self.mode_note = (
            "逐帧找球时，每帧独立应用范围。"
            if options.cohort_mode == "all_frames"
            else f"固定队列只在第 {options.start_frame} 帧筛选。其它帧供对照，球大小改变后仍追踪。"
        )
        self.scene_label = tk.StringVar(self.win)
        self.frame_text = tk.StringVar(self.win)
        self.limits = [tk.StringVar(self.win, str(v)) for v in (options.diameter_min, options.diameter_max)]
        self.original_limits = [
            (self.unit, var.get(), value)
            for var, value in zip(self.limits, (options.diameter_min, options.diameter_max))
        ]
        self.scales = []
        self.scale_values = []
        self.overlay = tk.BooleanVar(self.win, True)
        self.zoom = 1.0
        self.center = (0.0, 0.0)
        self.note = tk.StringVar(self.win)
        self.picked = tk.StringVar(self.win)
        self.count_text = {k: tk.StringVar(self.win, name + " —") for k, name in NAMES.items()}
        self._build()
        for value in self.limits:
            value.trace_add("write", self._limits_changed)
        Thread(target=self._worker, daemon=True).start()
        self.timer = self.win.after(60, self._poll)
        self.scene_box.current(0)
        self._change_scene()
        self.win.grab_set()

    def _build(self):
        page = ttk.Frame(self.win, padding=10)
        page.pack(fill="both", expand=True)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)
        top = ttk.Frame(page)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(top, text="视野").pack(side="left")
        self.scene_box = ttk.Combobox(
            top,
            textvariable=self.scene_label,
            state="readonly",
            width=19,
            values=[f"{i + 1} · {self.data.scene_name(s)}" for i, s in enumerate(self.scenes)],
        )
        self.scene_box.pack(side="left", padx=(4, 11))
        self.scene_box.bind("<<ComboboxSelected>>", lambda _: self._change_scene())
        ttk.Label(top, text="原始帧").pack(side="left")
        ttk.Button(top, text="‹", width=3, command=partial(self._step, -1)).pack(side="left", padx=(4, 0))
        entry = ttk.Entry(top, textvariable=self.frame_text, width=6, justify="center")
        entry.pack(side="left")
        entry.bind("<Return>", lambda _: self._load())
        ttk.Button(top, text="›", width=3, command=partial(self._step, 1)).pack(side="left")
        ttk.Button(top, text="转到", command=self._load).pack(side="left", padx=(4, 8))
        self.channel = ttk.Label(top, text=f"定位通道  {self.data.channel_names[self.locator]}")
        self.channel.pack(side="left")
        tools = ttk.Frame(page)
        tools.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Checkbutton(tools, text="显示候选轮廓", variable=self.overlay, command=self._draw_overlay).pack(
            side="left"
        )
        for category in NAMES:
            chip = tk.Label(
                tools,
                textvariable=self.count_text[category],
                background="#18323a",
                foreground=COLORS[category],
                padx=6,
                pady=2,
            )
            chip.pack(side="left", padx=3)
        ttk.Button(tools, text="适合窗口", command=self._fit).pack(side="right")
        ttk.Button(tools, text="＋", width=3, command=partial(self._zoom_at, 1.35)).pack(side="right")
        ttk.Button(tools, text="－", width=3, command=partial(self._zoom_at, 1 / 1.35)).pack(side="right")

        self.canvas = tk.Canvas(page, background="#152227", highlightthickness=0, cursor="crosshair")
        self.canvas.grid(row=2, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _: self._schedule_view())
        self.canvas.bind("<MouseWheel>", lambda e: self._zoom_at(1.28 if e.delta > 0 else 1 / 1.28, e.x, e.y))
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        ttk.Label(page, textvariable=self.picked).grid(row=3, column=0, sticky="w", pady=(3, 0))

        controls = ttk.Frame(page)
        controls.grid(row=4, column=0, sticky="ew", pady=(3, 2))
        controls.columnconfigure(2, weight=1)
        for row, label in enumerate(("最小直径", "最大直径（0 为不限）")):
            ttk.Label(controls, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6))
            ttk.Entry(controls, width=11, textvariable=self.limits[row]).grid(row=row, column=1, sticky="w")
            sv = tk.DoubleVar(self.win, 0.0)
            scale = ttk.Scale(controls, variable=sv, from_=0, to=100, command=partial(self._slide, row))
            scale.grid(row=row, column=2, sticky="ew", padx=8)
            self.scales.append(scale)
            self.scale_values.append(sv)
        self.unit_box = ttk.Combobox(
            controls,
            width=5,
            textvariable=self.unit_choice,
            state="readonly",
            values=("µm", "px") if self.source.pixel_um else ("px",),
        )
        self.unit_box.grid(row=0, column=3, sticky="ew")
        self.unit_box.bind("<<ComboboxSelected>>", lambda _: self._change_unit())
        ttk.Button(controls, text="不限", command=lambda: self.limits[1].set("0")).grid(
            row=1, column=3, sticky="ew"
        )
        footer = ttk.Frame(page)
        footer.grid(row=5, column=0, sticky="ew")
        ttk.Label(footer, textvariable=self.note, wraplength=620).pack(side="left", fill="x", expand=True)
        self.apply_button = ttk.Button(footer, text="应用到分析", command=self._apply)
        self.apply_button.pack(side="right", padx=(6, 0))
        ttk.Button(footer, text="取消", command=self.close).pack(side="right")
        self.picked.set("滚轮放大，拖动平移，点击候选可查看直径。")

    def _factor(self, unit):
        return self.source.pixel_um if unit == "px" and self.source.pixel_um else 1.0

    def _read_limits(self):
        values = []
        for var, (unit, text, original) in zip(self.limits, self.original_limits):
            current = var.get()
            values.append(
                original
                if unit == self.unit and current == text
                else float(current) * self._factor(self.unit)
            )
        return validate_range(*values)

    def _change_unit(self):
        requested = self.unit_choice.get()
        try:
            lo, hi = self._read_limits()
        except ValueError:
            self.unit_choice.set(self.unit)
            self.note.set("请先输入有效的直径范围再切换单位。")
            return
        self.unit = requested
        self.control_update = True
        try:
            for i, (var, value) in enumerate(zip(self.limits, (lo, hi))):
                shown = str(value / self._factor(requested))
                self.original_limits[i] = requested, shown, value
                var.set(shown)
        finally:
            self.control_update = False
        self._reset_scales()
        self._limits_changed()

    def _change_scene(self):
        index = self.scene_box.current()
        if index < 0:
            return
        self.scene = self.scenes[index]
        self.times = self.data.times(self.scene, self.source.z, self.locator)
        if not self.times:
            self._clear_active()
            self.note.set("此视野在所选 Z 层没有定位通道帧。")
            return
        start = self.options.start_frame - 1 if self.options.cohort_mode != "all_frames" else self.times[0]
        self.frame_text.set(str((start if start in self.times else self.times[0]) + 1))
        self._load()

    def _step(self, direction):
        if not self.times:
            return
        try:
            current = int(self.frame_text.get()) - 1
        except ValueError:
            current = self.times[0]
        i = bisect_left(self.times, current)
        if direction < 0:
            i -= 1
        elif i < len(self.times) and self.times[i] == current:
            i += 1
        self.frame_text.set(str(self.times[max(0, min(len(self.times) - 1, i))] + 1))
        self._load()

    def _clear_active(self):
        if self.pending:
            self.pending.set()
        self.pending = None
        self.active = self.raw_image = self.transform = None
        self.selected = None
        self.objects, self.polys = [], []
        self.canvas.delete("all")
        self.photo = None
        self.apply_button.state(["disabled"])
        for tag in NAMES:
            self.count_text[tag].set(NAMES[tag] + " —")

    def _load(self):
        try:
            frame = int(self.frame_text.get()) - 1
            if frame not in self.times:
                raise ValueError
        except ValueError:
            self._clear_active()
            self.note.set("该原始帧没有定位通道，请选用上一帧或下一帧。")
            return
        key = (self.scene, frame)
        if key == self.active:
            return
        self._clear_active()
        self.active = key
        self.note.set(f"正在读取原始第 {frame + 1} 帧并生成候选…")
        self.picked.set("滚轮放大，拖动平移，点击候选可查看直径。")
        if key in self.cache:
            self.cache.move_to_end(key)
            self._show(self.cache[key])
        else:
            self.pending = Event()
            self.tasks.put((key, self.pending))

    def _worker(self):
        while True:
            job = self.tasks.get()
            if job is None:
                return
            key, stopped = job
            if stopped.is_set():
                continue

            def check():
                if stopped.is_set():
                    raise models.Cancelled()

            try:
                raw, objects, unit = detection.target_frame_candidates(self.source, self.options, *key, check)
                check()
                limits = np.percentile(raw[::4, ::4], [2, 99.6])
                pixels = np.empty(raw.shape, dtype="uint8")
                for row in range(0, raw.shape[0], 192):
                    check()
                    pixels[row : row + 192] = display.displayed(
                        raw[row : row + 192].astype("float32"), limits
                    )
                image = Image.fromarray(pixels)
                factor = max(raw.shape) / geometry.SIDE
                polys = []
                for obj in objects:
                    poly = obj.get("poly")
                    if poly is None or len(poly) < 3:
                        theta = np.linspace(0, 2 * np.pi, 49)
                        poly = np.column_stack(
                            (obj["x"] + obj["r"] * np.cos(theta), obj["y"] + obj["r"] * np.sin(theta))
                        )
                    polys.append((np.asarray(poly).reshape(-1, 2) + 0.5) * factor - 0.5)
                check()
                self.results.put((key, stopped, (image, objects, polys), None))
            except Exception as exc:
                if not stopped.is_set():
                    self.results.put((key, stopped, None, str(exc)))

    def _poll(self):
        while not self.closed:
            try:
                key, token, payload, error = self.results.get_nowait()
            except Empty:
                break
            if key != self.active or token.is_set():
                continue
            self.pending = None
            if error:
                self._clear_active()
                self.note.set(error)
                continue
            self.cache[key] = payload
            while len(self.cache) > 3 or (
                len(self.cache) > 1
                and sum(item[0].width * item[0].height for item in self.cache.values()) > 64 * 1024**2
            ):
                self.cache.popitem(last=False)
            self._show(payload)
        if not self.closed:
            self.timer = self.win.after(65, self._poll)

    def _show(self, payload):
        self.raw_image, self.objects, self.polys = payload
        self._reset_scales()
        self._fit()
        self._limits_changed()

    def _reset_scales(self):
        largest = max((obj["d"] for obj in self.objects), default=1.0) / self._factor(self.unit)
        for scale in self.scales:
            scale.configure(to=max(1.0, largest * 1.02))

    def _slide(self, index, value):
        if not self.control_update:
            self.limits[index].set(format(float(value), ".5g"))

    def _limits_changed(self, *unused):
        if self.control_update:
            return
        try:
            low, high = self._read_limits()
        except (ValueError, OverflowError):
            self.note.set("请输入有效范围：最小值 ≥ 0，最大值 ≥ 最小值，或最大值为 0 表示不限。")
            self.apply_button.state(["disabled"])
            self.canvas.delete("candidate")
            for tag in NAMES:
                self.count_text[tag].set(NAMES[tag] + " —")
            return
        self.control_update = True
        try:
            for var, scale, value in zip(self.scale_values, self.scales, (low, high)):
                var.set(min(float(scale.cget("to")), value / self._factor(self.unit)))
        finally:
            self.control_update = False
        if self.raw_image is None:
            return
        self.note.set(f"第 {self.active[1] + 1} 帧，数量为抽样前的候选数。" + self.mode_note)
        self.apply_button.state(["!disabled"])
        self._draw_overlay()

    def _fit(self):
        if self.raw_image is None:
            return
        self.zoom = 1.0
        self.center = (self.raw_image.width / 2, self.raw_image.height / 2)
        self._draw_view()

    def _zoom_at(self, factor, x=None, y=None):
        if self.raw_image is None or self.transform is None:
            return
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        x, y = (w / 2 if x is None else x), (h / 2 if y is None else y)
        scale, left, top = self.transform
        target = (x / scale + left, y / scale + top)
        zoom = max(1.0, min(64, self.zoom * factor))
        if zoom == self.zoom:
            return
        next_scale = scale * zoom / self.zoom
        self.center = (target[0] - (x - w / 2) / next_scale, target[1] - (y - h / 2) / next_scale)
        self.zoom = zoom
        self._draw_view()

    def _schedule_view(self):
        if self.redraw_job is None and not self.closed:
            self.redraw_job = self.win.after_idle(self._draw_view)

    def _draw_view(self):
        if self.redraw_job:
            self.win.after_cancel(self.redraw_job)
        self.redraw_job = None
        if self.raw_image is None:
            return
        w, h = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        width, height = self.raw_image.size
        scale = self.zoom * min(w / width, h / height)
        vw, vh = w / scale, h / scale
        cx = width / 2 if vw >= width else min(width - vw / 2, max(vw / 2, self.center[0]))
        cy = height / 2 if vh >= height else min(height - vh / 2, max(vh / 2, self.center[1]))
        left, top = cx - vw / 2, cy - vh / 2
        self.center = (cx, cy)
        self.transform = scale, left, top
        layer = self.raw_image.transform(
            (w, h),
            Image.Transform.EXTENT,
            (left, top, left + vw, top + vh),
            resample=Image.Resampling.BILINEAR,
            fillcolor=18,
        )
        self.photo = ImageTk.PhotoImage(layer, master=self.win)
        self.canvas.delete("raw")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo, tags="raw")
        self.canvas.tag_lower("raw")
        self._draw_overlay()

    def _draw_overlay(self):
        if self.raw_image is None or self.transform is None:
            return
        self.canvas.delete("candidate")
        try:
            low, high = self._read_limits()
        except ValueError:
            return
        scale, left, top = self.transform
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        counts = Counter()
        for index, (obj, poly) in enumerate(zip(self.objects, self.polys)):
            category = classify_diameter(obj["d"], low, high)
            counts[category] += 1
            if not self.overlay.get():
                continue
            xy = (poly - (left, top)) * scale
            if xy[:, 0].max() < 0 or xy[:, 1].max() < 0 or xy[:, 0].min() > w or xy[:, 1].min() > h:
                continue
            xy = np.vstack((xy, xy[0])).ravel().tolist()
            self.canvas.create_line(
                xy, fill=COLORS[category], width=3 if self.selected == index else 1.5, tags="candidate"
            )
        for tag in NAMES:
            self.count_text[tag].set(f"{NAMES[tag]} {counts[tag]}")
        if self.selected is not None:
            measured = self.objects[self.selected]["d"]
            val = measured / self._factor(self.unit)
            kind = NAMES[classify_diameter(measured, low, high)]
            self.picked.set(f"候选 {self.selected + 1}  ·  等效直径 {val:.5g} {self.unit}  ·  {kind}")

    def _press(self, e):
        self.drag = (e.x, e.y, self.center)

    def _drag(self, e):
        if self.drag and self.transform:
            x, y, center = self.drag
            self.center = (
                center[0] + (x - e.x) / self.transform[0],
                center[1] + (y - e.y) / self.transform[0],
            )
            self._schedule_view()

    def _release(self, e):
        if not self.drag or not self.transform:
            self.drag = None
            return
        x, y, _ = self.drag
        self.drag = None
        if abs(e.x - x) + abs(e.y - y) > 5:
            return
        scale, left, top = self.transform
        native_factor = max(self.raw_image.size) / geometry.SIDE
        wx = ((e.x / scale + left) + 0.5) / native_factor - 0.5
        wy = ((e.y / scale + top) + 0.5) / native_factor - 0.5
        hits = []
        for i, obj in enumerate(self.objects):
            dx, dy = obj["x"] - wx, obj["y"] - wy
            distance = (dx * dx + dy * dy) ** 0.5
            if distance <= max(1.2 * obj["r"], 4 / (scale * native_factor)):
                hits.append((distance / max(obj["r"], 0.001), i))
        self.selected = min(hits)[1] if hits else None
        if self.selected is None:
            self.picked.set("滚轮放大，拖动平移，点击候选可查看直径。")
        self._draw_overlay()

    def _apply(self):
        if self.raw_image is None:
            return
        try:
            if self.active != (self.scene, int(self.frame_text.get()) - 1):
                self._load()
                return
            limits = self._read_limits()
        except ValueError as exc:
            self.note.set(str(exc))
            return
        self.on_apply(*limits)
        self.close()

    def close(self):
        self.closed = True
        if self.pending:
            self.pending.set()
        self.tasks.put(None)
        if self.timer:
            self.win.after_cancel(self.timer)
        if self.redraw_job:
            self.win.after_cancel(self.redraw_job)
        self.win.destroy()
