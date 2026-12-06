from collections import deque
import json
import math
import queue
import threading
import time
import tkinter as tk


# iOS Light & Glossy palette (Apple HIG inspired)
BG_COLOR = "#eef2f8"
CARD_SHADOW = "#d8e0ec"
CARD_BG = "#ffffff"
CARD_GLOSS = "#f8fbff"
CARD_BORDER = "#e2e8f0"
TRACK_COLOR = "#e5e9f2"
PILL_BG = "#f1f5f9"

TEXT_PRIMARY = "#1c1c1e"
TEXT_SECONDARY = "#6e6e73"
TEXT_MUTED = "#8e8e93"

# Vivid iOS semantic colors (high-contrast on light glossy cards)
COLOR_BLUE = "#007aff"
COLOR_YELLOW = "#e59400"
COLOR_RED = "#ff3b30"
COLOR_GREEN = "#28cd41"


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
        self.root.title("OBD-II iOS Console")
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

        # History buffers for iOS-style live graphs
        self.rpm_history = deque([0.0] * 32, maxlen=32)
        self.load_history = deque([0.0] * 24, maxlen=24)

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
        load_val = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))

        self.targets["rpm"] = rpm_val
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = load_val

        self.rpm_history.append(rpm_val)
        self.load_history.append(load_val)
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for iOS gauges."""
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

    def _draw_glossy_card(self, x, y, w, h, r, scale):
        """Draw an elevated light iOS card with soft shadow and subtle top gloss."""
        shadow_off = max(2, int(2.5 * scale))
        # Soft drop shadow
        self._create_rounded_rect(
            x + 1, y + shadow_off,
            x + w + 1, y + h + shadow_off,
            r=r,
            fill=CARD_SHADOW,
            outline="",
        )
        # Main white card body
        self._create_rounded_rect(
            x, y, x + w, y + h,
            r=r,
            fill=CARD_BG,
            outline=CARD_BORDER,
            width=max(1, int(scale)),
        )
        # Subtle glossy top highlight band
        gloss_h = max(8, min(h * 0.28, int(22 * scale)))
        self._create_rounded_rect(
            x + int(2 * scale), y + int(2 * scale),
            x + w - int(2 * scale), y + gloss_h,
            r=max(4, r - 2),
            fill=CARD_GLOSS,
            outline="",
        )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        pad = max(8, int(10 * s))
        header_h = max(26, int(28 * s))

        # === iOS TOP STATUS PILL BAR ===
        self._draw_glossy_card(pad, pad // 2, w - 2 * pad, header_h, r=int(12 * s), scale=s)

        cy_hdr = pad // 2 + header_h / 2
        self.canvas.create_text(
            pad + int(12 * s),
            cy_hdr,
            text="Vehicle Telemetry",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(9, int(10 * s)), "bold"),
        )

        # Center connection pill
        connected = self.connection_status == "Connected"
        pill_col = COLOR_GREEN if connected else COLOR_YELLOW
        dot_r = max(3, int(3.5 * s))
        dot_x = w * 0.56
        self.canvas.create_oval(
            dot_x - dot_r, cy_hdr - dot_r, dot_x + dot_r, cy_hdr + dot_r,
            fill=pill_col, outline="",
        )
        self.canvas.create_text(
            dot_x + int(7 * s),
            cy_hdr,
            text=self.connection_status,
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )

        # Right: ELM Version
        self.canvas.create_text(
            w - pad - int(12 * s),
            cy_hdr,
            text=self.elm_version,
            anchor="e",
            fill=COLOR_BLUE,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )

        # === MAIN CONTENT GRID ===
        content_top = pad // 2 + header_h + pad
        content_h = h - content_top - pad
        gap = pad

        left_w = int((w - 2 * pad - gap) * 0.48)
        right_x = pad + left_w + gap
        right_w = w - right_x - pad

        # Left Card: iOS Activity Ring RPM + Live Sparkline
        self._draw_glossy_card(pad, content_top, left_w, content_h, r=int(16 * s), scale=s)
        self._draw_ios_rpm_card(
            x=pad,
            y=content_top,
            w=left_w,
            h=content_h,
            rpm=self.displayed["rpm"],
            scale=s,
        )

        # Right Column: 3 Glossy iOS Widget Cards
        card_h = (content_h - 2 * gap) / 3.0

        # 1. Engine Load (with glossy capsule bar + mini sparkline)
        load_val = self.displayed["load"]
        self._draw_ios_load_card(
            x=right_x,
            y=content_top,
            w=right_w,
            h=card_h,
            load=load_val,
            scale=s,
        )

        # 2. Coolant Temp (with iOS Weather-style range bar + indicator dot)
        cool_val = self.displayed["coolant"]
        self._draw_ios_temp_card(
            x=right_x,
            y=content_top + card_h + gap,
            w=right_w,
            h=card_h,
            temp=cool_val,
            scale=s,
        )

        # 3. Control Module Voltage (with glossy iOS battery capsule)
        volt_val = self.displayed["voltage"]
        self._draw_ios_voltage_card(
            x=right_x,
            y=content_top + 2 * (card_h + gap),
            w=right_w,
            h=card_h,
            voltage=volt_val,
            scale=s,
        )

    def _draw_ios_rpm_card(self, x, y, w, h, rpm, scale):
        """Draw Apple Fitness-inspired RPM ring with rounded caps + live sparkline."""
        pad_x = int(12 * scale)
        pad_y = int(10 * scale)

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(4 * scale),
            text="ENGINE RPM",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        rpm_clamped = max(0.0, min(8000.0, rpm))
        rpm_color = get_rpm_color(rpm_clamped, 8000.0)

        # Activity Ring in upper-middle area
        ring_area_h = h * 0.64
        cx = x + w / 2
        cy = y + pad_y + int(12 * scale) + ring_area_h * 0.48
        radius = min(w * 0.34, ring_area_h * 0.42)
        arc_w = max(10, int(14 * scale))

        # Soft background ring
        start_deg = 225.0
        sweep_deg = 270.0
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg,
            extent=sweep_deg,
            style=tk.ARC,
            outline=TRACK_COLOR,
            width=arc_w,
        )

        # Rounded caps on track
        for deg in (start_deg, start_deg - sweep_deg):
            rad = math.radians(deg)
            kx = cx + math.cos(rad) * radius
            ky = cy - math.sin(rad) * radius
            kr = arc_w / 2
            self.canvas.create_oval(
                kx - kr, ky - kr, kx + kr, ky + kr,
                fill=TRACK_COLOR, outline="",
            )

        # Active gradient arc (Blue -> Yellow -> Red)
        active_sweep = (rpm_clamped / 8000.0) * sweep_deg
        step_deg = 4.0
        if active_sweep > 0.5:
            covered = 0.0
            while covered < active_sweep:
                seg_ext = min(step_deg, active_sweep - covered)
                t_mid = (covered + seg_ext * 0.5) / sweep_deg
                seg_color = get_rpm_color(t_mid * 8000.0, 8000.0)
                tk_start = start_deg - covered - seg_ext
                self.canvas.create_arc(
                    cx - radius, cy - radius, cx + radius, cy + radius,
                    start=tk_start,
                    extent=seg_ext + 0.6,
                    style=tk.ARC,
                    outline=seg_color,
                    width=arc_w,
                )
                covered += seg_ext

            # Glossy rounded cap at start & tip of active arc
            for deg, col in ((start_deg, COLOR_BLUE), (start_deg - active_sweep, rpm_color)):
                rad = math.radians(deg)
                kx = cx + math.cos(rad) * radius
                ky = cy - math.sin(rad) * radius
                kr = arc_w / 2
                self.canvas.create_oval(
                    kx - kr, ky - kr, kx + kr, ky + kr,
                    fill=col, outline="",
                )
            # Glossy white dot on tip like Apple Activity ring
            tip_rad = math.radians(start_deg - active_sweep)
            tx = cx + math.cos(tip_rad) * radius
            ty = cy - math.sin(tip_rad) * radius
            tr = max(2, arc_w * 0.22)
            self.canvas.create_oval(
                tx - tr, ty - tr, tx + tr, ty + tr,
                fill="#ffffff", outline="",
            )

        # Center RPM value
        self.canvas.create_text(
            cx,
            cy - int(4 * scale),
            text=f"{int(round(rpm_clamped))}",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(16, int(21 * scale)), "bold"),
        )
        self.canvas.create_text(
            cx,
            cy + int(16 * scale),
            text="RPM",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        # Bottom iOS Health-style Live Sparkline Graph
        gx1 = x + pad_x
        gx2 = x + w - pad_x
        gy2 = y + h - pad_y
        gy1 = y + h * 0.76
        if gy2 > gy1 + 10:
            self._draw_sparkline(gx1, gy1, gx2, gy2, list(self.rpm_history), 8000.0, rpm_color, scale)

    def _draw_sparkline(self, x1, y1, x2, y2, values, max_val, color, scale):
        """Draw an iOS Health-style smooth area + line sparkline graph."""
        n = len(values)
        if n < 2:
            return
        step_x = (x2 - x1) / (n - 1)
        pts = []
        for i, v in enumerate(values):
            px = x1 + i * step_x
            frac = max(0.0, min(1.0, v / max_val))
            py = y2 - frac * (y2 - y1)
            pts.append((px, py))

        # Soft tinted area fill under curve
        area_pts = [(x1, y2)] + pts + [(x2, y2)]
        flat_area = [coord for pt in area_pts for coord in pt]
        self.canvas.create_polygon(
            flat_area, fill=lighten_color(color, 0.80), outline=""
        )

        # Crisp line on top
        flat_line = [coord for pt in pts for coord in pt]
        self.canvas.create_line(
            flat_line, fill=color, width=max(1.5, int(2 * scale)), smooth=True
        )

        # End indicator dot
        lx, ly = pts[-1]
        dr = max(2.5, int(3 * scale))
        self.canvas.create_oval(
            lx - dr, ly - dr, lx + dr, ly + dr,
            fill=color, outline="#ffffff", width=max(1, int(scale)),
        )

    def _draw_pill_badge(self, x_right, y_center, text, color, scale):
        bw = int(52 * scale)
        bh = int(16 * scale)
        bx2 = x_right
        bx1 = bx2 - bw
        by1 = y_center - bh / 2
        by2 = y_center + bh / 2
        self._create_rounded_rect(
            bx1, by1, bx2, by2,
            r=bh / 2,
            fill=lighten_color(color, 0.84),
            outline="",
        )
        self.canvas.create_text(
            (bx1 + bx2) / 2,
            y_center,
            text=text,
            fill=color,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_glossy_capsule_bar(self, x1, y1, x2, y2, ratio, color, scale):
        """Draw an iOS-style glossy capsule progress bar."""
        r = (y2 - y1) / 2
        self._create_rounded_rect(x1, y1, x2, y2, r=r, fill=TRACK_COLOR, outline="")
        clamped = max(0.0, min(1.0, ratio))
        fill_w = (x2 - x1) * clamped
        if fill_w > 2:
            fx2 = x1 + max(y2 - y1, fill_w)
            self._create_rounded_rect(x1, y1, fx2, y2, r=r, fill=color, outline="")
            # Top glossy highlight inside capsule
            gloss_h = max(2, (y2 - y1) * 0.35)
            self._create_rounded_rect(
                x1 + 2, y1 + 1, fx2 - 2, y1 + 1 + gloss_h,
                r=gloss_h / 2,
                fill=lighten_color(color, 0.45),
                outline="",
            )

    def _draw_ios_load_card(self, x, y, w, h, load, scale):
        pad_x = int(12 * scale)
        pad_y = int(8 * scale)
        color = get_load_color(load)
        status = "High" if load > 75 else "Moderate" if load > 50 else "Normal"

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(5 * scale),
            text="ENGINE LOAD",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self._draw_pill_badge(x + w - pad_x, y + pad_y + int(5 * scale), status, color, scale)

        self.canvas.create_text(
            x + pad_x,
            y + h * 0.48,
            text=f"{load:.1f}%",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(14, int(17 * scale)), "bold"),
        )

        # Mini sparkline on right half of middle row
        self._draw_sparkline(
            x + w * 0.52, y + h * 0.30,
            x + w - pad_x, y + h * 0.62,
            list(self.load_history), 100.0, color, scale,
        )

        bar_h = max(7, int(9 * scale))
        self._draw_glossy_capsule_bar(
            x + pad_x, y + h - pad_y - bar_h,
            x + w - pad_x, y + h - pad_y,
            load / 100.0, color, scale,
        )

    def _draw_ios_temp_card(self, x, y, w, h, temp, scale):
        """Draw COOLANT_TEMP with iOS Weather-style temperature range bar."""
        pad_x = int(12 * scale)
        pad_y = int(8 * scale)
        color = get_coolant_color(temp)
        status = "Hot" if temp > 100 else "Warm" if temp > 75 else "Cool"

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(5 * scale),
            text="COOLANT TEMP",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self._draw_pill_badge(x + w - pad_x, y + pad_y + int(5 * scale), status, color, scale)

        self.canvas.create_text(
            x + pad_x,
            y + h * 0.48,
            text=f"{temp:.0f}°C",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(14, int(17 * scale)), "bold"),
        )

        # iOS Weather-style gradient range bar (Blue -> Yellow -> Red) with glowing dot
        bar_x1 = x + pad_x
        bar_x2 = x + w - pad_x
        bar_h = max(7, int(9 * scale))
        bar_y2 = y + h - pad_y
        bar_y1 = bar_y2 - bar_h
        self._create_rounded_rect(bar_x1, bar_y1, bar_x2, bar_y2, r=bar_h / 2, fill=TRACK_COLOR, outline="")

        # Segmented temperature spectrum background
        segs = 18
        seg_w = (bar_x2 - bar_x1) / segs
        for i in range(segs):
            deg = ((i + 0.5) / segs) * 130.0
            scol = get_coolant_color(deg)
            self.canvas.create_rectangle(
                bar_x1 + i * seg_w, bar_y1 + 1,
                bar_x1 + (i + 1) * seg_w, bar_y2 - 1,
                fill=lighten_color(scol, 0.35), outline="",
            )

        # Current temp indicator dot
        ratio = max(0.0, min(1.0, temp / 130.0))
        dot_x = bar_x1 + ratio * (bar_x2 - bar_x1)
        dot_cy = (bar_y1 + bar_y2) / 2
        dot_r = bar_h * 0.72
        self.canvas.create_oval(
            dot_x - dot_r, dot_cy - dot_r, dot_x + dot_r, dot_cy + dot_r,
            fill="#ffffff", outline=color, width=max(2, int(2.2 * scale)),
        )

    def _draw_ios_voltage_card(self, x, y, w, h, voltage, scale):
        pad_x = int(12 * scale)
        pad_y = int(8 * scale)
        color = get_voltage_color(voltage)
        status = "Low" if voltage < 11.0 else "Warn" if voltage < 12.0 else "Optimal"

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(5 * scale),
            text="CTRL VOLTAGE",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self._draw_pill_badge(x + w - pad_x, y + pad_y + int(5 * scale), status, color, scale)

        self.canvas.create_text(
            x + pad_x,
            y + h * 0.48,
            text=f"{voltage:.2f} V",
            anchor="w",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(14, int(17 * scale)), "bold"),
        )

        bar_h = max(7, int(9 * scale))
        self._draw_glossy_capsule_bar(
            x + pad_x, y + h - pad_y - bar_h,
            x + w - pad_x, y + h - pad_y,
            (voltage - 8.0) / 8.0, color, scale,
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