#!/usr/bin/env python3
"""Interactive Tkinter touch calibration target test with box & touch coordinates."""

import random
import sys
import tkinter as tk


class TouchCalibrationApp:
    def __init__(
        self,
        root: tk.Tk,
        width: int = 480,
        height: int = 320,
        box_size: int = 64,
        margin: int = 16,
    ) -> None:
        self.root = root
        self.width = width
        self.height = height
        self.box_size = box_size
        self.margin = margin
        self.hits = 0
        self.current_coords = (0, 0, 0, 0)
        self.advance_timer: str | None = None

        self.root.title("Touch Calibration Test")
        self.root.geometry(f"{self.width}x{self.height}+0+0")
        self.root.configure(bg="#111111")
        self.root.attributes("-fullscreen", True)

        self.canvas = tk.Canvas(
            self.root,
            width=self.width,
            height=self.height,
            bg="#111111",
            highlightthickness=0,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Two compact status lines so Box and Tap coordinates stay clearly visible
        self.box_info_text = self.canvas.create_text(
            10,
            8,
            anchor="nw",
            fill="#93c5fd",
            font=("DejaVu Sans", 10, "bold"),
            text="Box: (0,0)-(0,0)  Center: (0,0)",
        )
        self.touch_info_text = self.canvas.create_text(
            10,
            25,
            anchor="nw",
            fill="#f9fafb",
            font=("DejaVu Sans", 10, "bold"),
            text="Hits: 0  |  Tap: none  |  Delta: n/a",
        )

        # Top-right tap-friendly exit button
        exit_w, exit_h = 64, 28
        ex1, ey1 = self.width - exit_w - 8, 8
        ex2, ey2 = self.width - 8, 8 + exit_h
        self.exit_rect = self.canvas.create_rectangle(
            ex1, ey1, ex2, ey2, fill="#374151", outline="#9ca3af", width=1
        )
        self.exit_label = self.canvas.create_text(
            (ex1 + ex2) / 2,
            (ey1 + ey2) / 2,
            fill="#f9fafb",
            font=("DejaVu Sans", 10, "bold"),
            text="EXIT",
        )

        self.target_rect = self.canvas.create_rectangle(
            0, 0, 1, 1, fill="#ef4444", outline="#ffffff", width=2
        )
        self.target_label = self.canvas.create_text(
            0, 0, fill="#ffffff", font=("DejaVu Sans", 10, "bold"), text=""
        )

        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.root.bind("<Escape>", lambda _e: self.root.destroy())
        self.root.bind("q", lambda _e: self.root.destroy())

        self.place_target()

    def _in_exit_button(self, x: int, y: int) -> bool:
        ex1, ey1, ex2, ey2 = self.canvas.coords(self.exit_rect)
        return ex1 <= x <= ex2 and ey1 <= y <= ey2

    def _update_box_hud(self) -> None:
        x1, y1, x2, y2 = self.current_coords
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        self.canvas.itemconfigure(
            self.box_info_text,
            text=f"Box: ({x1},{y1})-({x2},{y2})  Center: ({cx},{cy})",
        )

    def place_target(self) -> None:
        min_x = self.margin
        max_x = max(min_x + 1, self.width - self.margin - self.box_size)
        # Keep top 46px clear for two-line coordinate HUD and EXIT button
        min_y = max(46, self.margin)
        max_y = max(min_y + 1, self.height - self.margin - self.box_size)

        prev_x1, prev_y1, _, _ = self.current_coords
        x1, y1 = random.randint(min_x, max_x), random.randint(min_y, max_y)

        if abs(x1 - prev_x1) < self.box_size // 2 and abs(y1 - prev_y1) < self.box_size // 2:
            x1 = min_x if x1 > (min_x + max_x) // 2 else max_x
            y1 = min_y if y1 > (min_y + max_y) // 2 else max_y

        x2 = x1 + self.box_size
        y2 = y1 + self.box_size
        self.current_coords = (x1, y1, x2, y2)

        self.canvas.coords(self.target_rect, x1, y1, x2, y2)
        self.canvas.itemconfigure(self.target_rect, fill="#ef4444", outline="#ffffff")
        self.canvas.coords(self.target_label, (x1 + x2) / 2, (y1 + y2) / 2)
        self.canvas.itemconfigure(self.target_label, text="TAP")
        self._update_box_hud()

    def on_press(self, event: tk.Event) -> None:
        x, y = int(event.x), int(event.y)

        if self._in_exit_button(x, y):
            self.root.destroy()
            return

        x1, y1, x2, y2 = self.current_coords
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        dx, dy = x - cx, y - cy

        if x1 <= x <= x2 and y1 <= y <= y2:
            self.hits += 1
            self.canvas.itemconfigure(self.target_rect, fill="#22c55e", outline="#dcfce7")
            self.canvas.itemconfigure(self.target_label, text="OK")
            self.canvas.itemconfigure(
                self.touch_info_text,
                text=f"Hits: {self.hits}  |  Tap: ({x},{y})  |  Delta: ({dx:+d},{dy:+d})",
            )
            if self.advance_timer is not None:
                self.root.after_cancel(self.advance_timer)
            self.advance_timer = self.root.after(180, self.place_target)
        else:
            self.canvas.itemconfigure(
                self.touch_info_text,
                text=f"Hits: {self.hits}  |  Tap: ({x},{y})  |  Delta: ({dx:+d},{dy:+d})",
            )


def main() -> None:
    width = int(sys.argv[1]) if len(sys.argv) > 1 else 480
    height = int(sys.argv[2]) if len(sys.argv) > 2 else 320
    box_size = int(sys.argv[3]) if len(sys.argv) > 3 else 64

    root = tk.Tk()
    TouchCalibrationApp(root, width=width, height=height, box_size=box_size)
    root.mainloop()


if __name__ == "__main__":
    main()