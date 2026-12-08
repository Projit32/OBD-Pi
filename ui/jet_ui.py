import json
import math
import queue
import threading
import time
import tkinter as tk


# Authentic Fighter Jet Vector HUD palette (pure black background, zero filled boxes)
BG_COLOR = "#000000"
HUD_LINE = "#19384a"
HUD_FAINT = "#0d202b"
TRACK_COLOR = "#0c1b26"

TEXT_PRIMARY = "#e6f9ff"
TEXT_HUD = "#38bdf8"
TEXT_MUTED = "#527a94"

COLOR_BLUE = "#38bdf8"
COLOR_YELLOW = "#facc15"
COLOR_RED = "#ef4444"
COLOR_GREEN = "#22c55e"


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
        self.root.title("OBD-II Fighter HUD")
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
        self.connection_status = "LINK WAIT"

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

        self.connection_status = "LINK OK"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for HUD symbology."""
        alpha = 1.0 - math.exp(-14.0 * dt)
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

    def _draw_pitch_ladder(self, cx, cy, half_w, top_y, bot_y, scale):
        """Draw subtle F-16/F-18 style horizon & pitch ladder rungs behind center HUD."""
        # Horizon line with center gap
        gap = int(28 * scale)
        self.canvas.create_line(cx - half_w, cy, cx - gap, cy, fill=HUD_FAINT, width=1)
        self.canvas.create_line(cx + gap, cy, cx + half_w, cy, fill=HUD_FAINT, width=1)

        # Upper & lower pitch rungs
        for offset in (-2, -1, 1, 2):
            ry = cy + offset * int(34 * scale)
            if top_y + 10 < ry < bot_y - 10:
                rung_w = int(42 * scale)
                rung_gap = int(22 * scale)
                dash = (4, 3) if offset > 0 else ()
                self.canvas.create_line(
                    cx - rung_w, ry, cx - rung_gap, ry,
                    fill=HUD_FAINT, width=1, dash=dash,
                )
                self.canvas.create_line(
                    cx + rung_gap, ry, cx + rung_w, ry,
                    fill=HUD_FAINT, width=1, dash=dash,
                )

    def _draw_top_heading_tape(self, cx, y, half_w, rpm, scale):
        """Draw classic fighter HUD top heading-style RPM scale & master caution."""
        # Thin horizontal ruler line
        self.canvas.create_line(cx - half_w, y, cx + half_w, y, fill=HUD_LINE, width=max(1, int(scale)))
        # Tick marks along top ruler
        for i in range(9):
            tx = (cx - half_w) + (i / 8.0) * (2 * half_w)
            th = int((6 if i % 2 == 0 else 3) * scale)
            self.canvas.create_line(tx, y, tx, y + th, fill=HUD_LINE, width=1)

        # Moving caret along top ruler for RPM
        frac = max(0.0, min(1.0, rpm / 8000.0))
        px = (cx - half_w) + frac * (2 * half_w)
        col = get_rpm_color(rpm, 8000.0)
        sz = int(5 * scale)
        self.canvas.create_polygon(
            px, y, px - sz, y - sz * 1.2, px + sz, y - sz * 1.2,
            fill=col, outline="",
        )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        cx = w / 2.0
        cy = h * 0.52
        pad = max(8, int(10 * s))

        # === TOP AVIONICS STATUS LINE (OPEN HUD TEXT) ===
        top_txt_y = pad + int(6 * s)
        rpm_val = self.displayed["rpm"]
        connected = "OK" in self.connection_status.upper()
        link_col = COLOR_GREEN if connected else COLOR_YELLOW

        self.canvas.create_text(
            pad,
            top_txt_y,
            text=f"BT:{self.connection_status}",
            anchor="w",
            fill=link_col,
            font=("DejaVu Sans Mono", max(7, int(7.5 * s)), "bold"),
        )

        if rpm_val > 7000.0:
            caution_txt = "WARN: MAX RPM"
            caution_col = COLOR_RED if int(time.perf_counter() * 8) % 2 == 0 else COLOR_YELLOW
        else:
            caution_txt = "HUD // RPM"
            caution_col = TEXT_HUD

        self.canvas.create_text(
            cx,
            top_txt_y,
            text=caution_txt,
            fill=caution_col,
            font=("DejaVu Sans Mono", max(7, int(8 * s)), "bold"),
        )

        self.canvas.create_text(
            w - pad,
            top_txt_y,
            text=self.elm_version,
            anchor="e",
            fill=TEXT_MUTED,
            font=("DejaVu Sans Mono", max(7, int(7.5 * s)), "bold"),
        )

        # Top HUD scale tape
        tape_y = top_txt_y + int(16 * s)
        self._draw_top_heading_tape(cx, tape_y, w * 0.24, rpm_val, s)

        # === BACKGROUND PITCH LADDER (OPEN VECTOR SYMBOLOGY) ===
        ladder_top = tape_y + int(8 * s)
        ladder_bot = h - int(36 * s)
        self._draw_pitch_ladder(cx, cy, w * 0.19, ladder_top, ladder_bot, s)

        # === LEFT VERTICAL MOVING TAPE: ENGINE_LOAD ===
        self._draw_vertical_hud_tape(
            x_rail=pad + int(32 * s),
            y_top=ladder_top + int(10 * s),
            y_bot=ladder_bot - int(6 * s),
            label="LOAD",
            value=self.displayed["load"],
            value_str=f"{self.displayed['load']:.0f}%",
            max_val=100.0,
            ticks=[0, 25, 50, 75, 100],
            color=get_load_color(self.displayed["load"]),
            side="left",
            scale=s,
        )

        # === RIGHT VERTICAL MOVING TAPE: COOLANT_TEMP ===
        self._draw_vertical_hud_tape(
            x_rail=w - pad - int(32 * s),
            y_top=ladder_top + int(10 * s),
            y_bot=ladder_bot - int(6 * s),
            label="TEMP",
            value=self.displayed["coolant"],
            value_str=f"{self.displayed['coolant']:.0f}°C",
            max_val=130.0,
            ticks=[0, 40, 75, 100, 130],
            color=get_coolant_color(self.displayed["coolant"]),
            side="right",
            scale=s,
        )

        # === CENTER BORESIGHT RPM RETICLE DIAL (0..8000, Blue->Yellow->Red) ===
        rpm_r = min(w * 0.22, (ladder_bot - ladder_top) * 0.42)
        self._draw_center_boresight_rpm(cx, cy, rpm_r, rpm_val, s)

        # === BOTTOM VECTOR VOLTAGE CALLOUT ===
        self._draw_bottom_voltage_hud(cx, h - int(16 * s), w * 0.28, self.displayed["voltage"], s)

    def _draw_vertical_hud_tape(
        self, x_rail, y_top, y_bot, label, value, value_str, max_val, ticks, color, side, scale
    ):
        """Draw an authentic F-16/F-18 open vertical ruler tape with sliding callout."""
        # Top label above rail
        self.canvas.create_text(
            x_rail,
            y_top - int(10 * scale),
            text=label,
            fill=TEXT_MUTED,
            font=("DejaVu Sans Mono", max(7, int(7.5 * scale)), "bold"),
        )

        # Main vertical rail line
        self.canvas.create_line(x_rail, y_top, x_rail, y_bot, fill=HUD_LINE, width=max(1, int(1.5 * scale)))

        # Tick marks & scale numbers
        for tval in ticks:
            frac = max(0.0, min(1.0, tval / max_val))
            ty = y_bot - frac * (y_bot - y_top)
            tick_len = int(6 * scale)
            if side == "left":
                self.canvas.create_line(x_rail - tick_len, ty, x_rail, ty, fill=HUD_LINE, width=1)
                self.canvas.create_text(
                    x_rail - tick_len - int(3 * scale), ty,
                    text=str(tval), anchor="e", fill=TEXT_MUTED,
                    font=("DejaVu Sans Mono", max(6, int(6.5 * scale))),
                )
            else:
                self.canvas.create_line(x_rail, ty, x_rail + tick_len, ty, fill=HUD_LINE, width=1)
                self.canvas.create_text(
                    x_rail + tick_len + int(3 * scale), ty,
                    text=str(tval), anchor="w", fill=TEXT_MUTED,
                    font=("DejaVu Sans Mono", max(6, int(6.5 * scale))),
                )

        # Active colored rail fill from bottom up to current value
        ratio = max(0.0, min(1.0, value / max_val))
        py = y_bot - ratio * (y_bot - y_top)
        if ratio > 0.01:
            self.canvas.create_line(
                x_rail, y_bot, x_rail, py,
                fill=color, width=max(2, int(3 * scale)),
            )

        # Sliding HUD pointer callout box facing inward
        box_w = int(46 * scale)
        box_h = int(18 * scale)
        ptr = int(6 * scale)

        if side == "left":
            bx1 = x_rail + ptr
            bx2 = bx1 + box_w
            pts = [
                x_rail + 1, py,
                bx1, py - box_h / 2,
                bx2, py - box_h / 2,
                bx2, py + box_h / 2,
                bx1, py + box_h / 2,
            ]
        else:
            bx2 = x_rail - ptr
            bx1 = bx2 - box_w
            pts = [
                x_rail - 1, py,
                bx2, py - box_h / 2,
                bx1, py - box_h / 2,
                bx1, py + box_h / 2,
                bx2, py + box_h / 2,
            ]

        self.canvas.create_polygon(pts, fill=BG_COLOR, outline=color, width=max(1, int(1.5 * scale)))
        self.canvas.create_text(
            (bx1 + bx2) / 2,
            py,
            text=value_str,
            fill=color,
            font=("DejaVu Sans Mono", max(7, int(8.5 * scale)), "bold"),
        )

    def _draw_center_boresight_rpm(self, cx, cy, radius, rpm, scale):
        """Draw central fighter-jet gun-sight / boresight RPM reticle."""
        max_rpm = 8000.0
        start_deg = 225.0
        sweep_deg = 270.0
        arc_w = max(6, int(9 * scale))

        # Dashed outer targeting ring
        outer_r = radius + int(10 * scale)
        self.canvas.create_oval(
            cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r,
            outline=HUD_LINE, width=1, dash=(5, 5),
        )

        # Track arc
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg, extent=sweep_deg,
            style=tk.ARC, outline=TRACK_COLOR, width=arc_w,
        )

        # Active colored arc segments (Blue -> Yellow -> Red)
        rpm_clamped = max(0.0, min(max_rpm, rpm))
        active_sweep = (rpm_clamped / max_rpm) * sweep_deg
        step_deg = 6.0
        if active_sweep > 0.5:
            covered = 0.0
            while covered < active_sweep:
                seg_ext = min(step_deg, active_sweep - covered)
                t_mid = (covered + seg_ext * 0.5) / sweep_deg
                seg_col = get_rpm_color(t_mid * max_rpm, max_rpm)
                tk_start = start_deg - covered - seg_ext
                self.canvas.create_arc(
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    start=tk_start, extent=seg_ext + 0.8,
                    style=tk.ARC, outline=seg_col, width=arc_w,
                )
                covered += seg_ext

        # Radial ticks (0..8)
        tick_outer = radius - arc_w * 0.65
        for i in range(17):
            frac = i / 16.0
            rad = math.radians(start_deg - frac * sweep_deg)
            is_major = (i % 2 == 0)
            tick_len = int((6 if is_major else 3) * scale)
            tick_inner = tick_outer - tick_len
            self.canvas.create_line(
                cx + math.cos(rad) * tick_inner, cy - math.sin(rad) * tick_inner,
                cx + math.cos(rad) * tick_outer, cy - math.sin(rad) * tick_outer,
                fill=get_rpm_color(frac * max_rpm, max_rpm) if is_major else TEXT_MUTED,
                width=max(1, int(scale)),
            )
            if is_major:
                lr = tick_inner - int(9 * scale)
                self.canvas.create_text(
                    cx + math.cos(rad) * lr, cy - math.sin(rad) * lr,
                    text=str(i // 2),
                    fill=TEXT_PRIMARY if frac * max_rpm <= rpm_clamped else TEXT_MUTED,
                    font=("DejaVu Sans Mono", max(6, int(7.5 * scale)), "bold"),
                )

        # Classic aircraft W-shaped boresight symbol in center
        bw = int(14 * scale)
        bh = int(5 * scale)
        by = cy - int(18 * scale)
        self.canvas.create_line(
            cx - bw, by, cx - bw * 0.45, by,
            cx - bw * 0.2, by + bh, cx, by,
            cx + bw * 0.2, by + bh, cx + bw * 0.45, by,
            cx + bw, by,
            fill=TEXT_HUD, width=max(1, int(1.5 * scale)),
        )

        # Sharp vector pointer line from center toward arc
        needle_rad = math.radians(start_deg - active_sweep)
        rpm_color = get_rpm_color(rpm_clamped, max_rpm)
        self.canvas.create_line(
            cx + math.cos(needle_rad) * (radius * 0.56),
            cy - math.sin(needle_rad) * (radius * 0.56),
            cx + math.cos(needle_rad) * (radius - arc_w * 0.5),
            cy - math.sin(needle_rad) * (radius - arc_w * 0.5),
            fill=rpm_color, width=max(2, int(2.5 * scale)),
        )

        # Digital RPM readout
        self.canvas.create_text(
            cx,
            cy + int(8 * scale),
            text=f"{int(round(rpm_clamped)):04d}",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans Mono", max(14, int(18 * scale)), "bold"),
        )
        self.canvas.create_text(
            cx,
            cy + int(25 * scale),
            text="RPM",
            fill=rpm_color,
            font=("DejaVu Sans Mono", max(6, int(7.5 * scale)), "bold"),
        )

    def _draw_bottom_voltage_hud(self, cx, y, half_w, voltage, scale):
        """Draw bottom vector voltage scale & readout."""
        color = get_voltage_color(voltage)
        tag = "LOW" if voltage < 11.0 else "WARN" if voltage < 12.0 else "NOM"

        self.canvas.create_line(cx - half_w, y, cx + half_w, y, fill=HUD_LINE, width=1)
        frac = max(0.0, min(1.0, (voltage - 8.0) / 8.0))
        vx = (cx - half_w) + frac * (2 * half_w)
        sz = int(4 * scale)
        self.canvas.create_polygon(
            vx, y, vx - sz, y + sz * 1.2, vx + sz, y + sz * 1.2,
            fill=color, outline="",
        )

        self.canvas.create_text(
            cx,
            y - int(10 * scale),
            text=f"BATT {voltage:.2f}V [{tag}]",
            fill=color,
            font=("DejaVu Sans Mono", max(7, int(8 * scale)), "bold"),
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