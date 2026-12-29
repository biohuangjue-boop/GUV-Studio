"""Tk controls with translated captions. Values, indices and callbacks stay language neutral."""

import tkinter as tk
from tkinter import ttk

from guvstudio.desktop.words import tr


def refresh(root):
    """Refresh existing controls in place, including background projects."""
    def visit(widget):
        if hasattr(widget, "retranslate"):
            widget.retranslate()
        for child in widget.winfo_children():
            visit(child)

    visit(root)
    root.event_generate("<<InterfaceLanguageChanged>>", when="tail")


class _Caption:
    _caption = None
    _source = None
    _trace = None

    def __init__(self, master, **kw):
        if isinstance(kw.get("textvariable"), tk.Variable):
            # A second, display-only variable keeps status and draft traces intact.
            self._source = kw["textvariable"]
            self._display = kw["textvariable"] = tk.StringVar(master)
            self._trace = self._source.trace_add("write", self._mirror)
            self._mirror()
        if "text" in kw:
            self._caption = kw["text"]
            kw["text"] = tr(self._caption)
        super().__init__(master, **kw)

    def _mirror(self, *_):
        self._display.set(tr(self._source.get()))

    def configure(self, cnf=None, **kw):
        if "text" in kw:
            self._caption = kw["text"]
            kw["text"] = tr(self._caption)
        return super().configure(cnf, **kw)

    config = configure

    def retranslate(self):
        if self._source is not None:
            self._mirror()
        elif self._caption is not None:
            super().configure(text=tr(self._caption))

    def destroy(self):
        if self._trace:
            self._source.trace_remove("write", self._trace)
            self._trace = None
        super().destroy()


class Label(_Caption, ttk.Label):
    pass


class PlainLabel(_Caption, tk.Label):
    pass


class Button(_Caption, ttk.Button):
    pass


class PlainButton(_Caption, tk.Button):
    pass


class Checkbutton(_Caption, ttk.Checkbutton):
    pass


class Radiobutton(_Caption, ttk.Radiobutton):
    pass


class Menubutton(_Caption, ttk.Menubutton):
    pass


class Choice(ttk.Combobox):
    """Read-only choices backed by stable indices, never a translated StringVar."""

    def __init__(self, master, **kw):
        self.choices = tuple(kw.pop("values", ()))
        super().__init__(master, values=tuple(map(tr, self.choices)), **kw)

    def configure(self, cnf=None, **kw):
        if "values" in kw:
            self.choices = tuple(kw["values"])
            kw["values"] = tuple(map(tr, self.choices))
        return super().configure(cnf, **kw)

    config = configure

    def retranslate(self):
        index = self.current()
        super().configure(values=tuple(map(tr, self.choices)))
        if 0 <= index < len(self.choices):
            self.current(index)

    def set(self, value):
        return super().set(tr(value))


class Table(ttk.Treeview):
    def __init__(self, master, **kw):
        self._captions = {}
        super().__init__(master, **kw)

    def heading(self, column, option=None, **kw):
        if "text" in kw:
            self._captions[column] = kw["text"]
            kw["text"] = tr(kw["text"])
        return super().heading(column, option, **kw)

    def retranslate(self):
        for key, caption in self._captions.items():
            super().heading(key, text=tr(caption))
