"""Desktop selector shared by analysis and review."""

from tkinter import ttk

from guvstudio.desktop import widgets as ui
from guvstudio.selection.clear_rules import LABELS


class StrictnessPicker(ttk.Frame):
    levels = tuple(LABELS)

    def __init__(self, parent, on_change=None, *, card=False, show_label=True):
        super().__init__(parent, style="Card.TFrame" if card else "TFrame")
        if show_label:
            ui.Label(self, text="清晰单球严格度", style="Card.TLabel" if card else "TLabel").pack(
                side="left"
            )
        self.box = ui.Choice(self, state="readonly", width=9, values=tuple(LABELS.values()))
        self.box.pack(side="left", padx=(8, 0))
        self.set("standard")
        if on_change:
            self.box.bind("<<ComboboxSelected>>", on_change)

    def get(self):
        return self.levels[self.box.current()]

    def set(self, level):
        self.box.current(self.levels.index(level))

    def enable(self, enabled):
        self.box.configure(state="readonly" if enabled else "disabled")
