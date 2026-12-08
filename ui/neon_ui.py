import json
import math
import queue
import threading
import time
import tkinter as tk


# 90s Miami South Beach / Ocean Drive Art Deco Neon palette
BG_COLOR = "#090218"
DECO_SURFACE = "#12062b"
DECO_INNER = "#1a093d"
TRACK_COLOR = "#1c0d3d"
SUNSET_STRIPE_1 = "#3d0854"
SUNSET_STRIPE_2 = "#290642"

NEON_PINK = "#ff2a85"
NEON_CYAN = "#00f5d4"
NEON_VIOLET = "#b5179e"
TEXT_PRIMARY = "#ffffff"
TEXT_SECONDARY = "#f9c6e8"
TEXT_MUTED = "#a37fd1"

# Sensor semantic colors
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


def lighten_color(hex_color, amount=0.55):
    return interpolate_color(hex_color, "#ffffff", amount)


def darken_color(hex_color, amount=0.45):
    return interpolate_color(hex_color, BG_COLOR, amount)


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
        self.root.title("OBD-II Ocean Drive Neon")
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
        self.connection_status = "STANDBY"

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
        """Frame-rate independent exponential smoothing for neon tubes."""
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

    def _draw_neon_tube_poly(self, pts, neon_color, scale, fill_bg=DECO_SURFACE):
        """Draw a South Beach hotel sign border with outer neon halo + bright inner tube."""
        if fill_bg:
            self.canvas.create_polygon(pts, fill=fill_bg, outline="")
        # Outer diffused neon glow
        self.canvas.create_polygon(
            pts, fill="", outline=darken_color(neon_color, 0.35),
            width=max(4, int(5.5 * scale)), joinstyle=tk.ROUND,
        )
        # Mid neon tube
        self.canvas.create_polygon(
            pts, fill="", outline=neon_color,
            width=max(2, int(2.6 * scale)), joinstyle=tk.ROUND,
        )
        # Bright hot-glass core
        self.canvas.create_polygon(
            pts, fill="", outline=lighten_color(neon_color, 0.65),
            width=1, joinstyle=tk.ROUND,
        )

    def _draw_art_deco_sign(self, x, y, w, h, step, neon_color, scale):
        """Draw an Ocean Drive Art Deco stepped-corner marquee frame."""
        st = max(4, min(step, w * 0.15, h * 0.2))
        pts = [
            x + st * 2, y,
            x + w - st * 2, y,
            x + w - st * 2, y + st,
            x + w - st, y + st,
            x + w - st, y + st * 2,
            x + w, y + st * 2,
            x + w, y + h - st * 2,
            x + w - st, y + h - st * 2,
            x + w - st, y + h - st,
            x + w - st * 2, y + h - st,
            x + w - st * 2, y + h,
            x + st * 2, y + h,
            x + st * 2, y + h - st,
            x + st, y + h - st,
            x + st, y + h - st * 2,
            x, y + h - st * 2,
            x, y + st * 2,
            x + st, y + st * 2,
            x + st, y + st,
            x + st * 2, y + st,
        ]
        self._draw_neon_tube_poly(pts, neon_color, scale)

    def _draw_miami_backdrop(self, w, h, s):
        """Draw retro Miami sunset disc & Art Deco horizon stripes."""
        cx = w / 2.0
        sun_y = h * 0.62
        sun_r = min(w, h) * 0.36
        self.canvas.create_oval(
            cx - sun_r, sun_y - sun_r, cx + sun_r, sun_y + sun_r,
            fill=SUNSET_STRIPE_1, outline="",
        )
        # Classic 80s/90s horizontal sunset slices
        for i in range(4):
            sy = sun_y + i * (sun_r * 0.22)
            sh = max(2, int((3 + i * 1.5) * s))
            self.canvas.create_rectangle(
                cx - sun_r, sy, cx + sun_r, sy + sh,
                fill=BG_COLOR, outline="",
            )

        # Subtle Art Deco vertical neon fins on far edges
        for side_x in (int(4 * s), w - int(4 * s)):
            self.canvas.create_line(
                side_x, int(36 * s), side_x, h - int(16 * s),
                fill=SUNSET_STRIPE_2, width=max(2, int(2 * s)),
            )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        self._draw_miami_backdrop(w, h, s)

        pad = max(8, int(10 * s))
        header_h = max(24, int(26 * s))

        # === OCEAN DRIVE MARQUEE HEADER ===
        self.canvas.create_line(
            pad, header_h, w - pad, header_h,
            fill=darken_color(NEON_PINK, 0.35), width=max(4, int(5 * s)),
        )
        self.canvas.create_line(
            pad, header_h, w - pad, header_h,
            fill=NEON_PINK, width=max(2, int(2 * s)),
        )
        self.canvas.create_line(
            pad, header_h, w - pad, header_h,
            fill=lighten_color(NEON_PINK, 0.65), width=1,
        )

        # Art Deco triple speed-lines + title
        self.canvas.create_text(
            pad + int(2 * s),
            header_h / 2 - int(1 * s),
            text="DASH // OBD-II",
            anchor="w",
            fill=NEON_CYAN,
            font=("DejaVu Sans", max(8, int(9.5 * s)), "bold"),
        )

        online = self.connection_status == "ONLINE"
        st_col = COLOR_GREEN if online else COLOR_YELLOW
        self.canvas.create_text(
            w / 2,
            header_h / 2 - int(1 * s),
            text=f"✦ {self.connection_status} ✦",
            fill=st_col,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )

        self.canvas.create_text(
            w - pad - int(2 * s),
            header_h / 2 - int(1 * s),
            text=self.elm_version,
            anchor="e",
            fill=NEON_PINK,
            font=("DejaVu Sans", max(7, int(8.5 * s)), "bold"),
        )

        # === TOP MARQUEE: NON-ROUND RPM NEON WAVE ===
        rpm_top = header_h + pad
        rpm_h = int((h - rpm_top - pad) * 0.36)
        self._draw_rpm_marquee(pad, rpm_top, w - 2 * pad, rpm_h, self.displayed["rpm"], s)

        # === BOTTOM ROW: PORTHOLE ENGINE LOAD + DECO THERMOMETER + NEON VOLTAGE ===
        bot_top = rpm_top + rpm_h + pad
        bot_h = h - bot_top - pad
        gap = pad
        usable_w = w - 2 * pad - 2 * gap

        load_w = int(usable_w * 0.38)
        temp_w = int(usable_w * 0.29)
        volt_w = usable_w - load_w - temp_w

        # 1. Round Art Deco Porthole: ENGINE_LOAD
        self._draw_porthole_load(pad, bot_top, load_w, bot_h, self.displayed["load"], s)

        # 2. Art Deco Neon Thermometer: COOLANT_TEMP
        temp_x = pad + load_w + gap
        self._draw_deco_thermometer(temp_x, bot_top, temp_w, bot_h, self.displayed["coolant"], s)

        # 3. Colony-Style Neon Marquee Cell: CONTROL_MODULE_VOLTAGE
        volt_x = temp_x + temp_w + gap
        self._draw_neon_voltage_sign(volt_x, bot_top, volt_w, bot_h, self.displayed["voltage"], s)

    def _draw_rpm_marquee(self, x, y, w, h, rpm, scale):
        """Draw RPM as an Art Deco stepped marquee with glowing double-tube equalizer bars."""
        rpm_clamped = max(0.0, min(8000.0, rpm))
        rpm_color = get_rpm_color(rpm_clamped, 8000.0)

        self._draw_art_deco_sign(x, y, w, h, step=int(5 * scale), neon_color=NEON_PINK, scale=scale)

        pad_x = int(14 * scale)
        pad_y = int(8 * scale)

        self.canvas.create_text(
            x + pad_x,
            y + pad_y + int(5 * scale),
            text="REV MARQUEE",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )
        self.canvas.create_text(
            x + w - pad_x,
            y + pad_y + int(6 * scale),
            text=f"{int(round(rpm_clamped))} RPM",
            anchor="e",
            fill=lighten_color(rpm_color, 0.25),
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )

        # Ascending neon tube bars
        bx1 = x + pad_x
        bx2 = x + w - pad_x
        b_bot = y + h - pad_y - int(8 * scale)
        b_top = y + pad_y + int(20 * scale)
        max_bh = max(14, b_bot - b_top)

        num_bars = 22
        bgap = max(2, int(3 * scale))
        bw = (bx2 - bx1 - bgap * (num_bars - 1)) / num_bars
        slant = max(2, int(3.5 * scale))

        lit = int(round((rpm_clamped / 8000.0) * num_bars))
        blink = rpm_clamped > 7000.0 and int(time.perf_counter() * 8) % 2 == 1

        for i in range(num_bars):
            frac = (i + 1) / num_bars
            cur_h = max_bh * (0.28 + 0.72 * (frac ** 0.9))
            sx1 = bx1 + i * (bw + bgap)
            sx2 = sx1 + bw
            sy1 = b_bot - cur_h
            col = get_rpm_color(frac * 8000.0, 8000.0)
            is_lit = (i < lit) and not (blink and frac > 0.8)

            pts = [sx1 + slant, sy1, sx2 + slant, sy1, sx2, b_bot, sx1, b_bot]
            if is_lit:
                self.canvas.create_polygon(pts, fill=col, outline=lighten_color(col, 0.6), width=1)
            else:
                self.canvas.create_polygon(pts, fill=TRACK_COLOR, outline=DECO_INNER, width=1)

        for k in range(0, 9, 2):
            kx = bx1 + (k / 8.0) * (bx2 - bx1)
            anc = "w" if k == 0 else ("e" if k == 8 else "center")
            self.canvas.create_text(
                kx, y + h - pad_y + int(1 * scale),
                text=f"{k}k", anchor=anc, fill=TEXT_MUTED,
                font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
            )

    def _draw_porthole_load(self, x, y, w, h, load, scale):
        """Draw ENGINE_LOAD as a Hotel Victor Art Deco round neon porthole."""
        load_clamped = max(0.0, min(100.0, load))
        color = get_load_color(load_clamped)

        self._draw_art_deco_sign(x, y, w, h, step=int(5 * scale), neon_color=NEON_CYAN, scale=scale)

        self.canvas.create_text(
            x + w / 2,
            y + int(12 * scale),
            text="ENGINE LOAD",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        cx = x + w / 2
        cy = y + h * 0.56
        radius = min(w * 0.34, (h - int(22 * scale)) * 0.39)
        arc_w = max(7, int(10 * scale))

        # Outer double-tube porthole ring
        outer_r = radius + arc_w * 0.72
        self.canvas.create_oval(
            cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r,
            outline=darken_color(NEON_CYAN, 0.4), width=max(2, int(2.5 * scale)),
        )

        start_deg = 240.0
        sweep_deg = 300.0
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg, extent=sweep_deg,
            style=tk.ARC, outline=TRACK_COLOR, width=arc_w,
        )

        active_sweep = (load_clamped / 100.0) * sweep_deg
        if active_sweep > 1.0:
            # Outer neon glow arc + bright core arc
            self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start_deg - active_sweep, extent=active_sweep,
                style=tk.ARC, outline=color, width=arc_w,
            )
            self.canvas.create_arc(
                cx - radius, cy - radius, cx + radius, cy + radius,
                start=start_deg - active_sweep, extent=active_sweep,
                style=tk.ARC, outline=lighten_color(color, 0.55), width=max(2, int(2 * scale)),
            )

        self.canvas.create_text(
            cx, cy - int(2 * scale),
            text=f"{load_clamped:.0f}%",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )
        tag = "PEAK" if load_clamped > 75 else "CRUISE" if load_clamped > 50 else "CHILL"
        self.canvas.create_text(
            cx, cy + int(15 * scale),
            text=tag,
            fill=color,
            font=("DejaVu Sans", max(6, int(7 * scale)), "bold"),
        )

    def _draw_deco_thermometer(self, x, y, w, h, temp, scale):
        """Draw COOLANT_TEMP as an Art Deco glowing neon thermometer sign."""
        color = get_coolant_color(temp)
        self._draw_art_deco_sign(x, y, w, h, step=int(5 * scale), neon_color=NEON_VIOLET, scale=scale)

        self.canvas.create_text(
            x + w / 2,
            y + int(12 * scale),
            text="COOLANT",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        bulb_r = max(8, int(10 * scale))
        stem_w = max(8, int(9 * scale))
        stem_cx = x + w * 0.34
        bulb_cy = y + h - int(18 * scale)
        stem_top = y + int(24 * scale)
        stem_bot = bulb_cy - bulb_r * 0.55

        # Outer glass neon tube
        self.canvas.create_oval(
            stem_cx - bulb_r - 2, bulb_cy - bulb_r - 2,
            stem_cx + bulb_r + 2, bulb_cy + bulb_r + 2,
            fill=TRACK_COLOR, outline=NEON_CYAN, width=max(1, int(1.5 * scale)),
        )
        self.canvas.create_rectangle(
            stem_cx - stem_w / 2 - 2, stem_top - 2,
            stem_cx + stem_w / 2 + 2, stem_bot + 4,
            fill=TRACK_COLOR, outline=NEON_CYAN, width=max(1, int(1.5 * scale)),
        )

        ratio = max(0.0, min(1.0, temp / 130.0))
        fill_top = stem_bot - ratio * (stem_bot - stem_top)
        if ratio > 0.01:
            self.canvas.create_rectangle(
                stem_cx - stem_w / 2 + 1, fill_top,
                stem_cx + stem_w / 2 - 1, bulb_cy,
                fill=color, outline="",
            )
            # Bright inner mercury highlight
            self.canvas.create_line(
                stem_cx, fill_top + 2, stem_cx, bulb_cy - 2,
                fill=lighten_color(color, 0.6), width=max(1, int(1.5 * scale)),
            )
        self.canvas.create_oval(
            stem_cx - bulb_r + 2, bulb_cy - bulb_r + 2,
            stem_cx + bulb_r - 2, bulb_cy + bulb_r - 2,
            fill=color, outline="",
        )

        for deg, tick_col in [(75, COLOR_YELLOW), (100, COLOR_RED)]:
            ty = stem_bot - (deg / 130.0) * (stem_bot - stem_top)
            self.canvas.create_line(
                stem_cx + stem_w / 2 + 3, ty,
                stem_cx + stem_w / 2 + int(8 * scale), ty,
                fill=tick_col, width=max(1, int(1.5 * scale)),
            )

        tx = x + w * 0.72
        self.canvas.create_text(
            tx, y + h * 0.48,
            text=f"{temp:.0f}°",
            fill=color,
            font=("DejaVu Sans", max(14, int(17 * scale)), "bold"),
        )
        self.canvas.create_text(
            tx, y + h * 0.65,
            text="TEMP",
            fill=TEXT_MUTED,
            font=("DejaVu Sans", max(6, int(6.5 * scale)), "bold"),
        )
        tag = "HOT!" if temp > 100 else "WARM" if temp > 75 else "COOL"
        self.canvas.create_text(
            tx, y + h * 0.80,
            text=tag,
            fill=color,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

    def _draw_neon_voltage_sign(self, x, y, w, h, voltage, scale):
        """Draw CONTROL_MODULE_VOLTAGE as a Colony-Hotel style neon marquee."""
        color = get_voltage_color(voltage)
        self._draw_art_deco_sign(x, y, w, h, step=int(5 * scale), neon_color=color, scale=scale)

        self.canvas.create_text(
            x + w / 2,
            y + int(12 * scale),
            text="BATT VOLTS",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
        )

        self.canvas.create_text(
            x + w / 2,
            y + h * 0.36,
            text=f"{voltage:.2f}V",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )

        # 5 glowing neon power tubes
        num_tubes = 5
        pad_x = int(14 * scale)
        tgap = max(3, int(4 * scale))
        tw = (w - 2 * pad_x - tgap * (num_tubes - 1)) / num_tubes
        ty1 = y + h * 0.54
        ty2 = y + h * 0.74
        ratio = max(0.0, min(1.0, (voltage - 9.0) / 6.0))
        lit = int(round(ratio * num_tubes))

        for i in range(num_tubes):
            tx1 = x + pad_x + i * (tw + tgap)
            tx2 = tx1 + tw
            is_lit = i < lit
            self.canvas.create_rectangle(
                tx1, ty1, tx2, ty2,
                fill=color if is_lit else TRACK_COLOR,
                outline=lighten_color(color, 0.55) if is_lit else DECO_INNER,
                width=1,
            )

        tag = "LOW" if voltage < 11.0 else "WARN" if voltage < 12.0 else "CHARGED"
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