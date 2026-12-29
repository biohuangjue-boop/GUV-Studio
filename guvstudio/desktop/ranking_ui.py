"""One bilingual rule picker, shared by the project panel and the settings dialog."""

from tkinter import ttk

from guvstudio.desktop import widgets as ui
from guvstudio.desktop.help_text import hint
from guvstudio.selection import ranking_rule as rules

MODES = tuple(rules.LABELS)
UNITS = {"count": "条", "percent": "%", "score": "分"}
HELP = "每个视野单独排名。\n先按直径、形态和帧数筛选，优选只改变统计名单。"
TIPS = {
    "count": "取综合分最高的 N 条轨迹。数量不足时全部保留。",
    "percent": "按可排名轨迹数计算，向上取整。例如 93 条取前 20%，保留 19 条。",
    "score": "保留综合分达到最低分的所有轨迹。同分一起保留，0 分表示保留全部可排名轨迹。",
}


class RankingInput(ttk.Frame):
    def __init__(self, parent, enabled, variable, *, card=False):
        super().__init__(parent, **({"style": "Card.TFrame"} if card else {}))
        self.enabled = enabled
        self.variable = variable
        self.mode = "count"
        self.saved = {m: str(v) for m, v in rules.DEFAULTS.items()}
        self.choice = ui.Choice(self, values=("数量", "比例", "最低分"), width=8, state="readonly")
        self.choice.current(0)
        self.choice.pack(side="left", fill="x", expand=True)
        self.choice.bind("<<ComboboxSelected>>", self.switch)
        sty = {"style": "Card.TLabel"} if card else {}
        self.prefix = ui.Label(self, text="前", anchor="center", **sty)
        self.prefix.pack(side="left", padx=(6, 4))
        self.entry = ttk.Spinbox(self, textvariable=variable, width=6)
        self.entry.pack(side="left")
        self.unit = ui.Label(self, text="条", **sty)
        self.unit.pack(side="left", padx=(4, 0))
        for w in (self.choice, self.entry, self.prefix, self.unit):
            hint(w, lambda: TIPS[self.mode])
        self.configure_mode()
        self.lock(False)

    def switch(self, _=None):
        new = MODES[self.choice.current()]
        if new == self.mode:
            return
        try:
            rules.from_text(self.mode, self.variable.get())
            self.saved[self.mode] = self.variable.get()
        except ValueError:
            pass
        self.set(new, self.saved[new])

    def configure_mode(self):
        lo, hi, step = rules.RANGES[self.mode]
        self.entry.configure(from_=lo, to=hi, increment=step)
        self.unit.configure(text=UNITS[self.mode])
        self.prefix.configure(text="≥" if self.mode == "score" else "前")

    def set(self, mode, value):
        self.mode = mode
        self.choice.current(MODES.index(mode))
        self.configure_mode()
        self.variable.set(str(value))

    def restore(self, rule):
        mode, value = rules.parts(rule)
        self.set(mode if rule is not None else "count", value if rule is not None else rules.DEFAULTS["count"])

    def get(self):
        return rules.from_text(self.mode, self.variable.get()) if self.enabled.get() else None

    def label(self):
        if not self.enabled.get():
            return "不限数量"
        try:
            return rules.label(self.get())
        except ValueError:
            return "请检查优选数值"

    def lock(self, busy):
        active = self.enabled.get() and not busy
        self.choice.configure(state="readonly" if active else "disabled")
        self.entry.configure(state="normal" if active else "disabled")
