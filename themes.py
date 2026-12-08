import tkinter as tk

class ThemeSelectorUI:
    """Scalable, touch-friendly color-coded theme launcher shown before OBD init."""

    def __init__(self, root, themes):
        self.root = root
        self.themes = themes
        self.selected_module = None
        self.width = 480
        self.height = 320
        self.tile_regions = []

        self.root.title("Select Dashboard Theme")
        self.root.configure(bg="#090b10")
        self.root.geometry("480x320")
        self.root.minsize(480, 320)

        self.root.bind("<Escape>", lambda e: self.cancel())
        self.root.protocol("WM_DELETE_WINDOW", self.cancel)

        for idx in range(min(9, len(self.themes))):
            self.root.bind(str(idx + 1), lambda e, i=idx: self._choose(i))

        self.canvas = tk.Canvas(root, bg="#090b10", highlightthickness=0, bd=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Button-1>", self._on_click)

        self.root.after(400, self._enter_fullscreen)
        self.draw()

    def _enter_fullscreen(self):
        try:
            self.root.wm_attributes("-fullscreen", "true")
        except tk.TclError:
            pass

    def _on_resize(self, event):
        new_w = max(480, event.width)
        new_h = max(320, event.height)
        if new_w != self.width or new_h != self.height:
            self.width = new_w
            self.height = new_h
            self.draw()

    def _on_click(self, event):
        for idx, (x1, y1, x2, y2) in enumerate(self.tile_regions):
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                self._choose(idx)
                return

    def _choose(self, idx):
        self.selected_module = self.themes[idx]["module"]
        self.root.destroy()

    def cancel(self):
        self.selected_module = None
        self.root.destroy()

    def _create_rounded_rect(self, x1, y1, x2, y2, r, **kwargs):
        r = max(2, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return self.canvas.create_polygon(pts, smooth=True, **kwargs)

    def draw(self):
        self.canvas.delete("all")
        self.tile_regions = []

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)
        pad = max(10, int(12 * s))
        gap = max(7, int(8 * s))

        # Header
        hdr_y = pad + int(8 * s)
        self.canvas.create_text(
            pad, hdr_y,
            text="SELECT OBD-II THEME",
            anchor="w",
            fill="#f8fafc",
            font=("DejaVu Sans", max(10, int(12 * s)), "bold"),
        )
        self.canvas.create_text(
            w - pad, hdr_y,
            text="TAP OR PRESS 1-7  |  ESC QUIT",
            anchor="e",
            fill="#64748b",
            font=("DejaVu Sans", max(6, int(7 * s)), "bold"),
        )

        # Responsive 2-column grid (4 rows, 7th theme spans or centers cleanly)
        top_y = hdr_y + int(18 * s)
        grid_h = h - top_y - pad
        cols = 2
        rows = (len(self.themes) + 1) // 2
        tile_w = (w - 2 * pad - gap * (cols - 1)) / cols
        tile_h = (grid_h - gap * (rows - 1)) / rows

        for i, theme in enumerate(self.themes):
            r_idx = i // cols
            c_idx = i % cols

            # Center the last odd tile across full width
            if i == len(self.themes) - 1 and len(self.themes) % 2 == 1:
                x1 = pad
                cur_w = w - 2 * pad
            else:
                x1 = pad + c_idx * (tile_w + gap)
                cur_w = tile_w

            y1 = top_y + r_idx * (tile_h + gap)
            x2 = x1 + cur_w
            y2 = y1 + tile_h
            self.tile_regions.append((x1, y1, x2, y2))

            # Color-coded theme card
            self._create_rounded_rect(
                x1, y1, x2, y2,
                r=int(10 * s),
                fill=theme["bg"],
                outline=theme["accent"],
                width=max(2, int(2 * s)),
            )

            # Left vertical color accent bar
            bar_w = max(4, int(5 * s))
            self.canvas.create_rectangle(
                x1 + int(8 * s), y1 + int(8 * s),
                x1 + int(8 * s) + bar_w, y2 - int(8 * s),
                fill=theme["accent"], outline="",
            )

            # Theme index + Title + Subtitle
            tx = x1 + int(20 * s)
            self.canvas.create_text(
                tx, y1 + tile_h * 0.36,
                text=f"{i + 1}. {theme['name']}",
                anchor="w",
                fill=theme["text"],
                font=("DejaVu Sans", max(9, int(10 * s)), "bold"),
            )
            self.canvas.create_text(
                tx, y1 + tile_h * 0.68,
                text=theme["subtitle"],
                anchor="w",
                fill=theme["accent"],
                font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
            )

            # Right-side 3-color palette swatches
            dot_r = max(4, int(5 * s))
            dot_gap = int(14 * s)
            start_dx = x2 - int(14 * s) - (len(theme["swatches"]) - 1) * dot_gap
            cy_dot = y1 + tile_h / 2
            for s_idx, sw_col in enumerate(theme["swatches"]):
                dx = start_dx + s_idx * dot_gap
                self.canvas.create_oval(
                    dx - dot_r, cy_dot - dot_r, dx + dot_r, cy_dot + dot_r,
                    fill=sw_col, outline=theme["text"], width=1,
                )