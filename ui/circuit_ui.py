import json
import math
import queue
import threading
import time
import tkinter as tk


# Motherboard / PCB Hardware palette
PCB_BG = "#061310"
PCB_TRACE = "#0e3329"
PCB_TRACE_GOLD = "#473b16"
CHIP_BODY = "#0c1418"
CHIP_DIE = "#132026"
CHIP_BORDER = "#2a3f4a"
GOLD_PIN = "#eab308"
SILK_WHITE = "#cbd5e1"
SILK_MUTED = "#64748b"
TRACK_COLOR = "#111c21"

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
        self.root.title("OBD-II Motherboard Telemetry")
        self.root.configure(bg=PCB_BG)
        self.root.geometry("480x320")
        self.root.minsize(480, 320)

        self.is_fullscreen = False
        self.root.bind("<Escape>", lambda e: self.root.quit())
        self.root.bind("<F11>", self.toggle_fullscreen)

        # Queue for receiving data from OBD reader thread (unchanged input API)
        self.data_queue = queue.Queue(maxsize=1)

        # Latest parsed sensor targets
        self.elm_version = "N/A"
        self.connection_status = "POST..."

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

        # Fan blade rotation angle (radians)
        self.fan_angle = 0.0

        # Responsive dimensions
        self.width = 480
        self.height = 320
        self.needs_redraw = True
        self.last_frame_time = time.perf_counter()

        # Main canvas
        self.canvas = tk.Canvas(
            root, bg=PCB_BG, highlightthickness=0, bd=0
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

        self.connection_status = "BT_GOOD"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent smoothing + fan rotation."""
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

        # Rotate GPU fan proportional to RPM (capped visually so blades stay legible)
        spin_speed = 1.5 + (self.displayed["rpm"] / 8000.0) * 14.0
        self.fan_angle = (self.fan_angle + spin_speed * dt) % (2.0 * math.pi)
        return moving

    def _draw_pcb_backdrop(self, w, h, s):
        """Draw routed copper/gold PCB traces, solder vias, and corner mounting holes."""
        # 45-degree routed copper buses
        trace_paths = [
            [(0, h * 0.25), (w * 0.12, h * 0.25), (w * 0.18, h * 0.35), (w * 0.45, h * 0.35)],
            [(0, h * 0.29), (w * 0.11, h * 0.29), (w * 0.17, h * 0.39), (w * 0.45, h * 0.39)],
            [(w * 0.48, h * 0.50), (w * 0.56, h * 0.50), (w * 0.60, h * 0.42), (w, h * 0.42)],
            [(w * 0.48, h * 0.54), (w * 0.55, h * 0.54), (w * 0.59, h * 0.64), (w, h * 0.64)],
            [(w * 0.25, 0), (w * 0.25, h * 0.15), (w * 0.32, h * 0.22), (w * 0.32, h)],
            [(w * 0.72, 0), (w * 0.72, h * 0.22), (w * 0.66, h * 0.28), (w * 0.66, h)],
        ]
        for pts in trace_paths:
            flat = [c for p in pts for c in p]
            self.canvas.create_line(flat, fill=PCB_TRACE, width=max(1, int(2 * s)))
            # Solder via at end
            vx, vy = pts[1]
            vr = max(2, int(2.5 * s))
            self.canvas.create_oval(
                vx - vr, vy - vr, vx + vr, vy + vr,
                fill=PCB_BG, outline=PCB_TRACE_GOLD, width=1,
            )

        # 4 corner PCB mounting holes
        mh_off = int(9 * s)
        mh_r = max(3, int(4 * s))
        for mx, my in (
            (mh_off, mh_off),
            (w - mh_off, mh_off),
            (mh_off, h - mh_off),
            (w - mh_off, h - mh_off),
        ):
            self.canvas.create_oval(
                mx - mh_r, my - mh_r, mx + mh_r, my + mh_r,
                fill=PCB_BG, outline=GOLD_PIN, width=max(1, int(1.5 * s)),
            )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        self._draw_pcb_backdrop(w, h, s)

        pad = max(14, int(16 * s))
        header_h = max(22, int(24 * s))

        # === TOP BIOS / CHIPSET HEADER BAR ===
        pwr_ok = "GOOD" in self.connection_status
        led_col = COLOR_GREEN if pwr_ok else COLOR_YELLOW
        led_r = max(3, int(3.5 * s))
        hy = pad / 2 + header_h / 2

        self.canvas.create_text(
            pad + int(6 * s),
            hy,
            text="SYS_BOARD // OBD-II",
            anchor="w",
            fill=SILK_WHITE,
            font=("DejaVu Sans Mono", max(8, int(9 * s)), "bold"),
        )

        # PWR_GOOD LED
        lx = w * 0.52
        self.canvas.create_oval(
            lx - led_r, hy - led_r, lx + led_r, hy + led_r,
            fill=led_col, outline="",
        )
        self.canvas.create_text(
            lx + int(7 * s),
            hy,
            text=self.connection_status,
            anchor="w",
            fill=led_col,
            font=("DejaVu Sans Mono", max(7, int(8 * s)), "bold"),
        )

        # BIOS / ELM chip label
        self.canvas.create_text(
            w - pad - int(6 * s),
            hy,
            text=f"{self.elm_version}",
            anchor="e",
            fill=GOLD_PIN,
            font=("DejaVu Sans Mono", max(7, int(8 * s)), "bold"),
        )

        # === MAIN MOTHERBOARD COMPONENT LAYOUT ===
        top_y = pad / 2 + header_h + int(6 * s)
        bot_y = h - pad
        content_h = bot_y - top_y
        gap = max(8, int(10 * s))

        # Left 46%: GPU / System Cooling Fan (RPM 0..8000, Blue->Yellow->Red)
        left_w = int((w - 2 * pad - gap) * 0.46)
        self._draw_gpu_fan_module(
            pad, top_y, left_w, content_h, self.displayed["rpm"], s
        )

        # Right 54%: Top = CPU Processor Die (ENGINE_LOAD), Bottom = Heatsink (COOLANT) + RAM DIMMs (VOLTAGE)
        right_x = pad + left_w + gap
        right_w = w - right_x - pad

        cpu_h = int((content_h - gap) * 0.48)
        bot_row_y = top_y + cpu_h + gap
        bot_row_h = content_h - gap - cpu_h

        # 1. CPU Processor Socket: ENGINE_LOAD
        self._draw_cpu_processor(
            right_x, top_y, right_w, cpu_h, self.displayed["load"], s
        )

        # Bottom-right split: Heatsink (Coolant) + RAM DIMM Slots (Voltage)
        half_w = (right_w - gap) / 2.0
        self._draw_heatsink_temp(
            right_x, bot_row_y, half_w, bot_row_h, self.displayed["coolant"], s
        )
        self._draw_ram_voltage(
            right_x + half_w + gap, bot_row_y, half_w, bot_row_h, self.displayed["voltage"], s
        )

    def _draw_gpu_fan_module(self, x, y, w, h, rpm, scale):
        """Draw RPM as a spinning GPU cooler fan inside a PCB shroud."""
        rpm_clamped = max(0.0, min(8000.0, rpm))
        rpm_color = get_rpm_color(rpm_clamped, 8000.0)

        # PCB silkscreen label
        self.canvas.create_text(
            x + int(4 * scale),
            y + int(6 * scale),
            text="FAN1 // RPM",
            anchor="w",
            fill=SILK_WHITE,
            font=("DejaVu Sans Mono", max(7, int(7.5 * scale)), "bold"),
        )

        cx = x + w / 2
        cy = y + h * 0.50
        radius = min(w * 0.41, h * 0.36)
        arc_w = max(7, int(10 * scale))

        # Fan shroud outer housing
        shroud_r = radius + arc_w * 0.8
        self.canvas.create_oval(
            cx - shroud_r, cy - shroud_r, cx + shroud_r, cy + shroud_r,
            fill=CHIP_BODY, outline=CHIP_BORDER, width=max(1, int(1.5 * scale)),
        )

        # Rotating 7-blade fan inside shroud
        blade_r_outer = radius - arc_w * 0.65
        blade_r_inner = radius * 0.26
        num_blades = 7
        for i in range(num_blades):
            a0 = self.fan_angle + i * (2 * math.pi / num_blades)
            a1 = a0 + 0.38
            a2 = a0 + 0.58
            pts = [
                cx + math.cos(a0) * blade_r_inner, cy + math.sin(a0) * blade_r_inner,
                cx + math.cos(a1) * blade_r_outer, cy + math.sin(a1) * blade_r_outer,
                cx + math.cos(a2) * blade_r_outer, cy + math.sin(a2) * blade_r_outer,
                cx + math.cos(a0 + 0.25) * blade_r_inner, cy + math.sin(a0 + 0.25) * blade_r_inner,
            ]
            self.canvas.create_polygon(pts, fill=CHIP_DIE, outline=CHIP_BORDER, width=1)

        # Center fan motor hub
        hub_r = radius * 0.28
        self.canvas.create_oval(
            cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r,
            fill=CHIP_BODY, outline=rpm_color, width=max(1, int(2 * scale)),
        )

        # RPM Blue -> Yellow -> Red arc around shroud
        start_deg = 225.0
        sweep_deg = 270.0
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg, extent=sweep_deg,
            style=tk.ARC, outline=TRACK_COLOR, width=arc_w,
        )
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
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    start=tk_start, extent=seg_ext + 0.8,
                    style=tk.ARC, outline=seg_col, width=arc_w,
                )
                covered += seg_ext

        # Digital RPM readout below fan
        self.canvas.create_text(
            cx,
            y + h - int(14 * scale),
            text=f"{int(round(rpm_clamped))} RPM",
            fill=rpm_color,
            font=("DejaVu Sans Mono", max(12, int(15 * scale)), "bold"),
        )

    def _draw_cpu_processor(self, x, y, w, h, load, scale):
        """Draw ENGINE_LOAD as a CPU Processor IC with gold pins and multi-core die."""
        load_clamped = max(0.0, min(100.0, load))
        color = get_load_color(load_clamped)

        pin_len = max(4, int(5 * scale))
        ix1 = x + pin_len
        iy1 = y + pin_len
        ix2 = x + w - pin_len
        iy2 = y + h - pin_len

        # Gold IC pins along top & bottom edges
        num_pins_x = 12
        for i in range(num_pins_x):
            px = ix1 + (i + 0.5) * ((ix2 - ix1) / num_pins_x)
            self.canvas.create_line(px, y, px, iy1, fill=GOLD_PIN, width=max(1, int(2 * scale)))
            self.canvas.create_line(px, iy2, px, y + h, fill=GOLD_PIN, width=max(1, int(2 * scale)))

        # Gold IC pins along left & right edges
        num_pins_y = 6
        for i in range(num_pins_y):
            py = iy1 + (i + 0.5) * ((iy2 - iy1) / num_pins_y)
            self.canvas.create_line(x, py, ix1, py, fill=GOLD_PIN, width=max(1, int(2 * scale)))
            self.canvas.create_line(ix2, py, x + w, py, fill=GOLD_PIN, width=max(1, int(2 * scale)))

        # Processor substrate body
        self.canvas.create_rectangle(
            ix1, iy1, ix2, iy2,
            fill=CHIP_BODY, outline=CHIP_BORDER, width=max(1, int(1.5 * scale)),
        )
        # Pin-1 gold corner triangle
        tri = int(7 * scale)
        self.canvas.create_polygon(
            ix1 + 2, iy1 + 2, ix1 + 2 + tri, iy1 + 2, ix1 + 2, iy1 + 2 + tri,
            fill=GOLD_PIN, outline="",
        )

        # Header silkscreen inside CPU
        pad_x = int(10 * scale)
        self.canvas.create_text(
            ix1 + pad_x + int(4 * scale),
            iy1 + int(10 * scale),
            text="U1: CPU_LOAD",
            anchor="w",
            fill=SILK_WHITE,
            font=("DejaVu Sans Mono", max(7, int(7.5 * scale)), "bold"),
        )
        self.canvas.create_text(
            ix2 - pad_x,
            iy1 + int(10 * scale),
            text=f"{load_clamped:.1f}%",
            anchor="e",
            fill=color,
            font=("DejaVu Sans Mono", max(11, int(14 * scale)), "bold"),
        )

        # Silicon Die: 8 Core Blocks (4x2) lighting up with load
        die_x1 = ix1 + pad_x
        die_x2 = ix2 - pad_x
        die_y1 = iy1 + int(22 * scale)
        die_y2 = iy2 - int(8 * scale)
        cols, rows = 4, 2
        cgap = max(3, int(4 * scale))
        cw = (die_x2 - die_x1 - cgap * (cols - 1)) / cols
        ch = (die_y2 - die_y1 - cgap * (rows - 1)) / rows
        lit_cores = int(round((load_clamped / 100.0) * (cols * rows)))

        idx = 0
        for r in range(rows):
            for c in range(cols):
                cx1 = die_x1 + c * (cw + cgap)
                cy1 = die_y1 + r * (ch + cgap)
                is_lit = idx < lit_cores
                self.canvas.create_rectangle(
                    cx1, cy1, cx1 + cw, cy1 + ch,
                    fill=color if is_lit else CHIP_DIE,
                    outline=color if is_lit else CHIP_BORDER,
                    width=1,
                )
                self.canvas.create_text(
                    cx1 + cw / 2, cy1 + ch / 2,
                    text=f"C{idx}",
                    fill=PCB_BG if is_lit else SILK_MUTED,
                    font=("DejaVu Sans Mono", max(6, int(6.5 * scale)), "bold"),
                )
                idx += 1

    def _draw_heatsink_temp(self, x, y, w, h, temp, scale):
        """Draw COOLANT_TEMP as a finned thermal heatsink module."""
        color = get_coolant_color(temp)

        self.canvas.create_rectangle(
            x, y, x + w, y + h,
            fill=CHIP_BODY, outline=CHIP_BORDER, width=max(1, int(1.5 * scale)),
        )

        self.canvas.create_text(
            x + w / 2,
            y + int(10 * scale),
            text="COOLANT: TEMP",
            fill=SILK_WHITE,
            font=("DejaVu Sans Mono", max(6, int(7 * scale)), "bold"),
        )

        # Vertical heatsink fins lighting up bottom-to-top or left-to-right
        fx1 = x + int(10 * scale)
        fx2 = x + w - int(10 * scale)
        fy1 = y + int(20 * scale)
        fy2 = y + h * 0.56
        num_fins = 7
        fgap = max(2, int(3 * scale))
        fw = (fx2 - fx1 - fgap * (num_fins - 1)) / num_fins
        ratio = max(0.0, min(1.0, temp / 130.0))
        lit_fins = int(round(ratio * num_fins))

        for i in range(num_fins):
            x1 = fx1 + i * (fw + fgap)
            is_lit = i < lit_fins
            self.canvas.create_rectangle(
                x1, fy1, x1 + fw, fy2,
                fill=color if is_lit else CHIP_DIE,
                outline=color if is_lit else CHIP_BORDER,
                width=1,
            )

        # Numeric temp + thermal status
        self.canvas.create_text(
            x + w / 2,
            y + h * 0.72,
            text=f"{temp:.0f}°C",
            fill=color,
            font=("DejaVu Sans Mono", max(12, int(15 * scale)), "bold"),
        )
        tag = "THROTTLE" if temp > 100 else "WARM" if temp > 75 else "COOL"
        self.canvas.create_text(
            x + w / 2,
            y + h - int(10 * scale),
            text=f"[{tag}]",
            fill=SILK_MUTED,
            font=("DejaVu Sans Mono", max(6, int(6.5 * scale)), "bold"),
        )

    def _draw_ram_voltage(self, x, y, w, h, voltage, scale):
        """Draw CONTROL_MODULE_VOLTAGE as 4 RAM DIMM sticks with gold contacts."""
        color = get_voltage_color(voltage)

        self.canvas.create_rectangle(
            x, y, x + w, y + h,
            fill=CHIP_BODY, outline=CHIP_BORDER, width=max(1, int(1.5 * scale)),
        )

        self.canvas.create_text(
            x + w / 2,
            y + int(10 * scale),
            text="DIMM: V_BATT",
            fill=SILK_WHITE,
            font=("DejaVu Sans Mono", max(6, int(7 * scale)), "bold"),
        )

        # 4 horizontal RAM sticks stacked in upper-middle area
        rx1 = x + int(10 * scale)
        rx2 = x + w - int(10 * scale)
        ry_top = y + int(20 * scale)
        ry_bot = y + h * 0.56
        num_sticks = 4
        rgap = max(2, int(3 * scale))
        rh = (ry_bot - ry_top - rgap * (num_sticks - 1)) / num_sticks

        ratio = max(0.0, min(1.0, (voltage - 9.0) / 6.0))
        lit_sticks = int(round(ratio * num_sticks))

        for i in range(num_sticks):
            sy1 = ry_top + i * (rh + rgap)
            sy2 = sy1 + rh
            is_lit = (num_sticks - 1 - i) < lit_sticks
            self.canvas.create_rectangle(
                rx1, sy1, rx2, sy2,
                fill=CHIP_DIE, outline=color if is_lit else CHIP_BORDER, width=1,
            )
            # Gold DIMM edge contacts on left & status LED strip inside stick
            self.canvas.create_rectangle(
                rx1 + 2, sy1 + 2, rx1 + int(6 * scale), sy2 - 2,
                fill=GOLD_PIN, outline="",
            )
            if is_lit:
                self.canvas.create_rectangle(
                    rx1 + int(9 * scale), sy1 + 2, rx2 - 2, sy2 - 2,
                    fill=color, outline="",
                )

        # Numeric voltage + status
        self.canvas.create_text(
            x + w / 2,
            y + h * 0.72,
            text=f"{voltage:.2f}V",
            fill=color,
            font=("DejaVu Sans Mono", max(12, int(15 * scale)), "bold"),
        )
        tag = "LOW" if voltage < 11.0 else "WARN" if voltage < 12.0 else "STABLE"
        self.canvas.create_text(
            x + w / 2,
            y + h - int(10 * scale),
            text=f"[{tag}]",
            fill=SILK_MUTED,
            font=("DejaVu Sans Mono", max(6, int(6.5 * scale)), "bold"),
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

        # Animate gauges and spinning GPU fan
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