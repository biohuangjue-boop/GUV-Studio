"""Wheel routing on the record form without loading any user records."""
import sys
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guvstudio.desktop.layout import ScrollCard


@unittest.skipUnless(sys.platform in ("darwin", "win32"), "desktop")
class ProtocolScroll(unittest.TestCase):
    def test_wheel_routing(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry("410x180")
        card = ScrollCard(root, hide_scrollbar=True)
        card.pack(fill="both", expand=True)
        entry = ttk.Entry(card.body)
        entry.pack()
        combo = ttk.Combobox(card.body, values=["A", "B"], state="readonly")
        combo.current(0)
        combo.pack()
        label = ttk.Label(card.body, text="test")
        label.pack()
        ttk.Frame(card.body, height=1200).pack()
        card.protect_values()
        card.protect_values()
        root.update()
        self.assertFalse(card.scroll.winfo_ismapped())
        card._system = "win32"
        for target in (entry, combo, label, card.body, card.view):
            card.view.yview_moveto(0)
            target.event_generate("<MouseWheel>", delta=-120)
            self.assertEqual(card.view.canvasy(0), 48)
            target.event_generate("<MouseWheel>", delta=120)
            self.assertEqual(card.view.canvasy(0), 0)
        for _ in range(5):
            combo.event_generate("<MouseWheel>", delta=-1)
        self.assertEqual(card.view.canvasy(0), 2)
        card._system = "aqua"
        entry.event_generate("<MouseWheel>", delta=-1)
        self.assertEqual(card.view.canvasy(0), 14)
        if card.tk.call("info", "commands", "::tk::PreciseScrollDeltas"):
            combo.event_generate("<TouchpadScroll>", delta=-9)
            self.assertEqual(card.view.canvasy(0), 23)
            combo.event_generate("<TouchpadScroll>", delta=9)
            self.assertEqual(card.view.canvasy(0), 14)
        self.assertEqual(combo.get(), "A")
