"""Optional manual controls for the same one-click workflow."""

import math
import re
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox, ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.help_text import hint
from guvstudio.desktop.words import tr
from guvstudio.pipeline.smart_overrides import CHOICES, normalize
from guvstudio.selection.relink_settings import DEFAULTS as RELINK_DEFAULTS
from guvstudio.selection.relink_settings import normalize as normalize_relink


def calibration_label(scale, original, reason=""):
    """Describe the effective setting without rounding the value used by the analysis."""
    if scale is not None:
        mode = "自动标定" if scale == original else "手动标定"
        return f"{mode} · {scale:.6g} µm/px"
    if original is not None:
        return "已选 px · 可恢复自动标定"
    return "未标定 · px · " + (reason or "可在「通道与标定」中填写")


def edit_source(panel, key):
    """Set the measurement and acquisition metadata of one dataset in place."""
    app = panel.app
    if app.busy or key not in app.sources:
        return
    source = app.sources[key]
    info = app.metadata(key)
    labels = {i: f"{i + 1} · {info.channel_names[i]}" for i in info.channels}
    win = tk.Toplevel(panel)
    win.transient(app.root)
    win.title(tr("通道与空间标定"))
    body = ttk.Frame(win, padding=16, style="Card.TFrame")
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    ttk.Label(body, text=info.path.name, style="Caption.TLabel", wraplength=360).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 10)
    )

    def row(i, title):
        ui.Label(body, text=title, style="Card.TLabel").grid(
            row=i, column=0, sticky="w", padx=(0, 16), pady=5
        )

    def choice(i, title, values, selected):
        row(i, title)
        box = ui.Choice(body, values=list(values.values()), state="readonly", width=24)
        box.current(tuple(values).index(selected))
        box.grid(row=i, column=1, sticky="ew", pady=5)
        return box

    primary = choice(1, "主定量通道", labels, source.egfp)
    hint(primary, "多通道数据中，明场只作定位和图像参照。其余可读通道分别定量。")
    membrane = {None: "未指定", **labels}
    preferred = choice(2, "膜通道", membrane, source.membrane)
    hint(preferred, "自动定位会优先考虑有稳定边缘的膜通道。指定定位通道后，以指定通道为准。")
    locating = {None: "自动选择", **labels}
    locator = choice(3, "定位通道", locating, source.locator_channel)
    hint(locator, "只用来识别位置与追踪。零强度或弱边界时可以指定其他通道。")
    bright = choice(4, "明场（BF）", membrane, source.brightfield)
    hint(bright, "选择现有的明场或透射光通道。多通道时不把明场计作荧光。选定后会同步定位通道，可再单独修改。")
    bright.bind("<<ComboboxSelected>>", lambda _: set_roles())
    z = choice(5, "Z 层", {level: str(level) for level in info.z}, source.z)
    original = getattr(info, "source", info).pixel_um
    reason = getattr(info, "calibration_note", "")
    row(6, "文件标定")
    recorded = f"{original:.6g} µm/px" if original is not None else reason or "未找到可靠标定"
    ui.Label(body, text=recorded, style="Line.TLabel", wraplength=250).grid(row=6, column=1, sticky="w")
    row(7, "像素大小（µm/px）")
    pixel = tk.StringVar(win, str(source.pixel_um) if source.pixel_um else "")
    entry = ttk.Entry(body, textvariable=pixel)
    entry.grid(row=7, column=1, sticky="ew", pady=5)
    hint(entry, "填写每个原图像素对应的微米数。例如 10 µm 对应 25 px，填写 0.4。没有可靠标定时用 px 和 px²，不能仅凭物镜倍数换算。")

    def restore_scale():
        pixel.set(str(original) if original is not None else "")

    actions = ttk.Frame(body, style="Card.TFrame")
    actions.grid(row=8, column=1, sticky="w")
    restore = ui.Button(actions, text="恢复自动标定", width=0, command=restore_scale)
    restore.pack(side="left")
    restore.configure(state="disabled" if original is None else "normal")
    hint(restore, "只恢复文件记录的像素大小，保留通道和 Z 层。")
    ui.Button(actions, text="使用 px", width=0, command=lambda: pixel.set("")).pack(side="left", padx=(6, 0))
    note = ui.Label(body, style="Hint.TLabel", wraplength=390)
    note.grid(row=9, column=0, columnspan=2, sticky="w", pady=(8, 12))

    def set_roles():
        from guvstudio.imaging.brightfield import primary_for

        bf = tuple(membrane)[bright.current()]
        if bf is not None:
            locator.current(tuple(locating).index(bf))
            if preferred.current() == bright.current():
                preferred.current(0)
            main = primary_for(info.channels, tuple(labels)[primary.current()], bf, tuple(membrane)[preferred.current()])
            primary.current(tuple(labels).index(main))
            text = "已用明场定位。可另选定位通道，荧光与明场分开显示。"
            note.configure(text=text if len(labels) > 1 else "仅明场，强度读数代表明暗，不代表荧光。")
        else:
            describe()

    def read_scale():
        raw = pixel.get().strip()
        if not raw:
            return None
        scale = float(raw)
        if not math.isfinite(scale) or scale <= 0:
            raise ValueError
        return scale

    def describe(*_):
        try:
            scale = read_scale()
        except ValueError:
            note.configure(text="像素大小请输入正数，或留空使用 px。")
            return
        if scale is None:
            note.configure(text="留空时直径用 px，面积用 px²。已知标定可在上方填写。")
        else:
            mode = "自动标定" if scale == original else "手动标定"
            note.configure(text=f"{mode} · 直径用 µm，面积用 µm²。")

    pixel.trace_add("write", describe)
    describe()

    def save(*_):
        if app.busy or app.sources.get(key) != source:
            note.configure(text="数据源已更改或正在计算，完成后请重新打开。")
            return
        try:
            scale = read_scale()
        except ValueError:
            describe()
            entry.focus_set()
            return
        bf = tuple(membrane)[bright.current()]
        if bf is not None and preferred.current() == bright.current():
            note.configure(text="明场与膜染料不能指定为同一个通道。")
            return
        if len(labels) > 1 and bf == tuple(labels)[primary.current()]:
            note.configure(text="请选择明场以外的主定量通道。")
            return
        updated = replace(
            source,
            brightfield=bf,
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
        from guvstudio.imaging.brightfield import identify

        g, m = guess(info)
        bright.current(tuple(membrane).index(identify(info)))
        primary.current(tuple(labels).index(g))
        preferred.current(tuple(membrane).index(m))
        locator.current(0)
        z.current(0)
        restore_scale()

    commands = ttk.Frame(body, style="Card.TFrame")
    commands.grid(row=10, column=0, columnspan=2, sticky="ew")
    ui.Button(commands, text="恢复文件默认值", command=reset).pack(side="left")
    ui.Button(commands, text="应用", style="Primary.TButton", command=save).pack(side="right")
    ui.Button(commands, text="取消", command=win.destroy).pack(side="right", padx=6)
    win.bind("<Escape>", lambda _: win.destroy())
    win.bind("<Return>", save)
    win.grab_set()
    win.focus_set()
    return win


def edit(panel, *, tracking_tab=False):
    from guvstudio.desktop import ranking_ui
    from guvstudio.desktop.clear_strictness_ui import StrictnessPicker
    from guvstudio.desktop.jobs import resolved_cohort
    from guvstudio.desktop.motion_ui import MotionOptions
    from guvstudio.desktop.target_ui import TARGETS, target_note
    from guvstudio.desktop.workspace import PROFILES
    from guvstudio.measurement.region_signal import DEFAULT
    from guvstudio.measurement.region_signal import normalize as normalize_regions
    from guvstudio.pipeline.smart_overrides import DETECTION_POLICIES, clarity_preset
    from guvstudio.selection.diameter_preview import validate_range
    from guvstudio.selection.track_control import relink_level, relink_settings

    original_sources = tuple(panel.app.sources.items())
    original_run = (id(panel.trial), panel.finished, panel.app.handled_web_job)
    win = tk.Toplevel(panel)
    win.title(tr("更多设置 · 当前项目"))
    win.transient(panel.app.root)
    tabs = ttk.Notebook(win)
    tabs.pack(fill="both", expand=True, padx=10, pady=(10, 0))
    body = ttk.Frame(tabs, padding=10)
    tabs.add(body, text=tr("关键帧与统计对象"))
    body.columnconfigure(1, weight=1)
    config = dict(panel.strategy)
    entries = {}

    def label(row, title):
        ui.Label(body, text=title).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=3)

    def entry(row, title, value, tip=None):
        label(row, title)
        var = tk.StringVar(win, value=value)
        box = ttk.Entry(body, textvariable=var)
        box.grid(row=row, column=1, sticky="ew", pady=3)
        if tip:
            hint(box, tip)
        return var

    def combo(row, title, labels, index=0):
        label(row, title)
        box = ui.Choice(body, values=labels, state="readonly", width=30)
        box.current(index)
        box.grid(row=row, column=1, sticky="ew", pady=3)
        return box

    scope_modes = tuple(panel.scope_modes)
    modes = list(panel.scope_modes.values())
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
    tabs.add(body, text=tr("分割与定量"))
    body.columnconfigure(1, weight=1)
    policy = combo(0, "检测偏好", tuple(DETECTION_POLICIES.values()),
                   tuple(DETECTION_POLICIES).index(config.get("detection_policy", "balanced")))
    hint(policy, "与主窗口共用策略。未手动指定清晰度时同步推荐筛选条件。")
    indicator = tk.StringVar(win)
    ui.Label(body, textvariable=indicator, style="Hint.TLabel").grid(row=1, columnspan=2, sticky="w")
    captions = {
        "candidate_mode": "① 分析对象与找球方法",
        "segmentation_strategy": "② 边界怎么画",
        "area_boundary": "③ 面积用哪条边",
        "center_method": "中心定位",
    }
    menus = {}
    for row, (key, title) in enumerate(captions.items(), 4):
        choices = {k: v for k, v in CHOICES[key].items() if k != "auto_select"}
        if key == "area_boundary" and config.get(key) != "follow":
            # Keep an explicit old override editable without creating a duplicate
            # choice for new projects where following the outline is the default.
            choices.pop("follow", None)
        values = ["", *choices]
        labels = ["智能 / 默认", *choices.values()]
        if key == "candidate_mode":
            labels[0] = TARGETS[0]
            labels[values.index("free_outline")] = TARGETS[1] + " · 按实际轮廓"
        if key == "area_boundary":
            labels[0] = "跟随描边（默认）"
            if "follow" in choices:
                labels[values.index("follow")] = "跟随描边（原有指定）"
        menus[key] = (
            combo(row, title, labels, values.index(config.get(key, ""))),
            values,
        )
    hint(menus["candidate_mode"][0], "决定哪些目标能被找到。杆状和异形选按实际轮廓，大小差异大可选多尺度。")
    entries["sensitivity"] = entry(
        8, "找球灵敏度（0.65–1.50）", config.get("sensitivity", ""),
        "留空自动选择。调高可多找弱边缘，也易误圈杂点。",
    )
    entries["core"] = entry(9, "荧光核心半径比例（0.15–0.80）", config.get("core", ""))
    bridge = combo(
        10,
        "用前后帧核对单帧缺口",
        ("智能 / 默认", "开启", "关闭"),
        0 if "smart_bridge" not in config else (1 if config["smart_bridge"] else 2),
    )
    for row in (8, 9):
        hint(body.grid_slaves(row=row, column=1)[0], "留空使用智能默认值。修改后需从原图重新计算。")
    hint(menus["segmentation_strategy"][0], "选择用来提取边界的方法。确认运行后才会计算，试跑可先看少数帧。")
    hint(menus["area_boundary"][0], "选择用于测量面积和等效直径的边界。")
    widths = [entry(11 + i, name, f"{v:g}") for i, (name, v) in enumerate(zip(
        ("膜区内宽 (px)", "膜区外宽 (px)", "内部间隔 (px)"), panel.app.region_widths
    ))]
    for i in range(11, 14):
        hint(body.grid_slaves(row=i, column=1)[0], "原图像素，0–20，步长 0.5。内外宽不能同时为零。")
    body = ttk.Frame(tabs, padding=10)
    tabs.add(body, text=tr("追踪与接回"))
    if tracking_tab:
        tabs.select(body)
    body.columnconfigure(1, weight=1)
    enabled = tk.BooleanVar(win, panel.relink["enabled"])
    ui.Checkbutton(body, text="自动断轨接回（新分析默认开启）", variable=enabled).grid(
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
    profile = combo(5, "追踪匹配策略", panel.profile_box.choices, panel.profile_box.current())
    hint(profile, "匹配决定相邻帧如何沿用编号。接回力度另行控制中断的轨迹能否相连。")
    level = relink_level(panel.relink)
    strength = combo(6, "接回力度", ["自定义", *map(str, range(11)), "11 · 加强", "12 · 长缺口"], 0 if level is None else level + 1)
    hint(strength, "改变力度会同步上面的接回阈值。手改阈值后显示「自定义」。")
    extensions = (0, 6, 12, 90)
    additional = combo(9, "同号补找", ["跟随接回力度", "最多 6 帧", "最多 12 帧", "最多 90 帧"],
                       extensions.index(panel.relink.get("same_id_gap", 0)))
    hint(additional, "前后同号时，逐帧查原图。只延长补找范围，不放宽异号匹配。超过 12 帧仅查近静止的荧光圆球。")
    motion = MotionOptions(body, config)
    motion.grid(row=7, columnspan=2, sticky="w", pady=(8, 0))
    motion_note = ui.Label(body, wraplength=455, style="Hint.TLabel")
    motion_note.grid(row=8, columnspan=2, sticky="w", pady=(4, 0))

    def refresh_extension(*_):
        box, values = menus["candidate_mode"]
        allowed = enabled.get() and values[box.current()] != "free_outline"
        additional.configure(state="readonly" if allowed else "disabled")

    enabled.trace_add("write", refresh_extension)

    def set_relink(settings):
        enabled.set(settings["enabled"])
        for key, (var, mult) in controls.items():
            var.set(f"{settings[key] * mult:g}")
        level = relink_level(settings)
        strength.current(0 if level is None else level + 1)

    def apply_strength(_event=None):
        if strength.current():
            set_relink(relink_settings(strength.current() - 1))

    strength.bind("<<ComboboxSelected>>", apply_strength)
    for variable in [enabled, *(v for v, _ in controls.values())]:
        variable.trace_add("write", lambda *_: strength.current(0))

    body = ttk.Frame(tabs, padding=10)
    tabs.add(body, text=tr("筛选与运行"))
    body.columnconfigure(1, weight=1)
    clear = tk.BooleanVar(win, panel.clear_only.get())
    manual = panel.manual_clarity

    def changed_clarity(*_):
        nonlocal manual
        manual = True
        show_policy()

    def show_policy():
        refresh_extension()
        desc = strictness.box.get() if clear.get() else "关闭"
        current_methods = {k: vals[box.current()] for k, (box, vals) in menus.items()}
        note = target_note(current_methods, clear.get())
        indicator.set(f"清晰单球 · {desc}  ·  {'已手动指定' if manual else '随推荐预设'}\n{note}")

    def policy_changed(*_):
        if not manual:
            selector, values = menus["candidate_mode"]
            enabled_now, level = clarity_preset(tuple(DETECTION_POLICIES)[policy.current()], values[selector.current()])
            clear.set(enabled_now)
            strictness.set(level)
        show_policy()

    strictness = StrictnessPicker(body, changed_clarity, show_label=False)
    strictness.set(panel.strictness.get())
    strictness.enable(clear.get())
    strictness.grid(row=0, column=1, sticky="w")
    clear.trace_add("write", lambda *_: strictness.enable(clear.get()))
    ui.Checkbutton(body, text="仅清晰单球", variable=clear, command=changed_clarity).grid(row=0, column=0, sticky="w")
    policy.bind("<<ComboboxSelected>>", policy_changed)
    menus["candidate_mode"][0].bind("<<ComboboxSelected>>", policy_changed)
    for k in ("segmentation_strategy", "area_boundary"):
        menus[k][0].bind("<<ComboboxSelected>>", lambda event: show_policy())
    show_policy()
    stability_levels = panel.admission_modes
    stable = combo(1, "轨迹入选", panel.admission_box.choices, stability_levels.index(panel.stability))
    limit = tk.BooleanVar(win, panel.limit_enabled.get())
    rank_box = ui.Checkbutton(body, text="按质量优选", variable=limit)
    rank_box.grid(row=2, column=0, sticky="w")
    hint(rank_box, ranking_ui.HELP)
    top_n = tk.StringVar(win, panel.limit_value.get())
    rank_input = ranking_ui.RankingInput(body, limit, top_n)
    rank_input.set(panel.rank_input.mode, panel.limit_value.get())
    rank_input.grid(row=2, column=1, sticky="ew")
    limit.trace_add("write", lambda *_: rank_input.lock(False))
    sizes = {}
    for i, unit in enumerate(panel.units):
        label(3+i, f"等效直径范围 ({unit})")
        bounds = ttk.Frame(body)
        bounds.grid(row=3+i, column=1, sticky="ew")
        sizes[unit] = [tk.StringVar(win, v.get()) for v in panel.ranges[unit]]
        for j, var in enumerate(sizes[unit]):
            if j:
                ui.Label(bounds, text=" 至 ").pack(side="left")
            control = ttk.Entry(bounds, textvariable=var, width=9)
            control.pack(side="left")
            hint(control, "按正式统计的等效直径筛选。固定编号时按入组帧判断。0 或留空表示该端不限。")
    trial_count = entry(6, "试跑帧数（3–10）", panel.trial_count.get())

    def update_motion_note(*_):
        scope = scope_modes[mode.current()] if mode.current() < len(scope_modes) else panel.scope_mode
        motion_note.configure(text=motion.notice(scope, trial_count.get()))

    mode.bind("<<ComboboxSelected>>", update_motion_note, add="+")
    for var in (*motion.variables.values(), trial_count):
        var.trace_add("write", update_motion_note)
    update_motion_note()
    ui.Label(body, text="按视野应用筛选，完整复核仍可调整。").grid(row=8, columnspan=2, sticky="w", pady=8)
    # Widgets are exposed for keyboard/UI tests without storing a second set of run settings.
    win.tabs = tabs
    win.motion = motion

    def reset():
        nonlocal manual
        manual = False
        mode.current(0)
        ref.set("1")
        keys.set("")
        bridge.current(0)
        sync_reference()
        for box, _ in menus.values():
            box.current(0)
        for var in entries.values():
            var.set("")
        additional.current(0)
        set_relink(RELINK_DEFAULTS)
        motion.restore({})
        stable.current(stability_levels.index("balanced"))
        profile.current(0)
        policy.current(0)
        for var, v in zip(widths, DEFAULT):
            var.set(f"{v:g}")
        clear.set(True)
        strictness.set("standard")
        show_policy()
        limit.set(False)
        rank_input.restore(None)
        trial_count.set("3")
        for pair in sizes.values():
            for var in pair:
                var.set("")

    def read_form():
        result = {k: vals[box.current()] for k, (box, vals) in menus.items() if box.current()}
        motion.write_to(result)
        for k, var in entries.items():
            if var.get().strip():
                result[k] = float(var.get().strip())
        if bridge.current():
            result["smart_bridge"] = bridge.current() == 1
        if keys.get().strip():
            result["keyframes"] = [int(t) for t in re.split(r"[,，、;；\s]+", keys.get().strip()) if t]
        target = int(ref.get()) if 0 < mode.current() < len(scope_modes) else None
        if target is not None and not 1 <= target <= 10_000_000:
            raise ValueError("请输入从 1 开始的原始帧号。")
        relink = {
            "enabled": enabled.get(),
            **{
                key: (int(var.get()) if key == "max_gap" else float(var.get()) / mult)
                for key, (var, mult) in controls.items()
            },
        }
        if additional.current() > 0:
            relink["same_id_gap"] = extensions[additional.current()]
        relink = normalize_relink(relink)
        result["detection_policy"] = tuple(DETECTION_POLICIES)[policy.current()]
        strategy = normalize(result)
        if panel.app.busy or original_sources != tuple(panel.app.sources.items()):
            raise ValueError("数据源已更改或正在分析，请稍后重新打开。")
        if original_run != (id(panel.trial), panel.finished, panel.app.handled_web_job):
            raise ValueError("项目已在复核页更新。请取消并重新打开更多设置，核对最新设置。")
        regions = normalize_regions([float(v.get()) for v in widths])
        n = int(trial_count.get())
        if not 3 <= n <= 10:
            raise ValueError("试跑帧数请输入 3 至 10 的整数。")
        rank_input.get()
        ranges = {unit: validate_range(*(v.get().strip() or 0 for v in pair))
                  for unit, pair in sizes.items()}
        return strategy, target, relink, regions, n, ranges

    def save(action=None):
        try:
            strategy, target, relink, regions, n, ranges = read_form()
        except (ValueError, OverflowError) as exc:
            messagebox.showwarning(tr("请检查分析设置"), tr(str(exc)), parent=win)
            return
        # Validate the entire draft before changing any live controls. Launch
        # through SimplePanel so trials, full runs and resumed runs share one snapshot.
        panel.restoring = True
        try:
            panel.strategy = strategy
            panel.motion.restore(strategy)
            panel.detection_box.current(policy.current())
            panel.relink = relink
            panel.stability = stability_levels[stable.current()]
            panel.profile_box.current(profile.current())
            if mode.current() < len(scope_modes):
                panel.reference_frame = target
                panel.reference_frames = {}
                panel.scope_mode = scope_modes[mode.current()]
            panel.app.set_regions(regions)
            panel.trial_count.set(str(n))
            panel.limit_enabled.set(limit.get())
            panel.rank_input.set(rank_input.mode, top_n.get())
            panel.manual_clarity = manual
            panel.clear_only.set(clear.get())
            panel.strictness.set(strictness.get())
            for unit, pair in ranges.items():
                for var, val in zip(panel.ranges[unit], pair):
                    var.set(str(val) if val else "")
            panel.show_scope()
            panel.update_advanced_hint()
        finally:
            panel.restoring = False
        win.destroy()
        panel.setting_changed()
        if action is not None:
            panel.use_trial.set(action == "trial")
            panel.launch(action == "trial")
        else:
            panel.app.status.set("设置已保存到当前窗口，尚未启动计算")

    current = panel.run_settings()
    prior = panel.saved_run[1] if panel.update_source(False, current) else None
    if prior:
        note = ui.Label(win, wraplength=465, style="Hint.TLabel")
        note.pack(fill="x", padx=12, pady=(4, 0))
    footer = ttk.Frame(win, padding=10)
    footer.pack(fill="x")
    ui.Button(footer, text="恢复默认", command=reset).pack(side="left")
    if panel.app.sources:
        launch = ui.Button(footer, text="运行全段并复核", command=lambda: save("full"),
                            style="Primary.TButton")
        launch.pack(side="right")
        ui.Button(footer, text="试跑", command=lambda: save("trial")).pack(side="right", padx=4)
    keep = ui.Button(footer, text="仅保存设置", command=save)
    keep.pack(side="right")
    hint(keep, "将设置带回主窗口，暂不计算。关闭项目前请运行分析或更新复核结果。")
    ui.Button(footer, text="取消", command=win.destroy).pack(side="right", padx=5)
    if prior:
        counts = [int(panel.app.tree.item(key, "values")[1]) for key, _ in current.inputs]

        def update_preview(*_):
            try:
                strategy, target, relink, regions, _, ranges = read_form()
                scope = current.cohort
                if mode.current() < len(scope_modes):
                    scope = resolved_cohort(scope_modes[mode.current()], {}, target, counts)
                draft = replace(
                    current, strategy=strategy, fit=tuple(PROFILES)[profile.current()],
                    cohort=scope, relink=relink, clear=clear.get(), strictness=strictness.get(),
                    stability=stability_levels[stable.current()], ranges=ranges,
                    top_n=rank_input.get(), regions=regions,
                )
                title, summary = draft.update_action(prior)
            except (ValueError, OverflowError):
                title, summary = "检查设置", "请核对参数，暂时无法预估计算范围"
            launch.configure(text=title)
            note.configure(text=summary)

        for control in (policy, mode, bridge, profile, strength, stable, strictness.box,
                        *(box for box, _ in menus.values())):
            control.bind("<<ComboboxSelected>>", update_preview, add="+")
        for var in (ref, keys, *entries.values(), *widths, enabled, clear, limit, top_n, trial_count,
                    *motion.variables.values(),
                    *(var for var, _ in controls.values()), *(v for pair in sizes.values() for v in pair)):
            var.trace_add("write", update_preview)
        update_preview()
    win.bind("<Escape>", lambda _: win.destroy())
    win.grab_set()
    win.focus_set()
    return win
