"""Desktop controls for selecting methods and comparing a shared image region."""

import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from guvstudio.segmentation.boundary import AREA_BOUNDARIES, STRATEGIES, STRATEGY_DESCRIPTIONS
from guvstudio.segmentation.centers import CENTER_METHODS
from guvstudio.segmentation.segment import CANDIDATE_DESCRIPTIONS, CANDIDATE_MODES


def _selector(parent, choices, key):
    combo = ttk.Combobox(parent, values=list(choices.values()), state="readonly", width=22)
    combo.current(list(choices).index(key))
    return combo


def edit_settings(app):
    if app.busy:
        return
    win = tk.Toplevel(app.root)
    win.title("分割与圆心设置")
    win.transient(app.root)
    footer = ttk.Frame(win, style="Card.TFrame", padding=(12, 8))
    footer.pack(side="bottom", fill="x")
    tabs = ttk.Notebook(win)
    tabs.pack(fill="both", expand=True, padx=8, pady=(8, 0))
    panel = ttk.Frame(tabs, style="Card.TFrame", padding=12)
    tracking = ttk.Frame(tabs, style="Card.TFrame", padding=12)
    tabs.add(panel, text="分割与圆心")
    tabs.add(tracking, text="追踪与复核")
    tabs.enable_traversal()
    methods = [
        ("候选检测", CANDIDATE_MODES, CANDIDATE_DESCRIPTIONS, app.candidate_mode),
        ("定位轮廓策略", STRATEGIES, STRATEGY_DESCRIPTIONS, app.segmentation_strategy),
        (
            "测量圆心",
            CENTER_METHODS,
            {
                "centroid": "按闭合轮廓内的面积计算几何中心，可用于非圆形囊泡。",
                "circle": "在接近圆形的轮廓上拟合圆，输出圆心和拟合残差。",
            },
            app.center_method,
        ),
        (
            "计算面积的边界",
            AREA_BOUNDARIES,
            {
                "follow": "使用定位轮廓策略给出的面积与直径。",
                **{k: STRATEGY_DESCRIPTIONS[k] for k in AREA_BOUNDARIES if k != "follow"},
            },
            app.area_boundary,
        ),
    ]
    selections = []
    hint_width = min(round(win.winfo_fpixels("3.8i")), int(win.winfo_screenwidth() * 0.82))
    for i, (title, choices, descriptions, setting) in enumerate(methods):
        ttk.Label(panel, text=title, style="Card.TLabel").grid(row=2 * i, column=0, sticky="w", padx=(0, 12))
        combo = _selector(panel, choices, setting.get())
        combo.grid(row=2 * i, column=1, sticky="ew")
        hint = ttk.Label(panel, style="Hint.TLabel", wraplength=hint_width, justify="left")
        hint.grid(row=2 * i + 1, column=0, columnspan=2, sticky="ew", pady=(4, 12))
        keys = list(choices)

        def describe(event=None, combo=combo, keys=keys, hint=hint, descriptions=descriptions):
            hint.configure(text=descriptions.get(keys[combo.current()], ""))

        combo.bind("<<ComboboxSelected>>", describe)
        describe()
        selections.append((setting, keys, combo))

    sequence = tk.BooleanVar(value=app.sequence_tracking.get())
    ttk.Checkbutton(
        tracking, text="整段原图连续追踪（缺测后逐帧寻找原编号，含末帧）", variable=sequence
    ).grid(row=0, column=0, sticky="w", pady=5)
    verified = tk.BooleanVar(value=app.verified_tracking.get())
    ttk.Checkbutton(tracking, text="额外纳入双向外观寻回结果", variable=verified).grid(
        row=1, column=0, sticky="w", pady=3
    )
    adaptive = tk.BooleanVar(value=app.scale_tracking.get())
    ttk.Checkbutton(tracking, text="尺度自适应追踪（GUV 逐渐变大或变小）", variable=adaptive).grid(
        row=2, column=0, sticky="w", pady=3
    )
    local = tk.BooleanVar(value=app.local_tracking.get())
    ttk.Checkbutton(tracking, text="原位邻域寻回（允许轻微位移、尺寸和亮度变化）", variable=local).grid(
        row=3, column=0, sticky="w", pady=3
    )
    if app.cohort_mode() == "all_frames":
        for widget in tracking.winfo_children():
            widget.configure(state="disabled")
        ttk.Label(
            tracking,
            text="逐帧全场模式使用一对一关联，固定队列的寻回设置仅用于对照帧模式。",
            style="Hint.TLabel",
            wraplength=380,
        ).grid(row=6, column=0, sticky="w", pady=6)
    audit = tk.BooleanVar(value=app.auto_review.get())
    reviewbar = ttk.Frame(tracking, style="Card.TFrame")
    reviewbar.grid(row=4, column=0, sticky="w", pady=5)
    ttk.Checkbutton(reviewbar, text="自动图像复核", variable=audit).pack(side="left")
    ttk.Label(reviewbar, text="直径变化阈值 (%)").pack(side="left")
    threshold = ttk.Entry(reviewbar, width=6)
    threshold.insert(0, str(app.review_change_pct.get()))
    threshold.pack(side="left")

    def save():
        try:
            change = float(threshold.get())
            if not 1 <= change <= 200:
                raise ValueError
        except ValueError:
            tabs.select(tracking)
            messagebox.showwarning("复核设置", "直径变化阈值需在 1–200% 之间。", parent=win)
            threshold.focus_set()
            return
        app.auto_review.set(audit.get())
        app.review_change_pct.set(change)
        app.verified_tracking.set(verified.get())
        app.scale_tracking.set(adaptive.get())
        app.local_tracking.set(local.get())
        app.sequence_tracking.set(sequence.get())
        for setting, keys, combo in selections:
            setting.set(keys[combo.current()])
        app.refresh_strategy_label()
        win.destroy()

    bar = ttk.Frame(panel, style="Card.TFrame")
    bar.grid(row=2 * len(methods), column=0, columnspan=2, sticky="w")

    def apply_edge_preset():
        for (_, keys, combo), value in zip(selections, ("edge_circle", "edge_circle", "circle")):
            combo.current(keys.index(value))
            combo.event_generate("<<ComboboxSelected>>")

    ttk.Button(bar, text="纯边缘圆形预设", command=apply_edge_preset).pack(side="left", padx=5)

    def apply_temporal_preset():
        for (_, keys, combo), value in zip(selections, ("hybrid", "profile", "circle")):
            combo.current(keys.index(value))
            combo.event_generate("<<ComboboxSelected>>")
        verified.set(True)

    ttk.Button(bar, text="时序追踪预设", command=apply_temporal_preset).pack(side="left", padx=5)
    ttk.Button(footer, text="保存设置", style="Primary.TButton", command=save).pack(side="right")
    ttk.Button(footer, text="取消", command=win.destroy).pack(side="right", padx=5)
    panel.columnconfigure(1, weight=1)
    win.bind("<Escape>", lambda _: win.destroy())
    win.bind("<Control-Return>", lambda _: save())
    win.tk.call("tk::PlaceWindow", win, "widget", app.root)
    win.grab_set()
    selections[0][2].focus_set()
    return win


