"""Reusable native layout pieces for the dataset and settings panes."""

import tkinter as tk
from tkinter import ttk


def styles(root):
    theme = ttk.Style(root)
    theme.configure(
        "Header.TButton",
        background="#21464D",
        foreground="#F3FCFC",
        padding=(12, 7),
        borderwidth=0,
        font=("Microsoft YaHei UI", 10),
    )
    theme.map("Header.TButton", background=[("active", "#31616A")], foreground=[("disabled", "#7C999D")])
    theme.configure(
        "Badge.TLabel",
        background="#DEF4EE",
        foreground="#006D63",
        padding=(9, 4),
        font=("Microsoft YaHei UI", 9, "bold"),
    )
    theme.configure(
        "Action.TButton",
        background="#EDFAF7",
        foreground="#006C72",
        padding=(8, 6),
        font=("Microsoft YaHei UI", 10, "bold"),
    )
    theme.map("Action.TButton", background=[("active", "#D8F1ED")])
    theme.configure(
        "Line.TLabel", background="white", foreground="#176E70", font=("Microsoft YaHei UI", 9, "bold")
    )
    theme.configure(
        "Caption.TLabel", background="white", foreground="#213E43", font=("Microsoft YaHei UI", 10, "bold")
    )
    theme.configure(
        "Slim.Horizontal.TProgressbar",
        thickness=5,
        background="#00897D",
        borderwidth=0,
        troughcolor="#E0EDEB",
    )


def logo(parent):
    symbol = tk.Canvas(parent, width=36, height=36, bg="#112D34", highlightthickness=0)
    symbol.create_oval(3, 7, 30, 34, outline="#77E4CD", width=2)
    symbol.create_oval(22, 2, 33, 13, fill="#112D34", outline="#F4FFFB", width=2)
    symbol.create_oval(11, 15, 18, 22, fill="#4AAEAD", outline="")
    symbol.pack(side="left", padx=(0, 9))


class ScrollCard(ttk.Frame):
    """Keep the preview in place when expanding or scrolling a long settings pane."""

    def __init__(self, parent, *, padding=14, hide_scrollbar=False):
        super().__init__(parent, style="Card.TFrame")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.view = tk.Canvas(self, width=1, height=1, highlightthickness=0, bg="white", yscrollincrement=16)
        self.scroll = ttk.Scrollbar(self, orient="vertical", command=self.view.yview)
        self.view.grid(row=0, column=0, sticky="nsew")
        self._pixel_scroll = hide_scrollbar
        if hide_scrollbar:
            self.view.configure(yscrollincrement=1)
            self._system = self.tk.call("tk", "windowingsystem")
            self._remainder = 0.0
            self.bind("<MouseWheel>", self._pixel_wheel)
            if self.tk.call("info", "commands", "::tk::PreciseScrollDeltas"):
                self.bind("<TouchpadScroll>", self._touchpad)
        else:
            self.scroll.grid(row=0, column=1, sticky="ns")
            self.view.configure(yscrollcommand=self._scroll)
        self.body = ttk.Frame(self.view, style="Card.TFrame", padding=padding)
        self.window = self.view.create_window(0, 0, anchor="nw", window=self.body)
        self._layout_job = None
        self._reveal_target = None
        self.view.bind("<Configure>", self._layout)
        self.body.bind("<Configure>", self._layout)
        top = self.winfo_toplevel()
        self._bindings = [("<FocusIn>", top.bind("<FocusIn>", self._focus, add="+"))]
        if not hide_scrollbar:
            self._bindings.append(("<MouseWheel>", top.bind("<MouseWheel>", self._wheel, add="+")))
        else:
            self.protect_values(self)

    def schedule_layout(self, *, reveal=None):
        """Coalesce a burst of settings writes into one idle callback."""
        if reveal is not None:
            self._reveal_target = reveal
        if self._layout_job is None:
            self._layout_job = self.after_idle(self._apply_layout)

    def _apply_layout(self):
        self._layout_job = None
        target, self._reveal_target = self._reveal_target, None
        self._layout()
        if target is not None and target.winfo_exists():
            self.reveal(target)

    def destroy(self):
        for event, ident in self._bindings:
            self.winfo_toplevel().unbind(event, ident)
        self._bindings.clear()
        if self._layout_job is not None:
            self.after_cancel(self._layout_job)
            self._layout_job = None
        super().destroy()

    def _scroll(self, start, end):
        self.scroll.set(start, end)
        if float(start) <= 0 and float(end) >= 1:
            self.scroll.grid_remove()
        else:
            self.scroll.grid()

    def _layout(self, *_):
        width = self.view.winfo_width()
        height = max(self.view.winfo_height(), self.body.winfo_reqheight())
        self.view.itemconfigure(self.window, width=width, height=height)
        self.view.configure(scrollregion=(0, 0, width, height))

    def _pixel_wheel(self, event):
        # Windows reports 120 per detent; precision wheels may send smaller deltas.
        scale = 12 if self._system == "aqua" else 48 / 120
        amount = self._remainder - event.delta * scale
        pixels = int(amount)
        self._remainder = amount - pixels
        if pixels:
            self.view.yview_scroll(pixels, "units")
        return "break"

    def _touchpad(self, event):
        # Tk 9 packs horizontal and vertical pixel deltas into %D.
        _, dy = self.tk.splitlist(self.tk.call("::tk::PreciseScrollDeltas", event.delta))
        if int(dy):
            self.view.yview_scroll(-int(dy), "units")
        return "break"

    def _wheel(self, event):
        if not str(event.widget).startswith(str(self.view)):
            return
        if isinstance(event.widget, (ttk.Treeview, ttk.Combobox, ttk.Spinbox, tk.Scale)):
            return
        self._scroll_form(event)

    def _scroll_form(self, event):
        if event.delta:
            steps = max(1, round(abs(event.delta) / 40))
            self.view.yview_scroll(steps if event.delta < 0 else -steps, "units")
        return "break"

    def protect_values(self, container=None):
        """Rolling down the settings form must not change the active experiment."""
        for child in (container or self.body).winfo_children():
            if self._pixel_scroll:
                # Route wheel events before Tk's class bindings can change a selection.
                if str(self) not in child.bindtags():
                    child.bindtags((str(self), *child.bindtags()))
                self.protect_values(child)
            elif isinstance(child, (ttk.Combobox, ttk.Spinbox, tk.Scale)):
                child.bind("<MouseWheel>", self._scroll_form, add="+")
            else:
                self.protect_values(child)

    def _focus(self, event):
        if str(event.widget).startswith(str(self.body) + "."):
            self.reveal(event.widget)

    def reveal(self, widget):
        if not widget.winfo_ismapped():
            return
        top = widget.winfo_rooty() - self.view.winfo_rooty()
        bottom = top + widget.winfo_height()
        if top < 0 or bottom > self.view.winfo_height():
            distance = top - 12 if top < 0 else bottom - self.view.winfo_height() + 12
            self.view.yview_scroll(distance if self._pixel_scroll else round(distance / 16), "units")
