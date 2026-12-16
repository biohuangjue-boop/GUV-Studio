"""Short, focusable help for the desktop controls."""

import tkinter as tk


def hint(widget, message):
    pending = popup = None

    def dismiss(event=None):
        nonlocal pending, popup
        if pending is not None:
            widget.after_cancel(pending)
            pending = None
        if popup is not None:
            popup.destroy()
            popup = None

    def display():
        nonlocal pending, popup
        pending = None
        text = message() if callable(message) else message
        if not text or not widget.winfo_viewable():
            return
        popup = tk.Toplevel(widget)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        tk.Label(
            popup,
            text=text,
            bg="#112D34",
            fg="white",
            justify="left",
            wraplength=325,
            font=("Microsoft YaHei UI", 10),
            padx=12,
            pady=8,
        ).pack()
        popup.update_idletasks()
        x = min(widget.winfo_rootx(), widget.winfo_screenwidth() - popup.winfo_reqwidth() - 12)
        y = widget.winfo_rooty() + widget.winfo_height() + 5
        if y + popup.winfo_reqheight() > widget.winfo_screenheight():
            y = widget.winfo_rooty() - popup.winfo_reqheight() - 5
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.deiconify()

    def schedule(event):
        nonlocal pending
        dismiss()
        pending = widget.after(460, display)

    for event in ("<Enter>", "<FocusIn>"):
        widget.bind(event, schedule, add="+")
    for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<KeyPress>", "<Unmap>", "<Destroy>"):
        widget.bind(event, dismiss, add="+")


def heading(parent, title, text):
    label = tk.Label(
        parent,
        text=title + "  ⓘ",
        bg="white",
        fg="#205860",
        cursor="question_arrow",
        font=("Microsoft YaHei UI", 10, "bold"),
        takefocus=True,
        anchor="w",
        highlightthickness=1,
        highlightbackground="white",
        highlightcolor="#00817E",
    )
    label.pack(anchor="w", pady=(12, 2))
    hint(label, text)