def _selection_tab(tabs, kind, report, app, win):
    finding = kind == "candidate"
    names = CANDIDATE_MODES if finding else STRATEGIES
    title = "找球" if finding else "轮廓"
    page = ttk.Frame(tabs, style="Card.TFrame", padding=12)
    tabs.add(page, text=title + "优选依据")
    page.columnconfigure(0, weight=1)
    page.rowconfigure(2, weight=1)
    chosen = report["selected"]
    ttk.Label(
        page, text=f"本视野采用 · {report.get('selected_label') or names[chosen]}", style="Title.TLabel"
    ).grid(row=0, column=0, sticky="w")
    explanation = ttk.Label(page, text=report["reason"], style="Hint.TLabel", justify="left", wraplength=540)
    explanation.grid(row=1, column=0, sticky="ew", pady=(3, 7))
    page.bind("<Configure>", lambda e: explanation.configure(wraplength=max(160, e.width - 30)))
    frame = ttk.Frame(page, style="Card.TFrame")
    frame.grid(row=2, column=0, sticky="nsew")
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    columns = [("method", "方法", 170)]
    if finding:
        columns.append(("candidates", "检出候选", 80))
    columns.extend([("checked", "核查数", 75), ("supported", "边界合格", 85)])
    if finding:
        columns.extend(
            [("suspect", "疑似异常", 80), ("rim_supported", "膜峰支持", 80), ("agreement", "方法间一致", 95)]
        )
    else:
        columns.append(("stable", "复测稳定", 85))
    columns.extend([("score", "评分", 70), ("seconds", "耗时（秒）", 100)])
    tree = ttk.Treeview(
        frame,
        columns=[key for key, _, _ in columns],
        show="headings",
        selectmode="browse",
        height=len(report["modes"]),
    )
    tree.grid(row=0, column=0, sticky="nsew")
    hbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    hbar.grid(row=1, column=0, sticky="ew")
    vbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    vbar.grid(row=0, column=1, sticky="ns")
    tree.configure(xscrollcommand=hbar.set, yscrollcommand=vbar.set)
    for key, label, w in columns:
        tree.heading(key, text=label)
        tree.column(
            key, width=w, minwidth=w, stretch=key == "method", anchor="w" if key == "method" else "center"
        )
    for mode, row in report["modes"].items():
        values = {
            **row,
            "method": names[mode],
            "score": f"{row['score']:.2f}",
            "seconds": f"{row['seconds']:.2f}",
        }
        tree.insert("", "end", iid=mode, values=[values[key] for key, _, _ in columns])
    if tree.exists(chosen):
        tree.selection_set(chosen)
        tree.focus(chosen)
    detail = "核查数为实际参加评分的候选数。" if finding else "复测稳定指轻微改变初始半径后仍能测得相近边界。"
    note = "评分用于比较当前预览帧上的方案。" + detail
    ttk.Label(
        page, text=f"{note} 总耗时 {report['total_seconds']:.2f} 秒。", style="Hint.TLabel", wraplength=530
    ).grid(row=3, column=0, sticky="w", pady=(6, 0))

    def use_method():
        selected = tree.selection()
        if selected:
            setting = app.candidate_mode if finding else app.segmentation_strategy
            setting.set(selected[0])
            app.refresh_strategy_label()
            win.destroy()
            app.preview()

    use = ttk.Button(
        page,
        text="手动采用所选方法并预览",
        command=use_method,
        state="normal" if tree.selection() else "disabled",
    )
    use.grid(row=4, column=0, sticky="e", pady=(7, 0))
    tree.bind(
        "<<TreeviewSelect>>", lambda _: use.configure(state="normal" if tree.selection() else "disabled")
    )


