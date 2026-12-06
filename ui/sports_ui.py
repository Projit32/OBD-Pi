import json
import math
import queue
import threading
import time
import tkinter as tk


# Sports bike TFT cockpit palette
BG_COLOR = "#06080d"
BEZEL_COLOR = "#0d121c"
SURFACE_COLOR = "#111827"
SURFACE_ALT = "#182235"
BORDER_COLOR = "#26334d"
TRACK_COLOR = "#1a2333"
TEXT_PRIMARY = "#f8fafc"
TEXT_SECONDARY = "#94a3b8"
TEXT_MUTED = "#64748b"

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
        self.root.title("OBD-II Moto Console")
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
        self.connection_status = "Waiting for OBD..."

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

        self.connection_status = "ELM327 Connected"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for gauges."""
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

    def _create_chamfer_rect(self, x1, y1, x2, y2, c, **kwargs):
        """Draw an angled motorsport-style chamfered polygon."""
        c = max(2, min(c, (x2 - x1) / 3, (y2 - y1) / 3))
        points = [
            x1 + c, y1,
            x2 - c, y1,
            x2, y1 + c,
            x2, y2 - c,
            x2 - c, y2,
            x1 + c, y2,
            x1, y2 - c,
            x1, y1 + c,
        ]
        return self.canvas.create_polygon(points, **kwargs)

    def _draw_shift_light_bar(self, x1, y1, x2, y2, rpm, scale):
        """Draw sports-bike LED shift-light strip across top bezel."""
        num_leds = 14
        gap = max(2, int(3 * scale))
        total_w = x2 - x1
        led_w = (total_w - gap * (num_leds - 1)) / num_leds
        led_h = y2 - y1
        rpm_ratio = max(0.0, min(1.0, rpm / 8000.0))
        lit_count = int(round(rpm_ratio * num_leds))

        # Subtle redline flash when RPM > 7000
        redline_blink_off = rpm > 7000.0 and int(time.perf_counter() * 8) % 2 == 1

        for i in range(num_leds):
            lx1 = x1 + i * (led_w + gap)
            lx2 = lx1 + led_w
            frac = (i + 1) / num_leds
            led_color = get_rpm_color(frac * 8000.0, 8000.0)
            is_lit = (i < lit_count) and not (redline_blink_off and frac > 0.8)

            fill_col = led_color if is_lit else TRACK_COLOR
            outline_col = led_color if is_lit else BORDER_COLOR

            # Slanted parallelogram LEDs for racing look
            slant = max(2, int(3 * scale))
            pts = [
                lx1 + slant, y1,
                lx2 + slant, y1,
                lx2, y1 + led_h,
                lx1, y1 + led_h,
            ]
            self.canvas.create_polygon(
                pts, fill=fill_col, outline=outline_col, width=max(1, int(scale))
            )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        pad = max(6, int(8 * s))
        outer_chamfer = int(14 * s)

        # Outer TFT cockpit bezel
        self._create_chamfer_rect(
            pad // 2,
            pad // 2,
            w - pad // 2,
            h - pad // 2,
            c=outer_chamfer,
            fill=BEZEL_COLOR,
            outline=BORDER_COLOR,
            width=max(1, int(1.5 * s)),
        )

        # === TOP SHIFT-LIGHT & STATUS STRIP ===
        top_bar_y = pad + int(4 * s)
        shift_h = max(8, int(10 * s))
        shift_x1 = pad + int(12 * s)
        shift_x2 = w - pad - int(12 * s)

        self._draw_shift_light_bar(
            shift_x1,
            top_bar_y,
            shift_x2,
            top_bar_y + shift_h,
            self.displayed["rpm"],
            s,
        )

        # Compact moto status row below shift lights
        status_y = top_bar_y + shift_h + int(11 * s)
        connected = "connect" in self.connection_status.lower()
        status_color = COLOR_GREEN if connected else COLOR_YELLOW
        dot_r = max(3, int(3.5 * s))

        # Left: Connection LED + label
        dot_x = shift_x1 + dot_r
        self.canvas.create_oval(
            dot_x - dot_r,
            status_y - dot_r,
            dot_x + dot_r,
            status_y + dot_r,
            fill=status_color,
            outline="",
        )
        self.canvas.create_text(
            dot_x + int(8 * s),
            status_y,
            text=self.connection_status.upper(),
            anchor="w",
            fill=status_color,
            font=("DejaVu Sans", max(7, int(7.5 * s)), "bold"),
        )

        # Center: Moto Console Tag
        self.canvas.create_text(
            w / 2,
            status_y,
            text="RACE TFT",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(7, int(7.5 * s)), "bold"),
        )

        # Right: ELM Version
        self.canvas.create_text(
            shift_x2,
            status_y,
            text=f"ELM {self.elm_version}",
            anchor="e",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * s)), "bold"),
        )

        # === MAIN INSTRUMENT CLUSTER ===
        content_top = status_y + int(12 * s)
        content_bottom = h - pad - int(6 * s)
        content_h = content_bottom - content_top
        gap = max(6, int(8 * s))

        left_x1 = pad + int(6 * s)
        left_w = int((w - 2 * left_x1 - gap) * 0.54)
        right_x = left_x1 + left_w + gap
        right_w = w - right_x - left_x1

        # Left Cockpit Pod: Round Superbike Tachometer
        self._create_chamfer_rect(
            left_x1,
            content_top,
            left_x1 + left_w,
            content_bottom,
            c=int(12 * s),
            fill=SURFACE_COLOR,
            outline=BORDER_COLOR,
            width=max(1, int(s)),
        )
        self._draw_rpm_dial(
            cx=left_x1 + left_w / 2,
            cy=content_top + content_h / 2 + int(4 * s),
            radius=min(left_w, content_h) * 0.43,
            rpm=self.displayed["rpm"],
            scale=s,
        )

        # Right Telemetry Stack: 3 Angled Sports Bike Pods
        pod_h = (content_h - 2 * gap) / 3.0

        # 1. Engine Load
        load_val = self.displayed["load"]
        load_color = get_load_color(load_val)
        self._draw_moto_pod(
            x=right_x,
            y=content_top,
            w=right_w,
            h=pod_h,
            title="ENG LOAD",
            value_text=f"{load_val:.0f}%",
            ratio=load_val / 100.0,
            color=load_color,
            status_text="PEAK" if load_val > 75 else "SPORT" if load_val > 50 else "CRUISE",
            scale=s,
            segmented=True,
        )

        # 2. Coolant Temp
        cool_val = self.displayed["coolant"]
        cool_color = get_coolant_color(cool_val)
        self._draw_moto_pod(
            x=right_x,
            y=content_top + pod_h + gap,
            w=right_w,
            h=pod_h,
            title="COOLANT",
            value_text=f"{cool_val:.0f}°C",
            ratio=max(0.0, min(1.0, cool_val / 130.0)),
            color=cool_color,
            status_text="HOT" if cool_val > 100 else "WARM" if cool_val > 75 else "COOL",
            scale=s,
            segmented=True,
        )

        # 3. Control Module Voltage
        volt_val = self.displayed["voltage"]
        volt_color = get_voltage_color(volt_val)
        self._draw_moto_pod(
            x=right_x,
            y=content_top + 2 * (pod_h + gap),
            w=right_w,
            h=pod_h,
            title="BATTERY",
            value_text=f"{volt_val:.2f}V",
            ratio=max(0.0, min(1.0, (volt_val - 8.0) / 8.0)),
            color=volt_color,
            status_text="LOW" if volt_val < 11.0 else "WARN" if volt_val < 12.0 else "OK",
            scale=s,
            segmented=False,
        )

    def _draw_rpm_dial(self, cx, cy, radius, rpm, scale):
        """Draw a sports-bike round tachometer (0..8000) with blue->yellow->red arc."""
        max_rpm = 8000.0
        start_deg = 225.0
        sweep_deg = 270.0
        arc_width = max(9, int(14 * scale))

        # Outer thin metallic ring
        ring_r = radius + arc_width * 0.65
        self.canvas.create_oval(
            cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r,
            outline=BORDER_COLOR, width=max(1, int(scale)),
        )

        # Background track arc
        self.canvas.create_arc(
            cx - radius,
            cy - radius,
            cx + radius,
            cy + radius,
            start=start_deg - sweep_deg,
            extent=sweep_deg,
            style=tk.ARC,
            outline=TRACK_COLOR,
            width=arc_width,
        )

        # Subtle redline zone marker on track (6500..8000 RPM)
        red_start_frac = 6500.0 / max_rpm
        red_sweep = (1.0 - red_start_frac) * sweep_deg
        self.canvas.create_arc(
            cx - radius,
            cy - radius,
            cx + radius,
            cy + radius,
            start=start_deg - sweep_deg,
            extent=red_sweep,
            style=tk.ARC,
            outline="#3b161e",
            width=arc_width,
        )

        # Active colored arc segments (Blue -> Yellow -> Red)
        rpm_clamped = max(0.0, min(max_rpm, rpm))
        active_sweep = (rpm_clamped / max_rpm) * sweep_deg
        step_deg = 4.0
        if active_sweep > 0.5:
            covered = 0.0
            while covered < active_sweep:
                seg_ext = min(step_deg, active_sweep - covered)
                t_mid = (covered + seg_ext * 0.5) / sweep_deg
                seg_color = get_rpm_color(t_mid * max_rpm, max_rpm)
                tk_start = start_deg - covered - seg_ext
                self.canvas.create_arc(
                    cx - radius,
                    cy - radius,
                    cx + radius,
                    cy + radius,
                    start=tk_start,
                    extent=seg_ext + 0.6,
                    style=tk.ARC,
                    outline=seg_color,
                    width=arc_width,
                )
                covered += seg_ext

        # Tick marks and scale labels (0..8)
        tick_outer = radius - arc_width * 0.62
        for i in range(17):
            frac = i / 16.0
            angle_deg = start_deg - frac * sweep_deg
            rad = math.radians(angle_deg)
            is_major = (i % 2 == 0)
            tick_len = int((8 if is_major else 4) * scale)
            tick_inner = tick_outer - tick_len

            x1 = cx + math.cos(rad) * tick_inner
            y1 = cy - math.sin(rad) * tick_inner
            x2 = cx + math.cos(rad) * tick_outer
            y2 = cy - math.sin(rad) * tick_outer

            tick_color = get_rpm_color(frac * max_rpm, max_rpm) if is_major else TEXT_MUTED
            self.canvas.create_line(
                x1, y1, x2, y2,
                fill=tick_color,
                width=max(1, int((2.2 if is_major else 1) * scale)),
            )

            if is_major:
                label_r = tick_inner - int(11 * scale)
                lx = cx + math.cos(rad) * label_r
                ly = cy - math.sin(rad) * label_r
                self.canvas.create_text(
                    lx,
                    ly,
                    text=str(i // 2),
                    fill=TEXT_PRIMARY if frac * max_rpm <= rpm_clamped else TEXT_SECONDARY,
                    font=("DejaVu Sans", max(7, int(8.5 * scale)), "bold"),
                )

        # Racing needle
        needle_angle = math.radians(start_deg - active_sweep)
        needle_len = radius - arc_width * 0.78
        tail_len = int(13 * scale)
        perp_angle = needle_angle + math.pi / 2.0
        half_base = max(2.0, 3.5 * scale)

        tip_x = cx + math.cos(needle_angle) * needle_len
        tip_y = cy - math.sin(needle_angle) * needle_len
        base_cx = cx - math.cos(needle_angle) * tail_len
        base_cy = cy + math.sin(needle_angle) * tail_len

        p1x = base_cx + math.cos(perp_angle) * half_base
        p1y = base_cy - math.sin(perp_angle) * half_base
        p2x = base_cx - math.cos(perp_angle) * half_base
        p2y = base_cy + math.sin(perp_angle) * half_base

        rpm_color = get_rpm_color(rpm_clamped, max_rpm)
        self.canvas.create_polygon(
            tip_x, tip_y, p1x, p1y, p2x, p2y,
            fill=rpm_color,
            outline="",
        )

        # Center hub
        hub_r = max(5, int(7.5 * scale))
        self.canvas.create_oval(
            cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r,
            fill=SURFACE_ALT, outline=rpm_color, width=max(1, int(2 * scale)),
        )

        # Digital RPM readout at bottom center of dial
        self.canvas.create_text(
            cx,
            cy + radius * 0.48,
            text=f"{int(round(rpm_clamped))}",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(14, int(19 * scale)), "bold"),
        )
        self.canvas.create_text(
            cx,
            cy + radius * 0.75,
            text="x1000 RPM",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_moto_pod(self, x, y, w, h, title, value_text, ratio, color, status_text, scale, segmented=True):
        """Draw an angled motorsport telemetry pod with segmented or continuous bar."""
        self._create_chamfer_rect(
            x, y, x + w, y + h,
            c=int(9 * scale),
            fill=SURFACE_COLOR,
            outline=BORDER_COLOR,
            width=max(1, int(scale)),
        )

        # Left accent stripe
        stripe_w = max(2, int(3 * scale))
        self.canvas.create_rectangle(
            x + int(2 * scale),
            y + int(9 * scale),
            x + int(2 * scale) + stripe_w,
            y + h - int(9 * scale),
            fill=color,
            outline="",
        )

        pad_x = int(12 * scale)
        pad_y = int(8 * scale)

        # Title (top-left)
        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(5 * scale),
            text=title,
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Status badge (top-right)
        badge_w = int(48 * scale)
        badge_h = int(15 * scale)
        bx2 = x + w - pad_x + int(2 * scale)
        bx1 = bx2 - badge_w
        by1 = y + pad_y - int(2 * scale)
        by2 = by1 + badge_h
        self._create_chamfer_rect(
            bx1, by1, bx2, by2,
            c=int(4 * scale),
            fill=SURFACE_ALT,
            outline=color,
            width=max(1, int(scale)),
        )
        self.canvas.create_text(
            (bx1 + bx2) / 2,
            (by1 + by2) / 2,
            text=status_text,
            fill=color,
            font=("DejaVu Sans", max(6, int(6.8 * scale)), "bold"),
        )

        # Big numeric value
        self.canvas.create_text(
            x + pad_x,
            y + h * 0.50,
            text=value_text,
            anchor="w",
            fill=color,
            font=("DejaVu Sans", max(14, int(17 * scale)), "bold"),
        )

        # Progress bar at bottom
        bar_x1 = x + pad_x
        bar_x2 = x + w - pad_x + int(2 * scale)
        bar_h = max(6, int(8 * scale))
        bar_y2 = y + h - pad_y
        bar_y1 = bar_y2 - bar_h
        clamped_ratio = max(0.0, min(1.0, ratio))

        if segmented:
            num_segs = 12
            seg_gap = max(2, int(2.5 * scale))
            seg_w = (bar_x2 - bar_x1 - seg_gap * (num_segs - 1)) / num_segs
            lit_segs = int(round(clamped_ratio * num_segs))
            slant = max(2, int(2.5 * scale))

            for i in range(num_segs):
                sx1 = bar_x1 + i * (seg_w + seg_gap)
                sx2 = sx1 + seg_w
                pts = [
                    sx1 + slant, bar_y1,
                    sx2 + slant, bar_y1,
                    sx2, bar_y2,
                    sx1, bar_y2,
                ]
                self.canvas.create_polygon(
                    pts,
                    fill=color if i < lit_segs else TRACK_COLOR,
                    outline="",
                )
        else:
            self.canvas.create_rectangle(
                bar_x1, bar_y1, bar_x2, bar_y2,
                fill=TRACK_COLOR, outline="",
            )
            fill_w = (bar_x2 - bar_x1) * clamped_ratio
            if fill_w > 2:
                self.canvas.create_rectangle(
                    bar_x1, bar_y1, bar_x1 + fill_w, bar_y2,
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

        # Force redraw during redline blink (> 7000 RPM) as well as smooth transitions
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
            # Fallback demo sweep when sample.json is unavailable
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