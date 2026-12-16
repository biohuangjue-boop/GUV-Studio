"""Persistent Tk overlay items. A filter update changes colors, never geometry."""


class FrameOverlay:
    def __init__(self, canvas):
        self.canvas = canvas
        self.key = None
        self.items = []
        self.visible = True

    def visibility(self, value):
        self.visible = value
        self.canvas.itemconfigure("overlay", state="normal" if value else "hidden")

    def clear(self):
        self.key = None
        self.items.clear()
        self.canvas.delete("all")

    def prepare(self, key, photo, x0, y0, scale, ratio, frame):
        if self.key == key:
            return
        self.clear()
        self.key = key
        self.canvas.create_image(x0, y0, image=photo, anchor="nw")
        self.style = dict(tags="overlay", state="normal" if self.visible else "hidden")
        self.x0, self.y0, self.scale = x0, y0, scale
        for x, y, right, bottom in frame.get("contactRegions", ()):
            f = ratio * scale
            self.canvas.create_rectangle(
                x0 + x * f,
                y0 + y * f,
                x0 + right * f,
                y0 + bottom * f,
                outline="#daaeff",
                dash=(5, 3),
                width=2,
                **self.style,
            )
            self.canvas.create_text(
                x0 + x * f, y0 + y * f, anchor="sw", text="疑似黏连", fill="#daaeff", **self.style
            )

    def paint(self, index, x, y, radius, circle, poly, color, active):
        if index < len(self.items):
            item, prior = self.items[index]
            if prior != color:
                self.canvas.itemconfigure(item, outline=color, width=3 if active else 1)
                self.items[index] = item, color
            return
        style = dict(self.style, outline=color, width=3 if active else 1)
        if circle:
            item = self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius, **style)
        elif poly and len(poly) >= 6:
            points = [(self.x0 if i % 2 == 0 else self.y0) + v * self.scale for i, v in enumerate(poly)]
            item = self.canvas.create_polygon(*points, fill="", **style)
        else:
            item = self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2, **style)
        self.items.append((item, color))