def show_comparison(app, result):
    views = dict(result["views"])
    choices = {"area:" + key: "面积 · " + AREA_BOUNDARIES[key] for key in result.get("area_views", {})}
    choices.update({key: "定位 · " + label for key, label in STRATEGIES.items() if key in views})
    views.update({"area:" + key: view for key, view in result.get("area_views", {}).items()})
    keys = list(choices)
    selected = result["selected"]
    if result.get("area_boundary", "follow") != "follow":
        selected = "area:" + result["area_boundary"]
    if selected not in choices:
        selected = next((key for key in keys if choices[key] == selected), keys[0])
    alternate = "area:disk" if selected in ("rim", "area:rim") else "area:rim"
    other = alternate if alternate in choices else next((key for key in keys if key != selected), selected)
    win = tk.Toplevel(app.root)
    win.title("同帧轮廓比较")
    win.transient(app.root)
    width = min(1200, int(win.winfo_screenwidth() * 0.92))
    height = min(790, int(win.winfo_screenheight() * 0.82))
    win.geometry(f"{width}x{height}")
    win.minsize(min(620, width), min(440, height))
    reports = result.get("selection_report") or {}
    if any(reports.get(k) for k in ("candidate", "outline")):
        tabs = ttk.Notebook(win)
        tabs.pack(fill="both", expand=True)
        panel = ttk.Frame(tabs, style="Card.TFrame", padding=12)
        tabs.add(panel, text="原图轮廓对照")
        for kind in ("candidate", "outline"):
            if reports.get(kind):
                _selection_tab(tabs, kind, reports[kind], app, win)
        tabs.enable_traversal()
    else:
        panel = ttk.Frame(win, style="Card.TFrame", padding=12)
        panel.pack(fill="both", expand=True)
    panel.columnconfigure((0, 1), weight=1, uniform="panels")
    panel.rowconfigure(2, weight=1)

    header = ttk.Frame(panel, style="Card.TFrame")
    header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
    cohort_label = "本帧参与分析" if app.cohort_mode() == "all_frames" else "入组"
    info = (
        f"{result['field']} · 第 {result['frame']} 帧　"
        f"候选 {result['candidate_count']} 个 · {cohort_label} {result['enrolled']} 个"
    )
    ttk.Label(header, text=info, style="Title.TLabel").pack(anchor="w")
    candidate = CANDIDATE_MODES.get(result["candidate_mode"], result["candidate_mode"])
    center_method = CENTER_METHODS.get(result["center_method"], result["center_method"])
    methods = ttk.Frame(header, style="Card.TFrame")
    methods.pack(fill="x")
    candidate_label = "自动找球" if reports.get("candidate") else "候选检测"
    ttk.Label(
        methods, text=f"{candidate_label} · {candidate}　圆心方法 · {center_method}", style="Hint.TLabel"
    ).pack(side="left")

    def change_candidate():
        win.destroy()
        app.strategy_boxes["candidate_mode"].focus_set()

    ttk.Button(methods, text="返回更换找球策略", command=change_candidate).pack(side="left", padx=(10, 0))

    if any(reports.values()):
        elapsed = sum(report["total_seconds"] for report in reports.values() if report)
        outline = f"自动定位轮廓 · {STRATEGIES[result['selected']]}　" if reports.get("outline") else ""
        ttk.Label(header, text=f"{outline}当前预览帧优选耗时 {elapsed:.2f} 秒", style="Hint.TLabel").pack(
            anchor="w"
        )
    ttk.Label(
        header,
        text="青色 · 原图轮廓　　橙色 · 待复核　　黄色十字 · 所选中心　　紫色 · 统计用拟合圆",
        style="Hint.TLabel",
    ).pack(anchor="w")

    bar = ttk.Frame(panel, style="Card.TFrame")
    zoom_box = ttk.Combobox(bar, state="readonly", values=["全图", "2×", "4×", "8×"], width=5)
    zoom_box.current(0)
    focus = (0.5, 0.5)
    combos = []
    canvases = []
    image_items = []
    photos = [None, None]
    transforms = [None, None]
    summaries = []

    def render(i):
        canvas = canvases[i]
        view = views[keys[combos[i].current()]]
        summaries[i].configure(text=f"边界通过检查 {view['sizes']} 个 · 测得圆心 {view['centers']} 个")
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if min(w, h) < 2:
            return
        image = view["image"]
        src_w, src_h = image.size
        zoom = (1, 2, 4, 8)[zoom_box.current()]
        cw, ch = src_w / zoom, src_h / zoom
        x = min(max(0.0, focus[0] * src_w - cw / 2), src_w - cw)
        y = min(max(0.0, focus[1] * src_h - ch / 2), src_h - ch)
        scale = min(w / cw, h / ch)
        dw, dh = max(1, round(cw * scale)), max(1, round(ch * scale))
        left, top = (w - dw) // 2, (h - dh) // 2
        part = image.resize((dw, dh), resample=Image.Resampling.BILINEAR, box=(x, y, x + cw, y + ch))
        photos[i] = ImageTk.PhotoImage(part, master=win)
        canvas.itemconfigure(image_items[i], image=photos[i])
        canvas.coords(image_items[i], left, top)
        transforms[i] = (left, top, dw, dh, x / src_w, y / src_h, cw / src_w, ch / src_h)

    def render_both(event=None):
        render(0)
        render(1)

    def locate(event, i):
        nonlocal focus
        transform = transforms[i]
        if transform is None:
            return
        left, top, dw, dh, x, y, cw, ch = transform
        u, v = (event.x - left) / dw, (event.y - top) / dh
        if 0 <= u <= 1 and 0 <= v <= 1:
            focus = (x + u * cw, y + v * ch)
            if zoom_box.current() == 0:
                zoom_box.current(1)
            render_both()

    for i, (label, method) in enumerate([("左图轮廓", selected), ("右图轮廓", other)]):
        toolbar = ttk.Frame(panel, style="Card.TFrame")
        toolbar.grid(row=1, column=i, sticky="ew", padx=3, pady=(0, 4))
        ttk.Label(toolbar, text=label, style="Card.TLabel").pack(side="left", padx=(0, 6))
        combo = _selector(toolbar, choices, method)
        combo.pack(side="left", fill="x", expand=True)
        combo.bind("<<ComboboxSelected>>", lambda _, i=i: render(i))
        combos.append(combo)
        canvas = tk.Canvas(
            panel, background="#12191d", highlightthickness=0, width=250, height=180, cursor="crosshair"
        )
        canvas.grid(row=2, column=i, sticky="nsew", padx=3)
        canvases.append(canvas)
        image_items.append(canvas.create_image(0, 0, anchor="nw"))
        canvas.bind("<Button-1>", lambda event, i=i: locate(event, i))
        canvas.bind("<Configure>", lambda _, i=i: render(i))
        summary = ttk.Label(panel, style="Card.TLabel")
        summary.grid(row=3, column=i, sticky="w", padx=3, pady=4)
        summaries.append(summary)

    def use_left():
        target = keys[combos[0].current()]
        if target.startswith("area:"):
            app.area_boundary.set(target.split(":", 1)[1])
        else:
            app.segmentation_strategy.set(target)
        app.refresh_strategy_label()
        win.destroy()

    bar.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
    ttk.Label(bar, text="同步缩放", style="Card.TLabel").pack(side="left", padx=(0, 6))
    zoom_box.pack(side="left")
    zoom_box.bind("<<ComboboxSelected>>", render_both)
    ttk.Label(bar, text="点击任一图像可同时定位两侧", style="Hint.TLabel").pack(side="left", padx=8)
    ttk.Button(bar, text="采用左图设置", style="Primary.TButton", command=use_left).pack(
        side="right", padx=(5, 0)
    )
    ttk.Button(bar, text="关闭", command=win.destroy).pack(side="right")
    win.bind("<Escape>", lambda _: win.destroy())
    win.grab_set()
    return win
