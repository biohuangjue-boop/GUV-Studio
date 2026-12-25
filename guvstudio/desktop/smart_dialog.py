"""Collect final equivalent diameter limits in the units of each input dataset."""

import tkinter as tk
from collections import Counter
from tkinter import ttk

from guvstudio.desktop.clear_strictness_ui import StrictnessPicker
from guvstudio.desktop.review_compare_ui import PROFILE_LABELS
from guvstudio.imaging.sources import spatial_unit
from guvstudio.selection.diameter_preview import validate_range


def ask_ranges(parent, sources):
    units = Counter(spatial_unit(source) for source in sources)
    window = tk.Toplevel(parent)
    window.title("按尺寸批量分析")
    window.transient(parent)
    panel = ttk.Frame(window, padding=16)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text="正式统计等效直径范围", font=("Microsoft YaHei UI", 13, "bold")).grid(
        row=0, column=0, columnspan=3, sticky="w"
    )
    ttk.Label(panel, text="留空或填 0 表示该端不限。相同单位的数据共用一组范围。").grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(4, 12)
    )
    for column, title in enumerate(("数据单位", "最小直径", "最大直径")):
        ttk.Label(panel, text=title).grid(row=2, column=column, sticky="w", padx=(0, 15))
    inputs = {}
    for index, (unit, count) in enumerate(units.items(), start=3):
        ttk.Label(panel, text=f"{unit} · {count} 个数据源").grid(
            row=index, column=0, sticky="w", padx=(0, 18)
        )
        entries = []
        for column in (1, 2):
            entry = ttk.Entry(panel, width=12)
            entry.grid(row=index, column=column, sticky="w", padx=(0, 10), pady=4)
            entries.append(entry)
        inputs[unit] = entries
    row = 3 + len(inputs)
    clear_only = tk.BooleanVar(window, True)
    clear_row = ttk.Frame(panel)
    clear_row.grid(row=row, column=0, columnspan=3, sticky="w", pady=(8, 2))
    strictness = StrictnessPicker(clear_row)
    ttk.Checkbutton(
        clear_row,
        text="只统计清晰近圆的单球",
        variable=clear_only,
        command=lambda: strictness.enable(clear_only.get()),
    ).pack(side="left")
    strictness.pack(side="left", padx=(12, 0))
    profile = ttk.Combobox(panel, state="readonly", values=tuple(PROFILE_LABELS.values()), width=17)
    profile.current(0)
    ttk.Label(panel, text="追踪方式").grid(row=row + 1, column=0, sticky="w")
    profile.grid(row=row + 1, column=1, columnspan=2, sticky="ew", pady=(4, 2))
    compare = tk.BooleanVar(window, False)
    ttk.Checkbutton(panel, text="另外生成多方案对比包（较慢）", variable=compare).grid(
        row=row + 2, column=0, columnspan=3, sticky="w", pady=(5, 1)
    )
    ttk.Label(panel, text="会额外计算多组检测与追踪方案，完成后可离线逐帧比较。").grid(
        row=row + 3, column=0, columnspan=3, sticky="w"
    )
    ttk.Label(
        panel,
        text="保留所选 Z 层和主定量通道，逐视野选择定位通道。\n测量可配准通道的荧光，按所选大小逐帧统计。",
        justify="left",
    ).grid(row=row + 4, column=0, columnspan=3, sticky="w", pady=(7, 2))
    error = tk.StringVar(window)
    ttk.Label(panel, textvariable=error, foreground="#a33627", wraplength=420).grid(
        row=row + 5, column=0, columnspan=3, sticky="w"
    )
    actions = ttk.Frame(panel)
    actions.grid(row=row + 6, column=0, columnspan=3, sticky="e", pady=(8, 0))
    result = None

    def accept(*_):
        nonlocal result
        ranges = {}
        for unit, (lower, upper) in inputs.items():
            try:
                low, high = float(lower.get().strip() or 0), float(upper.get().strip() or 0)
            except ValueError:
                error.set(f"{unit} 的直径请输入数字，或留空")
                return
            try:
                ranges[unit] = validate_range(low, high)
            except ValueError as exc:
                error.set(f"{unit} · {exc}")
                return
        result = (
            ranges,
            clear_only.get(),
            strictness.get(),
            tuple(PROFILE_LABELS)[profile.current()],
            compare.get(),
        )
        window.destroy()

    ttk.Button(actions, text="取消", command=window.destroy).pack(side="left", padx=5)
    ttk.Button(actions, text="开始批量分析", style="Primary.TButton", command=accept).pack(side="left")
    window.bind("<Escape>", lambda _: window.destroy())
    window.bind("<Return>", accept)
    window.update_idletasks()
    delta_x = max(0, (parent.winfo_width() - window.winfo_width()) // 2)
    delta_y = max(0, (parent.winfo_height() - window.winfo_height()) // 2)
    window.geometry(f"+{max(0, parent.winfo_rootx() + delta_x)}+{max(0, parent.winfo_rooty() + delta_y)}")
    window.grab_set()
    next(iter(inputs.values()))[0].focus_set()
    window.wait_window()
    return result
