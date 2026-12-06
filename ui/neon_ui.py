import json
import math
import queue
import threading
import time
import tkinter as tk


# 90s Miami Neon / Synthwave palette
BG_COLOR = "#0d0221"
SURFACE_COLOR = "#160736"
SURFACE_ALT = "#210b4b"
GRID_COLOR = "#3c096c"
TRACK_COLOR = "#1f0e42"

NEON_PINK = "#ff2a85"
NEON_CYAN = "#00f5d4"
NEON_PURPLE = "#b5179e"
TEXT_PRIMARY = "#ffffff"
TEXT_SECONDARY = "#f7b2e6"
TEXT_MUTED = "#9d7cc7"

# Sensor semantic colors (tuned to pop on 90s neon background)
COLOR_BLUE = "#00d9ff"
COLOR_YELLOW = "#ffe600"
COLOR_RED = "#ff2a55"
COLOR_GREEN = "#00ff87"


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
        self.root.title("OBD-II Miami Neon")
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
        self.connection_status = "WAITING..."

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

        self.connection_status = "ONLINE"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for neon gauges."""
        alpha = 1.0 - math.exp(-13.0 * dt)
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

    def _draw_synthwave_backdrop(self, w, h, s):
        """Draw subtle 90s synthwave perspective grid along the bottom."""
        horizon_y = h * 0.70
        # Horizon glow line
        self.canvas.create_line(0, horizon_y, w, horizon_y, fill=NEON_PURPLE, width=max(1, int(s)))

        # Horizontal perspective lines
        for i in range(1, 6):
            frac = (i / 5.0) ** 1.6
            y = horizon_y + frac * (h - horizon_y)
            self.canvas.create_line(0, y, w, y, fill=GRID_COLOR, width=1)

        # Radiating perspective floor lines
        cx = w / 2.0
        for i in range(-6, 7):
            top_x = cx + i * (w / 14.0)
            bot_x = cx + i * (w / 4.2)
            self.canvas.create_line(top_x, horizon_y, bot_x, h, fill=GRID_COLOR, width=1)

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        self._draw_synthwave_backdrop(w, h, s)

        pad = max(8, int(9 * s))
        header_h = max(24, int(26 * s))

        # === 90s NEON HEADER BAR ===
        self.canvas.create_rectangle(0, 0, w, header_h, fill=SURFACE_COLOR, outline="")
        self.canvas.create_line(0, header_h, w, header_h, fill=NEON_PINK, width=max(1, int(2 * s)))

        # Left: Retro Miami Title
        self.canvas.create_text(
            pad + int(2 * s),
            header_h / 2,
            text="OBD-II Dashboard",
            anchor="w",
            fill=NEON_CYAN,
            font=("DejaVu Sans", max(9, int(10 * s)), "bold"),
        )

        # Center: Status badge
        online = self.connection_status == "Bluetooth Online"
        status_col = COLOR_GREEN if online else COLOR_YELLOW
        self.canvas.create_text(
            w / 2,
            header_h / 2,
            text=f"★ {self.connection_status} ★",
            fill=status_col,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )

        # Right: ELM Version
        self.canvas.create_text(
            w - pad - int(2 * s),
            header_h / 2,
            text=f"{self.elm_version}",
            anchor="e",
            fill=NEON_PINK,
            font=("DejaVu Sans", max(7, int(8.5 * s)), "bold"),
        )

        # === TOP HERO: FUNKY NON-ROUND RPM EQUALIZER WAVE ===
        rpm_top = header_h + pad
        rpm_h = int((h - rpm_top - pad) * 0.36)
        self._draw_rpm_wave_panel(
            x=pad,
            y=rpm_top,
            w=w - 2 * pad,
            h=rpm_h,
            rpm=self.displayed["rpm"],
            scale=s,
        )

        # === BOTTOM SECTION: ROUND ENGINE LOAD + THERMOMETER COOLANT + BATTERY ===
        bot_top = rpm_top + rpm_h + pad
        bot_h = h - bot_top - pad
        gap = pad

        usable_w = w - 2 * pad - 2 * gap
        load_w = int(usable_w * 0.39)
        temp_w = int(usable_w * 0.27)
        volt_w = usable_w - load_w - temp_w

        # 1. Round Engine Load Dial (Left)
        load_x = pad
        self._draw_round_load_dial(
            x=load_x,
            y=bot_top,
            w=load_w,
            h=bot_h,
            load=self.displayed["load"],
            scale=s,
        )

        # 2. Funky Bulb Thermometer for Coolant Temp (Middle)
        temp_x = load_x + load_w + gap
        self._draw_coolant_thermometer(
            x=temp_x,
            y=bot_top,
            w=temp_w,
            h=bot_h,
            temp=self.displayed["coolant"],
            scale=s,
        )

        # 3. Retro Neon Battery Cell for Control Voltage (Right)
        volt_x = temp_x + temp_w + gap
        self._draw_voltage_battery(
            x=volt_x,
            y=bot_top,
            w=volt_w,
            h=bot_h,
            voltage=self.displayed["voltage"],
            scale=s,
        )

    def _draw_rpm_wave_panel(self, x, y, w, h, rpm, scale):
        """Draw a funky ascending neon equalizer/chevron RPM bar (NOT round!)."""
        self._create_rounded_rect(
            x, y, x + w, y + h,
            r=int(10 * scale),
            fill=SURFACE_COLOR,
            outline=NEON_PINK,
            width=max(1, int(1.5 * scale)),
        )

        pad_x = int(12 * scale)
        pad_y = int(8 * scale)
        rpm_clamped = max(0.0, min(8000.0, rpm))
        rpm_color = get_rpm_color(rpm_clamped, 8000.0)

        # Top-left label & digital RPM
        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(6 * scale),
            text="RPM // REV WAVE",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Top-right big neon RPM readout
        self.canvas.create_text(
            x + w - pad_x,
            y + pad_y + int(8 * scale),
            text=f"{int(round(rpm_clamped))} RPM",
            anchor="e",
            fill=rpm_color,
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )

        # Ascending slanted equalizer bars
        bars_x1 = x + pad_x
        bars_x2 = x + w - pad_x
        bars_bot = y + h - pad_y - int(10 * scale)
        bars_top = y + pad_y + int(22 * scale)
        max_bar_h = max(16, bars_bot - bars_top)

        num_bars = 24
        bar_gap = max(2, int(3 * scale))
        bar_w = (bars_x2 - bars_x1 - bar_gap * (num_bars - 1)) / num_bars
        slant = max(2, int(4 * scale))

        rpm_ratio = rpm_clamped / 8000.0
        lit_bars = int(round(rpm_ratio * num_bars))
        redline_blink = rpm_clamped > 7000.0 and int(time.perf_counter() * 8) % 2 == 1

        for i in range(num_bars):
            frac = (i + 1) / num_bars
            # Ascending curve from 32% height on left to 100% height on right
            cur_h = max_bar_h * (0.32 + 0.68 * (frac ** 0.85))
            bx1 = bars_x1 + i * (bar_w + bar_gap)
            bx2 = bx1 + bar_w
            by2 = bars_bot
            by1 = bars_bot - cur_h

            seg_color = get_rpm_color(frac * 8000.0, 8000.0)
            is_lit = (i < lit_bars) and not (redline_blink and frac > 0.8)

            pts = [
                bx1 + slant, by1,
                bx2 + slant, by1,
                bx2, by2,
                bx1, by2,
            ]
            self.canvas.create_polygon(
                pts,
                fill=seg_color if is_lit else TRACK_COLOR,
                outline=seg_color if is_lit else GRID_COLOR,
                width=max(1, int(0.8 * scale)),
            )

        # Scale labels under the wave (0 .. 8k)
        for k in range(0, 9, 2):
            kx = bars_x1 + (k / 8.0) * (bars_x2 - bars_x1)
            anchor = "w" if k == 0 else ("e" if k == 8 else "center")
            self.canvas.create_text(
                kx,
                y + h - pad_y + int(1 * scale),
                text=f"{k}k",
                anchor=anchor,
                fill=TEXT_MUTED,
                font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
            )

    def _draw_round_load_dial(self, x, y, w, h, load, scale):
        """Draw ENGINE_LOAD as a funky round neon donut dial."""
        self._create_rounded_rect(
            x, y, x + w, y + h,
            r=int(12 * scale),
            fill=SURFACE_COLOR,
            outline=NEON_CYAN,
            width=max(1, int(1.5 * scale)),
        )

        load_clamped = max(0.0, min(100.0, load))
        color = get_load_color(load_clamped)

        # Title at top
        self.canvas.create_text(
            x + w / 2,
            y + int(11 * scale),
            text="ENGINE LOAD",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        cx = x + w / 2
        cy = y + h * 0.56
        radius = min(w * 0.36, (h - int(22 * scale)) * 0.40)
        arc_w = max(8, int(11 * scale))

        # Outer retro ring
        outer_r = radius + arc_w * 0.7
        self.canvas.create_oval(
            cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r,
            outline=GRID_COLOR, width=max(1, int(scale)),
        )

        # Track arc (full 300-deg ring)
        start_deg = 240.0
        sweep_deg = 300.0
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg,
            extent=sweep_deg,
            style=tk.ARC,
            outline=TRACK_COLOR,
            width=arc_w,
        )

        # Active load arc
        active_sweep = (load_clamped / 100.0) * sweep_deg
        if active_sweep > 1.0:
            self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start_deg - active_sweep,
                extent=active_sweep,
                style=tk.ARC,
                outline=color,
                width=arc_w,
            )

        # Center percentage readout
        self.canvas.create_text(
            cx,
            cy - int(2 * scale),
            text=f"{load_clamped:.0f}%",
            fill=color,
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )
        status = "MAX" if load_clamped > 75 else "BOOST" if load_clamped > 50 else "CHILL"
        self.canvas.create_text(
            cx,
            cy + int(15 * scale),
            text=status,
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_coolant_thermometer(self, x, y, w, h, temp, scale):
        """Draw COOLANT_TEMP as a funky neon bulb thermometer."""
        self._create_rounded_rect(
            x, y, x + w, y + h,
            r=int(12 * scale),
            fill=SURFACE_COLOR,
            outline=NEON_PURPLE,
            width=max(1, int(1.5 * scale)),
        )

        color = get_coolant_color(temp)

        # Title
        self.canvas.create_text(
            x + w / 2,
            y + int(11 * scale),
            text="COOLANT",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Thermometer geometry on left-center, readout on right/bottom
        bulb_r = max(9, int(11 * scale))
        stem_w = max(8, int(10 * scale))
        stem_cx = x + w * 0.34
        bulb_cy = y + h - int(18 * scale)
        stem_top = y + int(24 * scale)
        stem_bot = bulb_cy - bulb_r * 0.55

        # Outer glass tube + bulb
        self.canvas.create_oval(
            stem_cx - bulb_r - 2, bulb_cy - bulb_r - 2,
            stem_cx + bulb_r + 2, bulb_cy + bulb_r + 2,
            fill=TRACK_COLOR, outline=NEON_CYAN, width=max(1, int(scale)),
        )
        self._create_rounded_rect(
            stem_cx - stem_w / 2 - 2, stem_top - 2,
            stem_cx + stem_w / 2 + 2, stem_bot + 4,
            r=stem_w / 2,
            fill=TRACK_COLOR, outline=NEON_CYAN, width=max(1, int(scale)),
        )

        # Mercury fill inside bulb + stem
        ratio = max(0.0, min(1.0, temp / 130.0))
        fill_top = stem_bot - ratio * (stem_bot - stem_top)
        if ratio > 0.01:
            self.canvas.create_rectangle(
                stem_cx - stem_w / 2 + 1, fill_top,
                stem_cx + stem_w / 2 - 1, bulb_cy,
                fill=color, outline="",
            )
        self.canvas.create_oval(
            stem_cx - bulb_r + 2, bulb_cy - bulb_r + 2,
            stem_cx + bulb_r - 2, bulb_cy + bulb_r - 2,
            fill=color, outline="",
        )

        # Threshold ticks (75C, 100C)
        for deg, tick_col in [(75, COLOR_YELLOW), (100, COLOR_RED)]:
            ty = stem_bot - (deg / 130.0) * (stem_bot - stem_top)
            self.canvas.create_line(
                stem_cx + stem_w / 2 + 3, ty,
                stem_cx + stem_w / 2 + int(9 * scale), ty,
                fill=tick_col, width=max(1, int(1.5 * scale)),
            )

        # Big temperature text on the right side of the thermometer
        txt_x = x + w * 0.72
        self.canvas.create_text(
            txt_x,
            y + h * 0.48,
            text=f"{temp:.0f}°",
            fill=color,
            font=("DejaVu Sans", max(14, int(17 * scale)), "bold"),
        )
        self.canvas.create_text(
            txt_x,
            y + h * 0.65,
            text="CELSIUS",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(5, int(6 * scale)), "bold"),
        )
        tag = "HOT!" if temp > 100 else "WARM" if temp > 75 else "COOL"
        self.canvas.create_text(
            txt_x,
            y + h * 0.80,
            text=tag,
            fill=color,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

    def _draw_voltage_battery(self, x, y, w, h, voltage, scale):
        """Draw CONTROL_MODULE_VOLTAGE as a retro neon power-cell battery."""
        self._create_rounded_rect(
            x, y, x + w, y + h,
            r=int(12 * scale),
            fill=SURFACE_COLOR,
            outline=NEON_PINK,
            width=max(1, int(1.5 * scale)),
        )

        color = get_voltage_color(voltage)

        # Title
        self.canvas.create_text(
            x + w / 2,
            y + int(11 * scale),
            text="CTRL VOLT",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Big voltage readout
        self.canvas.create_text(
            x + w / 2,
            y + h * 0.34,
            text=f"{voltage:.2f}V",
            fill=color,
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )

        # Battery cell icon with 5 neon power blocks
        bat_w = w - int(26 * scale)
        bat_h = max(22, int(26 * scale))
        bx1 = x + int(11 * scale)
        bx2 = bx1 + bat_w
        by1 = y + h * 0.52
        by2 = by1 + bat_h

        # Battery terminal nub on right
        nub_w = max(4, int(5 * scale))
        self.canvas.create_rectangle(
            bx2, by1 + bat_h * 0.28,
            bx2 + nub_w, by2 - bat_h * 0.28,
            fill=color, outline="",
        )

        # Battery outer casing
        self.canvas.create_rectangle(
            bx1, by1, bx2, by2,
            fill=TRACK_COLOR, outline=color, width=max(1, int(1.5 * scale)),
        )

        # 5 inner power cells
        num_cells = 5
        cell_pad = max(3, int(3 * scale))
        cell_gap = max(2, int(2.5 * scale))
        cell_w = (bat_w - 2 * cell_pad - cell_gap * (num_cells - 1)) / num_cells
        ratio = max(0.0, min(1.0, (voltage - 9.0) / 6.0))
        lit_cells = int(round(ratio * num_cells))

        for i in range(num_cells):
            cx1 = bx1 + cell_pad + i * (cell_w + cell_gap)
            cx2 = cx1 + cell_w
            self.canvas.create_rectangle(
                cx1, by1 + cell_pad, cx2, by2 - cell_pad,
                fill=color if i < lit_cells else SURFACE_ALT,
                outline="",
            )

        # Bottom status text
        tag = "LOW BATT" if voltage < 11.0 else "WARN" if voltage < 12.0 else "CHARGED"
        self.canvas.create_text(
            x + w / 2,
            y + h - int(12 * scale),
            text=tag,
            fill=color,
            font=("DejaVu Sans", max(6, int(7.5 * scale)), "bold"),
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

        is_redline = self.displayed["rpm"] > 7000.0
        if self._animate_step(dt) or self.needs_redraw or is_redline:
            self.draw_dashboard()
            self.needs_redraw = False

        self.root.after(33, self.update_dashboard)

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