"""Local, DPI-aware line icons. The native text and keyboard commands stay intact."""

from PIL import Image, ImageDraw, ImageTk


def _draw(name, size, color):
    scale = size / 24
    icon = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(icon)
    width = max(1, round(scale * (1.6 if name == "import" else 2)))

    def path(*points):
        draw.line([(round(x * scale), round(y * scale)) for x, y in points],
                  fill=color, width=width, joint="curve")

    def ellipse(x1, y1, x2, y2):
        draw.ellipse(tuple(round(a * scale) for a in (x1, y1, x2, y2)), outline=color, width=width)

    if name == "folder":
        path((2, 19), (2, 5), (9, 5), (11, 7), (20, 7), (20, 9))
        path((2, 19), (5, 10), (22, 10), (19, 19), (2, 19))
    elif name == "library":
        for y in (6, 12, 18):
            if y == 6:
                ellipse(3, 2, 21, 10)
                continue
            draw.arc(tuple(round(a*scale) for a in (3, y-4, 21, y+4)), 0, 180, fill=color, width=width)
        path((4, 6), (4, 18))
        path((20, 6), (20, 18))
    elif name == "book":
        path((12, 6), (8, 4), (2, 4), (2, 18), (8, 18), (12, 20),
             (16, 18), (22, 18), (22, 4), (16, 4), (12, 6), (12, 20))
    elif name == "language":
        ellipse(2, 2, 22, 22)
        ellipse(8, 2, 16, 22)
        path((3, 12), (21, 12))
    elif name == "file":
        path((16, 21), (4, 21), (4, 3), (14, 3), (19, 8), (19, 11))
        path((13, 3), (13, 9), (19, 9))
        path((17, 12), (17, 21))
        path((12, 16), (22, 16))
    elif name == "sequence":
        path((2, 8), (12, 3), (22, 8), (12, 13), (2, 8))
        for y in (12, 16):
            path((2, y), (12, y+5), (22, y))
    elif name == "import":
        path((12, 2), (12, 14))
        path((7.5, 9.5), (12, 14), (16.5, 9.5))
        path((3, 13), (3, 19), (4, 20), (20, 20), (21, 19), (21, 13))
    elif name == "next":
        path((3, 12), (21, 12))
        path((14, 5), (21, 12), (14, 19))
    elif name == "sliders":
        for y, center in ((5, 8), (12, 16), (19, 8)):
            path((2, y), (center-3, y))
            path((center+3, y), (22, y))
            ellipse(center-3, y-3, center+3, y+3)
    else:
        raise KeyError(name)
    return icon


def attach(widget, name, color="#116062", *, points=12, above=False):
    pixels = max(14, round(widget.winfo_fpixels(f"{points}p")))
    pad = 0 if above else max(4, pixels // 3)
    image = _draw(name, pixels * 4, color).resize((pixels, pixels), Image.Resampling.LANCZOS)
    padded = Image.new("RGBA", (pixels + pad, pixels + (14 if above else 0)))
    padded.paste(image)
    widget._guv_icon = ImageTk.PhotoImage(padded, master=widget)
    widget.configure(image=widget._guv_icon, compound="top" if above else "left")


def decorate(panel):
    for button, name in (
        (panel.saved_button, "folder"),
        (panel.library_button, "library"),
        (panel.manual_button, "book"),
    ):
        attach(button, name, "#d8f4f0")
    attach(panel.language_button, "language")
    attach(panel.add_button, "file")
    attach(panel.folder_button, "folder")
    attach(panel.group_button, "sequence")
    attach(panel.advanced_button, "sliders")
    attach(panel.run_button, "next", "#ffffff")
    attach(panel.drop_target, "import", "#077a73", points=31, above=True)
