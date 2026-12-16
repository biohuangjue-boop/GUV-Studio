"""Optional manual controls for the same one-click workflow."""

import math
import re
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox, ttk

from guvstudio.desktop.help_text import hint
from guvstudio.pipeline.smart_overrides import CHOICES, normalize
from guvstudio.selection.relink_settings import DEFAULTS as RELINK_DEFAULTS
from guvstudio.selection.relink_settings import normalize as normalize_relink


def edit_source(panel, key):
    """Set the measurement and acquisition metadata of one dataset in place."""
    app = panel.app
    if app.busy or key not in app.sources:
        return
    source = app.sources[key]
    info = app.metadata(key)
    labels = app.labels_for(key)
    win = tk.Toplevel(panel)
    win.transient(app.root)
    win.title("通道与空间标定")
    body = ttk.Frame(win, padding=16, style="Card.TFrame")
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    ttk.Label(body, text=info.path.name, style="Caption.TLabel", wraplength=360).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 10)
    )

    def row(i, title):
        ttk.Label(body, text=title, style="Card.TLabel").grid(
            row=i, column=0, sticky="w", padx=(0, 16), pady=5
        )

    def choice(i, title, values, selected):
        row(i, title)
        box = ttk.Combobox(body, values=list(values.values()), state="readonly", width=24)
        box.current(tuple(values).index(selected))
        box.grid(row=i, column=1, sticky="ew", pady=5)
        return box

    primary = choice(1, "主定量通道", labels, source.egfp)
    hint(primary, "预览和逐球统计使用的主要信号。智能分析会同时测量所有可读通道。")
    membrane = {None: "未指定", **labels}
    preferred = choice(2, "膜通道", membrane, source.membrane)
    hint(preferred, "自动定位会优先考虑有稳定边缘的膜通道。指定定位通道后，以指定通道为准。")
    locating = {None: "自动选择", **labels}
    locator = choice(3, "定位通道", locating, source.locator_channel)
    hint(locator, "只用来识别位置与追踪。零强度或弱边界时可以指定其他通道。")
    z = choice(4, "Z 层", {level: str(level) for level in info.z}, source.z)
    row(5, "像素大小（µm/px）")
    pixel = tk.StringVar(win, str(source.pixel_um) if source.pixel_um else "")
    entry = ttk.Entry(body, textvariable=pixel)
    entry.grid(row=5, column=1, sticky="ew", pady=5)
    hint(entry, "留空时按像素统计。该值决定尺寸、面积和直径筛选使用的单位。")
    note = ttk.Label(
        body, text="尺寸按像素标定，智能分析同时测量所有通道。", style="Hint.TLabel", wraplength=370
    )
    note.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 12))

    def save(*_):
        if app.busy or app.sources.get(key) != source:
            note.configure(text="数据源已更改或正在计算，完成后请重新打开。")
            return
        try:
            scale = float(pixel.get().strip()) if pixel.get().strip() else None
            if scale is not None and (not math.isfinite(scale) or scale <= 0):
                raise ValueError
        except ValueError:
            note.configure(text="像素大小请输入正数，或留空使用 px。")
            entry.focus_set()
            return
        updated = replace(
            source,
            egfp=tuple(labels)[primary.current()],
            membrane=tuple(membrane)[preferred.current()],
            z=info.z[z.current()],
            locator_channel=tuple(locating)[locator.current()],
            pixel_um=scale,
        )
        app.sources[key] = updated
        app.tree.selection_set(key)
        if key in app.source_info:
            app.tree.set(key, "frames", info.count(updated))
        app.sync_source()
        panel.source_tree.selection_set(key)
        panel.show_locator_channel()
        win.destroy()

    def reset():
        from guvstudio.desktop.intake import guess

        g, m = guess(info)
        primary.current(tuple(labels).index(g))
        preferred.current(tuple(membrane).index(m))
        locator.current(0)
        z.current(0)
        original = info.source.pixel_um if key in app.source_info else info.pixel_um
        pixel.set(str(original) if original else "")

    commands = ttk.Frame(body, style="Card.TFrame")
    commands.grid(row=7, column=0, columnspan=2, sticky="ew")
    ttk.Button(commands, text="恢复文件默认值", command=reset).pack(side="left")
    ttk.Button(commands, text="应用", style="Primary.TButton", command=save).pack(side="right")
    ttk.Button(commands, text="取消", command=win.destroy).pack(side="right", padx=6)
    win.bind("<Escape>", lambda _: win.destroy())
    win.bind("<Return>", save)
    win.grab_set()
    win.focus_set()
    return win


