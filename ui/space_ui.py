import json
import math
import queue
import random
import threading
import time
import tkinter as tk


# Deep Space / Orbital Telemetry palette (zero-box open canvas)
BG_COLOR = "#030614"
NEBULA_CORE = "#090d26"
ORBIT_RING = "#19244a"
ORBIT_DIM = "#101836"
TRACK_COLOR = "#111a38"

STAR_WHITE = "#e2e8f0"
COSMIC_PURPLE = "#a855f7"
ORBITAL_CYAN = "#38bdf8"
TEXT_PRIMARY = "#f8fafc"
TEXT_SECONDARY = "#93c5fd"
TEXT_MUTED = "#64748b"

# Sensor semantic colors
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
        self.root.title("OBD-II Orbital Telemetry")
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
        self.connection_status = "SCANNING"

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

        # Deterministic normalized starfield
        rng = random.Random(77)
        star_colors = ["#ffffff", "#93c5fd", "#c4b5fd", "#64748b"]
        self.stars = [
            (rng.random(), rng.random(), rng.choice((1, 1, 1, 2)), rng.choice(star_colors))
            for _ in range(44)
        ]

        # Orbital satellite phase (smoothly drifts)
        self.orbit_angle = 0.0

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

        self.connection_status = "BT LOCK"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for orbital gauges."""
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

        self.orbit_angle = (self.orbit_angle + dt * 0.45) % (2.0 * math.pi)
        return moving

    def _draw_cosmos_backdrop(self, w, h, cx, cy, s):
        """Draw deep-space starfield, subtle nebula glow, and orbital rings."""
        # Subtle nebula aura behind center
        neb_r = min(w, h) * 0.45
        self.canvas.create_oval(
            cx - neb_r, cy - neb_r, cx + neb_r, cy + neb_r,
            fill=NEBULA_CORE, outline="",
        )

        # Starfield
        for rx, ry, sz, col in self.stars:
            sx = rx * w
            sy = ry * h
            r = max(1, int(sz * s * 0.75))
            self.canvas.create_oval(sx - r, sy - r, sx + r, sy + r, fill=col, outline="")

        # Concentric orbital trajectory rings spanning the whole screen
        for mult, dash_pat, col in (
            (0.46, (2, 6), ORBIT_DIM),
            (0.66, (4, 6), ORBIT_RING),
        ):
            rr = min(w, h) * mult
            self.canvas.create_oval(
                cx - rr, cy - rr, cx + rr, cy + rr,
                outline=col, width=max(1, int(s)), dash=dash_pat,
            )

        # Elliptical planetary orbit ring + orbiting satellite marker
        ex = w * 0.44
        ey = h * 0.32
        self.canvas.create_oval(
            cx - ex, cy - ey, cx + ex, cy + ey,
            outline=ORBIT_DIM, width=max(1, int(s)),
        )
        sat_x = cx + math.cos(self.orbit_angle) * ex
        sat_y = cy + math.sin(self.orbit_angle) * ey
        sat_r = max(2.5, int(3.5 * s))
        self.canvas.create_oval(
            sat_x - sat_r, sat_y - sat_r, sat_x + sat_r, sat_y + sat_r,
            fill=ORBITAL_CYAN, outline="",
        )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        cx = w / 2.0
        cy = h * 0.51

        self._draw_cosmos_backdrop(w, h, cx, cy, s)

        pad = max(10, int(12 * s))

        # === FLOATING TOP TELEMETRY HEADER (NO BOX) ===
        top_y = pad + int(4 * s)
        locked = "LOCK" in self.connection_status.upper()
        link_col = COLOR_GREEN if locked else COLOR_YELLOW

        self.canvas.create_text(
            pad,
            top_y,
            text="OBD-II // TELEMETRY",
            anchor="w",
            fill=ORBITAL_CYAN,
            font=("DejaVu Sans", max(8, int(9 * s)), "bold"),
        )
        self.canvas.create_text(
            cx,
            top_y,
            text=f"● {self.connection_status}",
            fill=link_col,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )
        self.canvas.create_text(
            w - pad,
            top_y,
            text=self.elm_version,
            anchor="e",
            fill=COSMIC_PURPLE,
            font=("DejaVu Sans", max(7, int(8.5 * s)), "bold"),
        )

        # === CENTERPIECE: ORBITAL RPM DIAL (0..8000, Blue -> Yellow -> Red) ===
        rpm_r = min(w * 0.25, h * 0.34)
        self._draw_center_rpm_orb(cx, cy - int(6 * s), rpm_r, self.displayed["rpm"], s)

        # === FLANKING CURVED ORBITAL ARCS (ZERO BOXES) ===
        # Left Crescent Wing: ENGINE_LOAD
        wing_r = min(w * 0.30, h * 0.41)
        self._draw_left_load_wing(
            cx, cy, wing_r, w, h, self.displayed["load"], s
        )

        # Right Crescent Wing: COOLANT_TEMP
        self._draw_right_temp_wing(
            cx, cy, wing_r, w, h, self.displayed["coolant"], s
        )

        # === BOTTOM ORBITAL ARC: CONTROL_MODULE_VOLTAGE ===
        self._draw_bottom_voltage_arc(
            cx, h - int(18 * s), w * 0.42, self.displayed["voltage"], s
        )

    def _draw_center_rpm_orb(self, cx, cy, radius, rpm, scale):
        """Draw central SpaceX-style orbital RPM gauge."""
        max_rpm = 8000.0
        start_deg = 225.0
        sweep_deg = 270.0
        arc_w = max(8, int(11 * scale))

        # Inner core disc
        core_r = radius * 0.56
        self.canvas.create_oval(
            cx - core_r, cy - core_r, cx + core_r, cy + core_r,
            fill=BG_COLOR, outline=ORBIT_RING, width=max(1, int(scale)),
        )

        # Track arc
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg,
            extent=sweep_deg,
            style=tk.ARC,
            outline=TRACK_COLOR,
            width=arc_w,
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
                seg_color = get_rpm_color(t_mid * max_rpm, max_rpm)
                tk_start = start_deg - covered - seg_ext
                self.canvas.create_arc(
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    start=tk_start,
                    extent=seg_ext + 0.8,
                    style=tk.ARC,
                    outline=seg_color,
                    width=arc_w,
                )
                covered += seg_ext

        # Radial ticks & numbers (0..8)
        tick_outer = radius - arc_w * 0.65
        for i in range(17):
            frac = i / 16.0
            rad = math.radians(start_deg - frac * sweep_deg)
            is_major = (i % 2 == 0)
            tick_len = int((6 if is_major else 3) * scale)
            tick_inner = tick_outer - tick_len
            x1 = cx + math.cos(rad) * tick_inner
            y1 = cy - math.sin(rad) * tick_inner
            x2 = cx + math.cos(rad) * tick_outer
            y2 = cy - math.sin(rad) * tick_outer
            tick_col = get_rpm_color(frac * max_rpm, max_rpm) if is_major else TEXT_MUTED
            self.canvas.create_line(x1, y1, x2, y2, fill=tick_col, width=max(1, int(scale)))

            if is_major:
                lr = tick_inner - int(9 * scale)
                self.canvas.create_text(
                    cx + math.cos(rad) * lr,
                    cy - math.sin(rad) * lr,
                    text=str(i // 2),
                    fill=TEXT_PRIMARY if frac * max_rpm <= rpm_clamped else TEXT_MUTED,
                    font=("DejaVu Sans", max(6, int(7.5 * scale)), "bold"),
                )

        # Glowing orbital pointer dot on the ring
        tip_rad = math.radians(start_deg - active_sweep)
        tx = cx + math.cos(tip_rad) * radius
        ty = cy - math.sin(tip_rad) * radius
        rpm_color = get_rpm_color(rpm_clamped, max_rpm)
        dot_r = max(4, int(5.5 * scale))
        self.canvas.create_oval(
            tx - dot_r, ty - dot_r, tx + dot_r, ty + dot_r,
            fill="#ffffff", outline=rpm_color, width=max(2, int(2.2 * scale)),
        )

        # Clean centered RPM readout
        self.canvas.create_text(
            cx,
            cy - int(4 * scale),
            text=f"{int(round(rpm_clamped))}",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(16, int(21 * scale)), "bold"),
        )
        self.canvas.create_text(
            cx,
            cy + int(17 * scale),
            text="RPM",
            fill=rpm_color,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

    def _draw_left_load_wing(self, cx, cy, wing_r, w, h, load, scale):
        """Draw ENGINE_LOAD as a curved left orbital crescent arc (no box)."""
        load_clamped = max(0.0, min(100.0, load))
        color = get_load_color(load_clamped)
        arc_w = max(7, int(9 * scale))

        # Left crescent arc: from 230 deg (bottom-left) clockwise to 130 deg (top-left) => -100 deg
        # In Tk (CCW from 3 o'clock): start=130, extent=100 spans top-left to bottom-left
        start_deg = 230.0
        sweep_deg = 100.0
        self.canvas.create_arc(
            cx - wing_r, cy - wing_r, cx + wing_r, cy + wing_r,
            start=130.0,
            extent=sweep_deg,
            style=tk.ARC,
            outline=TRACK_COLOR,
            width=arc_w,
        )

        active_ext = (load_clamped / 100.0) * sweep_deg
        if active_ext > 0.5:
            # Fill upward from bottom-left (230 deg) toward top-left (130 deg)
            self.canvas.create_arc(
                cx - wing_r, cy - wing_r, cx + wing_r, cy + wing_r,
                start=start_deg - active_ext,
                extent=active_ext,
                style=tk.ARC,
                outline=color,
                width=arc_w,
            )

        # Floating telemetry readout positioned outside left crescent arc
        lx = cx - wing_r - int(16 * scale)
        self.canvas.create_text(
            lx,
            cy - int(22 * scale),
            text="THRUST",
            anchor="e",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self.canvas.create_text(
            lx,
            cy,
            text=f"{load_clamped:.0f}%",
            anchor="e",
            fill=color,
            font=("DejaVu Sans", max(15, int(18 * scale)), "bold"),
        )
        tag = "OVERLOAD" if load_clamped > 75 else "IMPULSE" if load_clamped > 50 else "CRUISE"
        self.canvas.create_text(
            lx,
            cy + int(20 * scale),
            text=tag,
            anchor="e",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_right_temp_wing(self, cx, cy, wing_r, w, h, temp, scale):
        """Draw COOLANT_TEMP as a curved right orbital crescent arc (no box)."""
        color = get_coolant_color(temp)
        arc_w = max(7, int(9 * scale))

        # Right crescent arc: from -50 deg (bottom-right) CCW to +50 deg (top-right) => 100 deg
        sweep_deg = 100.0
        self.canvas.create_arc(
            cx - wing_r, cy - wing_r, cx + wing_r, cy + wing_r,
            start=-50.0,
            extent=sweep_deg,
            style=tk.ARC,
            outline=TRACK_COLOR,
            width=arc_w,
        )

        ratio = max(0.0, min(1.0, temp / 130.0))
        active_ext = ratio * sweep_deg
        if active_ext > 0.5:
            self.canvas.create_arc(
                cx - wing_r, cy - wing_r, cx + wing_r, cy + wing_r,
                start=-50.0,
                extent=active_ext,
                style=tk.ARC,
                outline=color,
                width=arc_w,
            )

        # Floating telemetry readout positioned outside right crescent arc
        rx = cx + wing_r + int(16 * scale)
        self.canvas.create_text(
            rx,
            cy - int(22 * scale),
            text="CORE TEMP",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self.canvas.create_text(
            rx,
            cy,
            text=f"{temp:.0f}°C",
            anchor="w",
            fill=color,
            font=("DejaVu Sans", max(15, int(18 * scale)), "bold"),
        )
        tag = "CRITICAL" if temp > 100 else "WARM" if temp > 75 else "NOMINAL"
        self.canvas.create_text(
            rx,
            cy + int(20 * scale),
            text=tag,
            anchor="w",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_bottom_voltage_arc(self, cx, y_base, half_w, voltage, scale):
        """Draw CONTROL_MODULE_VOLTAGE as a floating lower orbital energy bar."""
        color = get_voltage_color(voltage)
        tag = "LOW" if voltage < 11.0 else "WARN" if voltage < 12.0 else "NOMINAL"

        # Floating text above bar
        self.canvas.create_text(
            cx,
            y_base - int(12 * scale),
            text=f"BATT VOLTAGE   {voltage:.2f}V   [{tag}]",
            fill=color,
            font=("DejaVu Sans", max(7, int(8.5 * scale)), "bold"),
        )

        # Sleek thin orbital energy bar
        bar_h = max(4, int(5 * scale))
        x1 = cx - half_w
        x2 = cx + half_w
        self.canvas.create_rectangle(
            x1, y_base - bar_h / 2, x2, y_base + bar_h / 2,
            fill=TRACK_COLOR, outline="",
        )
        ratio = max(0.0, min(1.0, (voltage - 8.0) / 8.0))
        fill_w = (x2 - x1) * ratio
        if fill_w > 2:
            self.canvas.create_rectangle(
                x1, y_base - bar_h / 2, x1 + fill_w, y_base + bar_h / 2,
                fill=color, outline="",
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

        # Animate gauges and gentle orbital satellite drift
        self._animate_step(dt)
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