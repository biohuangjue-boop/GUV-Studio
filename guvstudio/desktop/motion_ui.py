"""Optional motion features shared by the main panel and the settings draft."""

import tkinter as tk
from tkinter import ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.help_text import hint

OPTIONS = {
    "drift_tracking": (
        "漂移追踪",
        "视野或单球持续移动时使用，至少需要 4 帧。\n估计整体漂移和单球运动，双向核对后再接回。编号和单球统计可能变化，缺测帧留空。",
    ),
    "split_detection": (
        "分裂检测",
        "在全视野查找疑似一分为二的轨迹。\n需至少 3 帧单轮廓和连续 3 帧双轮廓实测。有膜通道原图时核对持续间隙。候选需复核，不能据此确认膜已断开。",
    ),
}


class MotionOptions(ttk.Frame):
    """Write only enabled flags so previously saved recipes keep their meaning."""

    def __init__(self, parent, strategy, *, changed=None, card=False):
        super().__init__(parent, **({"style": "Card.TFrame"} if card else {}))
        self.variables = {}
        self.buttons = {}
        for key, (label, tip) in OPTIONS.items():
            var = self.variables[key] = tk.BooleanVar(self, strategy.get(key, False))
            box = self.buttons[key] = ui.Checkbutton(self, text=label, variable=var, command=changed)
            box.pack(side="left", padx=(0, 12))
            hint(box, tip)

    def restore(self, strategy):
        for key, var in self.variables.items():
            var.set(strategy.get(key, False))

    def write_to(self, strategy):
        for key, var in self.variables.items():
            if var.get():
                strategy[key] = True
            else:
                strategy.pop(key, None)

    def notice(self, scope, trial_count=None):
        """Surface evidence limits without changing the user's time window."""
        drift = self.variables["drift_tracking"].get()
        split = self.variables["split_detection"].get()
        if drift and scope == "forward":
            return "从指定帧重新追踪只沿用起始编号，不接回漂移断轨。"
        try:
            n = int(trial_count)
        except (TypeError, ValueError):
            return ""
        if drift and n < 4:
            if split:
                return "试跑时，漂移接回至少需 4 帧，分裂检测至少需 6 帧。"
            return "漂移接回至少需 4 帧，可增加试跑帧数或运行全段。"
        if split and n < 6:
            return "分裂检测至少需 6 帧，可增加试跑帧数或运行全段。"
        return ""