def edit(panel, *, tracking_tab=False):
    win = tk.Toplevel(panel)
    win.title("关键帧与检测设置")
    win.transient(panel.app.root)
    tabs = ttk.Notebook(win)
    tabs.pack(fill="both", expand=True, padx=10, pady=(10, 0))
    body = ttk.Frame(tabs, padding=10)
    tabs.add(body, text="关键帧与统计对象")
    body.columnconfigure(1, weight=1)
    config = panel.strategy
    entries = {}

    def label(row, title):
        ttk.Label(body, text=title).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=3)

    def entry(row, title, value):
        label(row, title)
        var = tk.StringVar(win, value=value)
        ttk.Entry(body, textvariable=var).grid(row=row, column=1, sticky="ew", pady=3)
        return var

    def combo(row, title, labels, index=0):
        label(row, title)
        box = ttk.Combobox(body, values=labels, state="readonly", width=30)
        box.current(index)
        box.grid(row=row, column=1, sticky="ew", pady=3)
        return box

    scope_modes = ["all", "reference", "forward", "since"]
    modes = ["全段逐帧统计", "固定对照帧编号，查看全段", "从指定帧重新追踪", "从指定帧起逐帧统计"]
    modes.append("固定对照帧编号，只向后统计")
    scope_modes.append("anchor")
    if panel.reference_frames:
        modes.append("沿用复核页各视野的设置")
    mode = combo(
        0,
        "统计对象",
        modes,
        len(scope_modes) if panel.reference_frames else scope_modes.index(panel.scope_mode),
    )
    ref = entry(1, "原始帧号", panel.reference_frame or 1)
    keys = entry(2, "校准关键帧", "，".join(map(str, config.get("keyframes", []))))
    hint(body.grid_slaves(row=2, column=1)[0], "用指定原始帧比较检测策略，例如 2, 5, 8。留空由软件选择。")
    hint(mode, "统计起点限定参与统计的帧。固定对照帧编号只跟随该帧入组的球。")
    ref_entry = body.grid_slaves(row=1, column=1)[0]

    def sync_reference(*_):
        ref_entry.configure(state="normal" if 0 < mode.current() < len(scope_modes) else "disabled")

    mode.bind("<<ComboboxSelected>>", sync_reference)
    sync_reference()
    body = ttk.Frame(tabs, padding=10)
    tabs.add(body, text="检测与定量")
    body.columnconfigure(1, weight=1)
    captions = {
        "candidate_mode": "找球方法",
        "segmentation_strategy": "定位轮廓",
        "area_boundary": "计算面积的边界",
        "center_method": "圆心定位",
    }
    menus = {}
    for row, (key, title) in enumerate(captions.items(), 4):
        choices = {k: v for k, v in CHOICES[key].items() if k != "auto_select"}
        values = ["", *choices]
        menus[key] = (
            combo(row, title, ["智能 / 默认", *choices.values()], values.index(config.get(key, ""))),
            values,
        )
    entries["sensitivity"] = entry(8, "检测灵敏度（0.65–1.50）", config.get("sensitivity", ""))
    entries["core"] = entry(9, "荧光核心半径比例（0.15–0.80）", config.get("core", ""))
    bridge = combo(
        10,
        "用前后帧核对单帧缺口",
        ("智能 / 默认", "开启", "关闭"),
        0 if "smart_bridge" not in config else (1 if config["smart_bridge"] else 2),
    )
    for row in (8, 9):
        hint(body.grid_slaves(row=row, column=1)[0], "留空使用智能默认值。修改后需从原图重新计算。")
    hint(menus["area_boundary"][0], "选择用于测量面积和等效直径的边界。")
    body = ttk.Frame(tabs, padding=10)
    tabs.add(body, text="断轨接回")
    if tracking_tab:
        tabs.select(body)
    body.columnconfigure(1, weight=1)
    enabled = tk.BooleanVar(win, panel.relink["enabled"])
    ttk.Checkbutton(body, text="自动断轨接回（新分析默认开启）", variable=enabled).grid(
        row=0, columnspan=2, sticky="w", pady=5
    )
    controls = {}
    for row, (key, title, mult) in enumerate(
        (
            ("max_gap", "最长缺测间隔（0–12）", 1),
            ("max_shift", "最大位移（0.10–1.50 倍半径）", 1),
            ("max_size_change", "最大尺寸差（5%–80%）", 100),
            ("min_similarity", "最低原图相似度（0.40–0.98）", 1),
        ),
        1,
    ):
        controls[key] = (entry(row, title, f"{panel.relink[key] * mult:g}"), mult)
    hint(body.grid_slaves(row=1, column=1)[0], "0 帧允许接回相邻两帧。同帧共存或身份有竞争时保留原编号。")
    hint(body.grid_slaves(row=4, column=1)[0], "提高相似度门槛，会减少接回。")
    stability_levels = ("cautious", "balanced", "flexible", "off")
    stable = combo(
        6,
        "统计轨迹所需证据",
        ("连续 3 帧可信", "连续 2 帧可信", "2 次可信观测，中间可空 1 帧", "关闭稳定性筛选"),
        stability_levels.index(panel.stability),
    )

    def reset():
        mode.current(0)
        ref.set("1")
        keys.set("")
        bridge.current(0)
        sync_reference()
        for box, _ in menus.values():
            box.current(0)
        for var in entries.values():
            var.set("")
        enabled.set(RELINK_DEFAULTS["enabled"])
        stable.current(stability_levels.index("balanced"))
        for key, (var, mult) in controls.items():
            var.set(f"{RELINK_DEFAULTS[key] * mult:g}")

    def save():
        try:
            result = {k: vals[box.current()] for k, (box, vals) in menus.items() if box.current()}
            for k, var in entries.items():
                if var.get().strip():
                    result[k] = float(var.get().strip())
            if bridge.current():
                result["smart_bridge"] = bridge.current() == 1
            if keys.get().strip():
                result["keyframes"] = [int(t) for t in re.split(r"[,，、;；\s]+", keys.get().strip()) if t]
            target = int(ref.get()) if 0 < mode.current() < len(scope_modes) else None
            if target is not None and target < 1:
                raise ValueError("对照帧从 1 开始")
            relink = {
                "enabled": enabled.get(),
                **{
                    key: (int(var.get()) if key == "max_gap" else float(var.get()) / mult)
                    for key, (var, mult) in controls.items()
                },
            }
            relink = normalize_relink(relink)
            if "detection_policy" in config:
                result["detection_policy"] = config["detection_policy"]
            if panel.app.busy:
                raise ValueError("正在分析，请待任务完成后再应用。")
            panel.strategy = normalize(result)
            panel.relink = relink
            panel.stability = stability_levels[stable.current()]
            panel.reference_frame = target
            if mode.current() < len(scope_modes):
                panel.reference_frames = {}
                panel.scope_mode = scope_modes[mode.current()]
            panel.show_scope()
            panel.update_advanced_hint()
        except (ValueError, OverflowError) as exc:
            messagebox.showwarning("请检查关键帧与策略", str(exc), parent=win)
            return
        win.destroy()

    footer = ttk.Frame(win, padding=10)
    footer.pack(fill="x")
    ttk.Button(footer, text="恢复默认设置", command=reset).pack(side="left")
    ttk.Button(footer, text="应用", command=save).pack(side="right")
    ttk.Button(footer, text="取消", command=win.destroy).pack(side="right", padx=5)
    win.bind("<Escape>", lambda _: win.destroy())
    win.grab_set()
    win.focus_set()
    return win
