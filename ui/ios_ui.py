from collections import deque
import json
import math
import queue
import threading
import time
import tkinter as tk


# Apple iOS Bento Grid + Glossy Light palette
BG_COLOR = "#f5f5f7"
CARD_SHADOW = "#dfe4ee"
CARD_BG = "#ffffff"
CARD_GLOSS = "#fafcff"
CARD_BORDER = "#e5e7eb"
DARK_TILE = "#1d1d1f"
DARK_TILE_GLOSS = "#2c2c2e"
TRACK_COLOR = "#e5e9f2"

TEXT_PRIMARY = "#1d1d1f"
TEXT_SECONDARY = "#6e6e73"
TEXT_MUTED = "#8e8e93"

# Vivid iOS semantic colors
COLOR_BLUE = "#007aff"
COLOR_YELLOW = "#e59400"
COLOR_RED = "#ff3b30"
COLOR_GREEN = "#34c759"


def _hex_to_rgb(hex_color):
    hex_color = hex_color.lstrip("#")
    return tuple(int(hex_color[i : i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(
        max(0, min(255, int(round(rgb[0])))),
        max(0, min(255, int(round(rgb[1])))),
        max(0, min(255, int(round(rgb[2])))),
    )


def interpolate_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    return _rgb_to_hex((r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t))


def lighten_color(hex_color, amount=0.45):
    return interpolate_color(hex_color, "#ffffff", amount)


def get_rpm_color(rpm, max_rpm=8000.0):
    """Blue -> Yellow -> Red gradient across 0..8000 RPM."""
    t = max(0.0, min(1.0, rpm / max_rpm))
    if t <= 0.5:
        return interpolate_color(COLOR_BLUE, COLOR_YELLOW, t / 0.5)
    return interpolate_color(COLOR_YELLOW, COLOR_RED, (t - 0.5) / 0.5)


def get_voltage_color(voltage):
    """< 11V red, < 12V yellow, else green."""
    if voltage < 11.0:
        return COLOR_RED
    if voltage < 12.0:
        return COLOR_YELLOW
    return COLOR_GREEN


def get_coolant_color(temp):
    """> 100C red, > 75C yellow, else blue."""
    if temp > 100.0:
        return COLOR_RED
    if temp > 75.0:
        return COLOR_YELLOW
    return COLOR_BLUE


def get_load_color(load):
    """> 75% red, > 50% yellow, else blue."""
    if load > 75.0:
        return COLOR_RED
    if load > 50.0:
        return COLOR_YELLOW
    return COLOR_BLUE


def extract_float(sensors, key, default=0.0):
    raw = sensors.get(key)
    if raw is None:
        return default
    if isinstance(raw, dict):
        raw = raw.get("value", default)
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        parts = raw.strip().split()
        if parts:
            try:
                return float(parts[0])
            except ValueError:
                return default
    return default


def extract_str(sensors, key, default="N/A"):
    raw = sensors.get(key)
    if raw is None:
        return default
    if isinstance(raw, dict):
        raw = raw.get("value", default)
    text = str(raw).strip()
    return text if text else default


class OBD2Dashboard:
    def __init__(self, root):
        self.root = root
        self.root.title("OBD-II iOS Bento")
        self.root.configure(bg=BG_COLOR)
        self.root.geometry("480x320")
        self.root.minsize(480, 320)

        self.is_fullscreen = False
        self.root.bind("<Escape>", lambda e: self.root.quit())
        self.root.bind("<F11>", self.toggle_fullscreen)

        # Queue for receiving data from OBD reader thread (unchanged input API)
        self.data_queue = queue.Queue(maxsize=1)

        # Latest parsed sensor targets
        self.elm_version = "N/A"
        self.connection_status = "Waiting"

        self.targets = {
            "rpm": 0.0,
            "voltage": 0.0,
            "coolant": 0.0,
            "load": 0.0,
        }
        self.displayed = {
            "rpm": 0.0,
            "voltage": 0.0,
            "coolant": 0.0,
            "load": 0.0,
        }

        # History buffer for iOS Health-style histogram bars
        self.rpm_history = deque([0.0] * 14, maxlen=14)

        # Responsive dimensions
        self.width = 480
        self.height = 320
        self.needs_redraw = True
        self.last_frame_time = time.perf_counter()

        # Main canvas
        self.canvas = tk.Canvas(
            root, bg=BG_COLOR, highlightthickness=0, bd=0
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Configure>", self._on_resize)

        self.draw_dashboard()

        self.root.after(500, self._enter_fullscreen)
        self.update_dashboard()

    def _enter_fullscreen(self):
        try:
            self.root.wm_attributes("-fullscreen", "true")
            self.is_fullscreen = True
        except tk.TclError:
            pass

    def toggle_fullscreen(self, event=None):
        self.is_fullscreen = not self.is_fullscreen
        try:
            self.root.wm_attributes("-fullscreen", self.is_fullscreen)
        except tk.TclError:
            pass

    def _on_resize(self, event):
        new_w = max(480, event.width)
        new_h = max(320, event.height)
        if new_w != self.width or new_h != self.height:
            self.width = new_w
            self.height = new_h
            self.needs_redraw = True

    def _parse_payload(self, data):
        if not isinstance(data, dict):
            return
        sensors = data.get("sensors", data) if "sensors" in data else data
        if not isinstance(sensors, dict):
            sensors = {}

        self.connection_status = "Connected"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        rpm_val = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))

        self.targets["rpm"] = rpm_val
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))

        self.rpm_history.append(rpm_val)
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for iOS Bento widgets."""
        alpha = 1.0 - math.exp(-12.0 * dt)
        moving = False
        epsilons = {"rpm": 1.0, "voltage": 0.005, "coolant": 0.05, "load": 0.05}

        for key, target in self.targets.items():
            curr = self.displayed[key]
            diff = target - curr
            if abs(diff) > epsilons[key]:
                self.displayed[key] = curr + diff * alpha
                moving = True
            elif curr != target:
                self.displayed[key] = target
                moving = True
        return moving

    def _create_rounded_rect(self, x1, y1, x2, y2, r, **kwargs):
        r = max(2, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        points = [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]
        return self.canvas.create_polygon(points, smooth=True, **kwargs)

    def _draw_bento_tile(self, x, y, w, h, r, scale, bg=CARD_BG, gloss=CARD_GLOSS, border=CARD_BORDER):
        """Draw an Apple Bento Grid tile with soft shadow and top glossy sheen."""
        sh = max(2, int(2.5 * scale))
        self._create_rounded_rect(
            x + 1, y + sh, x + w + 1, y + h + sh,
            r=r, fill=CARD_SHADOW, outline="",
        )
        self._create_rounded_rect(
            x, y, x + w, y + h,
            r=r, fill=bg, outline=border, width=max(1, int(scale)),
        )
        gloss_h = max(8, min(h * 0.28, int(22 * scale)))
        self._create_rounded_rect(
            x + int(2 * scale), y + int(2 * scale),
            x + w - int(2 * scale), y + gloss_h,
            r=max(4, r - 2), fill=gloss, outline="",
        )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        pad = max(8, int(10 * s))
        gap = max(8, int(9 * s))
        r_tile = int(16 * s)

        usable_w = w - 2 * pad
        usable_h = h - 2 * pad

        # === ASYMMETRIC BENTO GRID ===
        # Top Row (57% height): Wide RPM Hero Tile (60% W) + Engine Load Accent Tile (40% W)
        top_h = int((usable_h - gap) * 0.57)
        bot_h = usable_h - gap - top_h
        bot_y = pad + top_h + gap

        top_left_w = int((usable_w - gap) * 0.60)
        top_right_w = usable_w - gap - top_left_w
        top_right_x = pad + top_left_w + gap

        # 1. Top-Left: RPM Activity Ring + Health Bar Histogram
        self._draw_bento_tile(pad, pad, top_left_w, top_h, r_tile, s)
        self._draw_rpm_bento(pad, pad, top_left_w, top_h, self.displayed["rpm"], s)

        # 2. Top-Right: Engine Load Tinted Bento Tile
        load_val = self.displayed["load"]
        load_col = get_load_color(load_val)
        load_bg = lighten_color(load_col, 0.88)
        load_gloss = lighten_color(load_col, 0.94)
        self._draw_bento_tile(
            top_right_x, pad, top_right_w, top_h, r_tile, s,
            bg=load_bg, gloss=load_gloss, border=lighten_color(load_col, 0.72),
        )
        self._draw_load_bento(top_right_x, pad, top_right_w, top_h, load_val, load_col, s)

        # Bottom Row (43% height): 3 Distinct Bento Tiles
        # Coolant Weather Tile (37%) | Voltage Battery Ring Tile (34%) | Dark Status Tile (29%)
        b1_w = int((usable_w - 2 * gap) * 0.37)
        b2_w = int((usable_w - 2 * gap) * 0.34)
        b3_w = usable_w - 2 * gap - b1_w - b2_w

        b2_x = pad + b1_w + gap
        b3_x = b2_x + b2_w + gap

        # 3. Bottom-Left: Coolant Temp (iOS Weather Widget style)
        self._draw_bento_tile(pad, bot_y, b1_w, bot_h, r_tile, s)
        self._draw_coolant_bento(pad, bot_y, b1_w, bot_h, self.displayed["coolant"], s)

        # 4. Bottom-Middle: Control Module Voltage (iOS Battery Ring Widget style)
        self._draw_bento_tile(b2_x, bot_y, b2_w, bot_h, r_tile, s)
        self._draw_voltage_bento(b2_x, bot_y, b2_w, bot_h, self.displayed["voltage"], s)

        # 5. Bottom-Right: Dark Contrast System Tile (ELM_VERSION & Status)
        self._draw_bento_tile(
            b3_x, bot_y, b3_w, bot_h, r_tile, s,
            bg=DARK_TILE, gloss=DARK_TILE_GLOSS, border="#333336",
        )
        self._draw_system_bento(b3_x, bot_y, b3_w, bot_h, s)

    def _draw_rpm_bento(self, x, y, w, h, rpm, scale):
        """Wide Bento tile: Apple Activity Ring on left + RPM readout & histogram bars on right."""
        pad_x = int(12 * scale)
        pad_y = int(10 * scale)
        rpm_clamped = max(0.0, min(8000.0, rpm))
        rpm_color = get_rpm_color(rpm_clamped, 8000.0)

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(4 * scale),
            text="ENGINE RPM",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Left half: Activity Ring
        ring_cx = x + w * 0.28
        ring_cy = y + h * 0.56
        radius = min(w * 0.21, h * 0.32)
        arc_w = max(9, int(12 * scale))
        start_deg = 225.0
        sweep_deg = 270.0

        self.canvas.create_arc(
            ring_cx - radius, ring_cy - radius, ring_cx + radius, ring_cy + radius,
            start=start_deg - sweep_deg, extent=sweep_deg,
            style=tk.ARC, outline=TRACK_COLOR, width=arc_w,
        )
        for deg in (start_deg, start_deg - sweep_deg):
            rad = math.radians(deg)
            kx = ring_cx + math.cos(rad) * radius
            ky = ring_cy - math.sin(rad) * radius
            kr = arc_w / 2
            self.canvas.create_oval(kx - kr, ky - kr, kx + kr, ky + kr, fill=TRACK_COLOR, outline="")

        active_sweep = (rpm_clamped / 8000.0) * sweep_deg
        step_deg = 6.0
        if active_sweep > 0.5:
            covered = 0.0
            while covered < active_sweep:
                seg_ext = min(step_deg, active_sweep - covered)
                t_mid = (covered + seg_ext * 0.5) / sweep_deg
                seg_col = get_rpm_color(t_mid * 8000.0, 8000.0)
                tk_start = start_deg - covered - seg_ext
                self.canvas.create_arc(
                    ring_cx - radius, ring_cy - radius, ring_cx + radius, ring_cy + radius,
                    start=tk_start, extent=seg_ext + 0.8,
                    style=tk.ARC, outline=seg_col, width=arc_w,
                )
                covered += seg_ext

            for deg, col in ((start_deg, COLOR_BLUE), (start_deg - active_sweep, rpm_color)):
                rad = math.radians(deg)
                kx = ring_cx + math.cos(rad) * radius
                ky = ring_cy - math.sin(rad) * radius
                kr = arc_w / 2
                self.canvas.create_oval(kx - kr, ky - kr, kx + kr, ky + kr, fill=col, outline="")

            tip_rad = math.radians(start_deg - active_sweep)
            tx = ring_cx + math.cos(tip_rad) * radius
            ty = ring_cy - math.sin(tip_rad) * radius
            tr = max(2, arc_w * 0.22)
            self.canvas.create_oval(tx - tr, ty - tr, tx + tr, ty + tr, fill="#ffffff", outline="")

        # Center percentage of max RPM inside ring
        pct = int(round((rpm_clamped / 8000.0) * 100))
        self.canvas.create_text(
            ring_cx, ring_cy,
            text=f"{pct}%",
            fill=rpm_color,
            font=("DejaVu Sans", max(10, int(12 * scale)), "bold"),
        )

        # Right half: Big SF-style RPM readout + iOS Health capsule histogram
        rx = x + w * 0.55
        self.canvas.create_text(
            rx,
            y + h * 0.34,
            text=f"{int(round(rpm_clamped))}",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(18, int(24 * scale)), "bold"),
        )
        self.canvas.create_text(
            rx,
            y + h * 0.49,
            text="MAX 8000 RPM",
            anchor="w",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

        # iOS Health-style vertical rounded bar chart
        gx1 = rx
        gx2 = x + w - pad_x
        gy1 = y + h * 0.58
        gy2 = y + h - pad_y
        vals = list(self.rpm_history)
        n = len(vals)
        if n > 1 and gx2 > gx1 + 10:
            bar_gap = max(2, int(2.5 * scale))
            bw = (gx2 - gx1 - bar_gap * (n - 1)) / n
            for i, v in enumerate(vals):
                bx1 = gx1 + i * (bw + bar_gap)
                bx2 = bx1 + bw
                frac = max(0.08, min(1.0, v / 8000.0))
                bh = frac * (gy2 - gy1)
                col = get_rpm_color(v, 8000.0) if i == n - 1 else lighten_color(get_rpm_color(v, 8000.0), 0.35)
                self._create_rounded_rect(
                    bx1, gy2 - bh, bx2, gy2,
                    r=max(1, bw / 2), fill=col, outline="",
                )

    def _draw_load_bento(self, x, y, w, h, load, color, scale):
        """Top-right tinted Bento tile for ENGINE_LOAD with curved iOS gauge."""
        pad_x = int(12 * scale)
        pad_y = int(10 * scale)
        load_clamped = max(0.0, min(100.0, load))

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(4 * scale),
            text="ENGINE LOAD",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Curved speedometer arc
        cx = x + w / 2
        cy = y + h * 0.60
        radius = min(w * 0.33, h * 0.34)
        arc_w = max(8, int(10 * scale))
        start_deg = 210.0
        sweep_deg = 240.0

        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg, extent=sweep_deg,
            style=tk.ARC, outline="#ffffff", width=arc_w,
        )
        active_ext = (load_clamped / 100.0) * sweep_deg
        if active_ext > 1.0:
            self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start_deg - active_ext, extent=active_ext,
                style=tk.ARC, outline=color, width=arc_w,
            )

        self.canvas.create_text(
            cx, cy - int(2 * scale),
            text=f"{load_clamped:.0f}%",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(15, int(19 * scale)), "bold"),
        )
        status = "High" if load_clamped > 75 else "Moderate" if load_clamped > 50 else "Normal"
        self.canvas.create_text(
            cx, cy + int(17 * scale),
            text=status,
            fill=color,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

    def _draw_coolant_bento(self, x, y, w, h, temp, scale):
        """Bottom-left iOS Weather-style Coolant Temp tile."""
        pad_x = int(11 * scale)
        pad_y = int(9 * scale)
        color = get_coolant_color(temp)
        status = "Hot" if temp > 100 else "Warm" if temp > 75 else "Cool"

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(4 * scale),
            text="COOLANT",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self.canvas.create_text(
            x + w - pad_x,
            y + pad_y + int(4 * scale),
            text=status,
            anchor="e",
            fill=color,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )

        self.canvas.create_text(
            x + pad_x,
            y + h * 0.48,
            text=f"{temp:.0f}°C",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(16, int(20 * scale)), "bold"),
        )

        # Weather-style temperature spectrum bar
        bx1 = x + pad_x
        bx2 = x + w - pad_x
        bh = max(7, int(8 * scale))
        by2 = y + h - pad_y - int(2 * scale)
        by1 = by2 - bh

        segs = 14
        sw = (bx2 - bx1) / segs
        for i in range(segs):
            deg = ((i + 0.5) / segs) * 130.0
            scol = get_coolant_color(deg)
            self.canvas.create_rectangle(
                bx1 + i * sw, by1, bx1 + (i + 1) * sw, by2,
                fill=lighten_color(scol, 0.30), outline="",
            )

        ratio = max(0.0, min(1.0, temp / 130.0))
        dx = bx1 + ratio * (bx2 - bx1)
        dcy = (by1 + by2) / 2
        dr = bh * 0.72
        self.canvas.create_oval(
            dx - dr, dcy - dr, dx + dr, dcy + dr,
            fill="#ffffff", outline=color, width=max(2, int(2 * scale)),
        )

    def _draw_voltage_bento(self, x, y, w, h, voltage, scale):
        """Bottom-middle iOS Battery-widget style Control Voltage ring."""
        pad_y = int(9 * scale)
        color = get_voltage_color(voltage)

        self.canvas.create_text(
            x + w / 2,
            y + pad_y + int(4 * scale),
            text="VOLTAGE",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )

        cx = x + w / 2
        cy = y + h * 0.56
        radius = min(w * 0.28, h * 0.28)
        arc_w = max(6, int(8 * scale))

        self.canvas.create_oval(
            cx - radius, cy - radius, cx + radius, cy + radius,
            outline=TRACK_COLOR, width=arc_w,
        )
        ratio = max(0.0, min(1.0, (voltage - 8.0) / 8.0))
        extent = ratio * 359.0
        if extent > 1.0:
            self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=90.0 - extent, extent=extent,
                style=tk.ARC, outline=color, width=arc_w,
            )

        self.canvas.create_text(
            cx, cy,
            text=f"{voltage:.1f}V",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(10, int(12 * scale)), "bold"),
        )

        tag = "Low" if voltage < 11.0 else "Warn" if voltage < 12.0 else "Optimal"
        self.canvas.create_text(
            cx, y + h - pad_y - int(2 * scale),
            text=tag,
            fill=color,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_system_bento(self, x, y, w, h, scale):
        """Bottom-right dark contrast Apple Bento tile for ELM_VERSION & status."""
        pad_x = int(10 * scale)
        pad_y = int(9 * scale)
        connected = self.connection_status == "Connected"
        dot_col = COLOR_GREEN if connected else COLOR_YELLOW

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(4 * scale),
            text="OBD LINK",
            anchor="w",
            fill="#a1a1a6",
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

        # Status dot + label
        cy_st = y + h * 0.44
        dr = max(3, int(4 * scale))
        self.canvas.create_oval(
            x + pad_x, cy_st - dr, x + pad_x + 2 * dr, cy_st + dr,
            fill=dot_col, outline="",
        )
        self.canvas.create_text(
            x + pad_x + 2 * dr + int(6 * scale),
            cy_st,
            text=self.connection_status,
            anchor="w",
            fill="#ffffff",
            font=("DejaVu Sans", max(8, int(9.5 * scale)), "bold"),
        )

        # ELM version at bottom
        self.canvas.create_text(
            x + pad_x,
            y + h - pad_y - int(8 * scale),
            text=self.elm_version,
            anchor="w",
            fill=COLOR_BLUE,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

    def update_dashboard(self):
        """Check queue for new data and animate dashboard smoothly."""
        try:
            while not self.data_queue.empty():
                data = self.data_queue.get_nowait()
                self._parse_payload(data)
        except queue.Empty:
            pass

        now = time.perf_counter()
        dt = max(0.001, min(0.1, now - self.last_frame_time))
        self.last_frame_time = now

        if self._animate_step(dt) or self.needs_redraw:
            self.draw_dashboard()
            self.needs_redraw = False

        self.root.after(20, self.update_dashboard)

    def enqueue_data(self, data):
        """Thread-safe method to add data to queue"""
        try:
            self.data_queue.put(data, block=False)
        except queue.Full:
            pass


if __name__ == "__main__":
    root = tk.Tk()
    dashboard = OBD2Dashboard(root)

    def obd_reader_thread(dashboard):
        """Simulated OBD reader that sends data to dashboard"""
        try:
            with open("../sample.json", "r") as logs:
                raw_data = json.load(logs)
        except FileNotFoundError:
            raw_data = []

        if raw_data:
            count = 0
            while True:
                dashboard.enqueue_data(raw_data[count])
                count = (count + 1) % len(raw_data)
                time.sleep(0.11)
        else:
            t = 0.0
            while True:
                sample = {
                    "RPM": {"value": max(900.0, min(7900.0, 1400.0 + 6200.0 * (0.5 + 0.5 * math.sin(t)))), "unit": "revolutions_per_minute"},
                    "ENGINE_LOAD": {"value": max(10.0, min(95.0, 20.0 + 70.0 * (0.5 + 0.5 * math.sin(t * 0.7)))), "unit": "percent"},
                    "COOLANT_TEMP": {"value": max(30.0, min(110.0, 40.0 + 68.0 * (0.5 + 0.5 * math.sin(t * 0.3)))), "unit": "degree_Celsius"},
                    "CONTROL_MODULE_VOLTAGE": {"value": max(10.5, min(14.4, 14.1 - 3.3 * (0.5 + 0.5 * math.sin(t * 0.4)))), "unit": "volt"},
                    "ELM_VERSION": "ELM327 v2.1",
                }
                dashboard.enqueue_data(sample)
                t += 0.08
                time.sleep(0.11)

    reader_thread = threading.Thread(target=obd_reader_thread, args=(dashboard,), daemon=True)
    reader_thread.start()

    root.mainloop()