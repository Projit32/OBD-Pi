import json
import math
import queue
import threading
import time
import tkinter as tk


# Fighter Jet HUD / Avionics MFD palette (pure black background)
BG_COLOR = "#000000"
HUD_PANEL_BG = "#03070b"
HUD_GRID = "#0c1b26"
HUD_BORDER = "#1e3a4c"
TRACK_COLOR = "#0c1622"

TEXT_PRIMARY = "#e2f8ff"
TEXT_HUD = "#38bdf8"
TEXT_SECONDARY = "#7dd3fc"
TEXT_MUTED = "#476c82"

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

        self.connection_status = "BLUETOOTH CONNECTED"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Frame-rate independent exponential smoothing for HUD gauges."""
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

    def _draw_hud_brackets(self, x1, y1, x2, y2, length, color, width=1):
        """Draw tactical L-shaped HUD corner brackets."""
        l = max(4, min(length, (x2 - x1) * 0.35, (y2 - y1) * 0.35))
        self.canvas.create_line(x1, y1 + l, x1, y1, x1 + l, y1, fill=color, width=width)
        self.canvas.create_line(x2 - l, y1, x2, y1, x2, y1 + l, fill=color, width=width)
        self.canvas.create_line(x1, y2 - l, x1, y2, x1 + l, y2, fill=color, width=width)
        self.canvas.create_line(x2 - l, y2, x2, y2, x2, y2 - l, fill=color, width=width)

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        pad = max(6, int(8 * s))
        margin_x = pad + int(6 * s)
        line_w = max(1, int(1.3 * s))

        # Subtle HUD reticle grid
        self.canvas.create_line(w / 2, pad, w / 2, h - pad, fill=HUD_GRID, dash=(3, 6))
        self.canvas.create_line(pad, h / 2, w - pad, h / 2, fill=HUD_GRID, dash=(3, 6))

        # Outer cockpit HUD frame brackets
        self._draw_hud_brackets(
            pad // 2,
            pad // 2,
            w - pad // 2,
            h - pad // 2,
            length=int(16 * s),
            color=HUD_BORDER,
            width=max(1, int(1.5 * s)),
        )

        # === TOP AVIONICS BAR ===
        top_y = pad + int(2 * s)
        header_h = max(18, int(20 * s))
        rpm_val = self.displayed["rpm"]

        connected = "OK" in self.connection_status.upper() or "CONNECT" in self.connection_status.upper()
        link_color = COLOR_GREEN if connected else COLOR_YELLOW

        self.canvas.create_text(
            margin_x,
            top_y + header_h / 2,
            text=f"[{self.connection_status}]",
            anchor="w",
            fill=link_color,
            font=("DejaVu Sans Mono", max(7, int(7.5 * s)), "bold"),
        )

        if rpm_val > 7000.0:
            center_txt = "!! MAX RPM / AB !!"
            center_col = COLOR_RED if int(time.perf_counter() * 8) % 2 == 0 else COLOR_YELLOW
        else:
            center_txt = "OBD-II // DASHBOARD"
            center_col = TEXT_HUD

        self.canvas.create_text(
            w / 2,
            top_y + header_h / 2,
            text=center_txt,
            fill=center_col,
            font=("DejaVu Sans Mono", max(7, int(8.5 * s)), "bold"),
        )

        self.canvas.create_text(
            w - margin_x,
            top_y + header_h / 2,
            text=f"SYS:{self.elm_version}",
            anchor="e",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans Mono", max(7, int(7.5 * s)), "bold"),
        )

        # === BOTTOM BUS VOLTAGE STRIP ===
        bot_h = max(26, int(28 * s))
        bot_y2 = h - pad - int(4 * s)
        bot_y1 = bot_y2 - bot_h
        self._draw_voltage_strip(
            margin_x,
            bot_y1,
            w - margin_x,
            bot_y2,
            self.displayed["voltage"],
            s,
        )

        # === 3-COLUMN CENTER-RPM HUD ===
        mid_top = top_y + header_h + int(4 * s)
        mid_bottom = bot_y1 - int(6 * s)
        mid_h = mid_bottom - mid_top
        gap = max(6, int(8 * s))

        usable_w = w - 2 * margin_x
        side_w = max(84, int(usable_w * 0.21))
        center_w = usable_w - 2 * side_w - 2 * gap

        left_x = margin_x
        center_x = left_x + side_w + gap
        right_x = center_x + center_w + gap

        # Left Vertical Tape: ENGINE_LOAD
        load_val = self.displayed["load"]
        self._draw_vertical_tape(
            x=left_x,
            y=mid_top,
            w=side_w,
            h=mid_h,
            label="LOAD",
            value_text=f"{load_val:.0f}%",
            ratio=load_val / 100.0,
            color=get_load_color(load_val),
            tag="AB" if load_val > 75 else "MIL" if load_val > 50 else "CRZ",
            ticks=[0, 25, 50, 75, 100],
            max_val=100.0,
            align="left",
            scale=s,
        )

        # Center Hero: Round RPM Reticle Dial
        self._draw_hud_brackets(
            center_x,
            mid_top,
            center_x + center_w,
            mid_bottom,
            length=int(12 * s),
            color=HUD_BORDER,
            width=line_w,
        )
        self._draw_rpm_hud_dial(
            cx=center_x + center_w / 2,
            cy=mid_top + mid_h / 2 + int(2 * s),
            radius=min(center_w, mid_h) * 0.43,
            rpm=rpm_val,
            scale=s,
        )

        # Right Vertical Tape: COOLANT_TEMP
        cool_val = self.displayed["coolant"]
        self._draw_vertical_tape(
            x=right_x,
            y=mid_top,
            w=side_w,
            h=mid_h,
            label="TEMP",
            value_text=f"{cool_val:.0f}°C",
            ratio=max(0.0, min(1.0, cool_val / 130.0)),
            color=get_coolant_color(cool_val),
            tag="HOT" if cool_val > 100 else "WRM" if cool_val > 75 else "NRM",
            ticks=[0, 40, 75, 100, 130],
            max_val=130.0,
            align="right",
            scale=s,
        )

    def _draw_vertical_tape(
        self, x, y, w, h, label, value_text, ratio, color, tag, ticks, max_val, align, scale
    ):
        """Draw a vertical fighter-jet HUD tape gauge with tick marks and readout."""
        self.canvas.create_rectangle(x, y, x + w, y + h, fill=HUD_PANEL_BG, outline="")
        self._draw_hud_brackets(
            x, y, x + w, y + h,
            length=int(9 * scale),
            color=HUD_BORDER,
            width=max(1, int(scale)),
        )

        pad_y = int(7 * scale)

        # Top header: Label + Status tag
        self.canvas.create_text(
            x + w / 2,
            y + pad_y + int(4 * scale),
            text=f"{label} [{tag}]",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans Mono", max(7, int(7 * scale)), "bold"),
        )

        # Bottom numeric readout
        val_y = y + h - pad_y - int(8 * scale)
        self.canvas.create_text(
            x + w / 2,
            val_y,
            text=value_text,
            fill=color,
            font=("DejaVu Sans Mono", max(11, int(13 * scale)), "bold"),
        )

        # Vertical segmented bar column
        bar_top = y + pad_y + int(16 * scale)
        bar_bot = val_y - int(14 * scale)
        bar_h = max(40, bar_bot - bar_top)
        bar_w = max(14, int(18 * scale))

        if align == "left":
            bar_x1 = x + int(10 * scale)
            tick_side = 1
        else:
            bar_x1 = x + w - int(10 * scale) - bar_w
            tick_side = -1
        bar_x2 = bar_x1 + bar_w

        num_segs = 16
        seg_gap = max(2, int(2 * scale))
        seg_h = (bar_h - seg_gap * (num_segs - 1)) / num_segs
        clamped_ratio = max(0.0, min(1.0, ratio))
        lit_segs = int(round(clamped_ratio * num_segs))

        for i in range(num_segs):
            # Bottom-up filling
            sy2 = bar_bot - i * (seg_h + seg_gap)
            sy1 = sy2 - seg_h
            is_lit = i < lit_segs
            self.canvas.create_rectangle(
                bar_x1,
                sy1,
                bar_x2,
                sy2,
                fill=color if is_lit else TRACK_COLOR,
                outline=color if is_lit else HUD_BORDER,
                width=max(1, int(0.8 * scale)),
            )

        # Scale tick marks & labels alongside vertical tape
        for tval in ticks:
            frac = max(0.0, min(1.0, tval / max_val))
            ty = bar_bot - frac * bar_h
            if align == "left":
                tx1 = bar_x2 + int(2 * scale)
                tx2 = tx1 + int(5 * scale)
                lx = tx2 + int(3 * scale)
                anchor = "w"
            else:
                tx1 = bar_x1 - int(2 * scale)
                tx2 = tx1 - int(5 * scale)
                lx = tx2 - int(3 * scale)
                anchor = "e"

            self.canvas.create_line(tx1, ty, tx2, ty, fill=TEXT_MUTED, width=max(1, int(scale)))
            self.canvas.create_text(
                lx,
                ty,
                text=str(tval),
                anchor=anchor,
                fill=TEXT_MUTED,
                font=("DejaVu Sans Mono", max(6, int(6.5 * scale)), "bold"),
            )

        # Active pointer triangle on the tape
        ptr_y = bar_bot - clamped_ratio * bar_h
        ptr_sz = max(4, int(5 * scale))
        if tick_side == 1:
            pts = [bar_x2 + 1, ptr_y, bar_x2 + 1 + ptr_sz, ptr_y - ptr_sz * 0.7, bar_x2 + 1 + ptr_sz, ptr_y + ptr_sz * 0.7]
        else:
            pts = [bar_x1 - 1, ptr_y, bar_x1 - 1 - ptr_sz, ptr_y - ptr_sz * 0.7, bar_x1 - 1 - ptr_sz, ptr_y + ptr_sz * 0.7]
        self.canvas.create_polygon(pts, fill=color, outline="")

    def _draw_voltage_strip(self, x1, y1, x2, y2, voltage, scale):
        """Draw bottom horizontal avionics BUS VOLTAGE bar."""
        self.canvas.create_rectangle(x1, y1, x2, y2, fill=HUD_PANEL_BG, outline="")
        self._draw_hud_brackets(
            x1, y1, x2, y2,
            length=int(8 * scale),
            color=HUD_BORDER,
            width=max(1, int(scale)),
        )

        volt_color = get_voltage_color(voltage)
        tag = "LOW" if voltage < 11.0 else "WRN" if voltage < 12.0 else "NOM"
        cy = (y1 + y2) / 2
        pad_x = int(10 * scale)

        # Left label
        self.canvas.create_text(
            x1 + pad_x,
            cy,
            text="BATT // VOLT",
            anchor="w",
            fill=TEXT_SECONDARY,
            font=("DejaVu Sans Mono", max(7, int(7.5 * scale)), "bold"),
        )

        # Right value + status
        val_txt = f"{voltage:.2f}V [{tag}]"
        self.canvas.create_text(
            x2 - pad_x,
            cy,
            text=val_txt,
            anchor="e",
            fill=volt_color,
            font=("DejaVu Sans Mono", max(8, int(9.5 * scale)), "bold"),
        )

        # Center horizontal bar
        bar_x1 = x1 + int(105 * scale)
        bar_x2 = x2 - int(115 * scale)
        if bar_x2 > bar_x1 + 20:
            bar_h = max(6, int(8 * scale))
            by1 = cy - bar_h / 2
            by2 = cy + bar_h / 2
            ratio = max(0.0, min(1.0, (voltage - 8.0) / 8.0))
            num_segs = 18
            seg_gap = max(2, int(2 * scale))
            seg_w = (bar_x2 - bar_x1 - seg_gap * (num_segs - 1)) / num_segs
            lit_segs = int(round(ratio * num_segs))

            for i in range(num_segs):
                sx1 = bar_x1 + i * (seg_w + seg_gap)
                sx2 = sx1 + seg_w
                is_lit = i < lit_segs
                self.canvas.create_rectangle(
                    sx1, by1, sx2, by2,
                    fill=volt_color if is_lit else TRACK_COLOR,
                    outline=volt_color if is_lit else HUD_BORDER,
                    width=max(1, int(0.8 * scale)),
                )

    def _draw_rpm_hud_dial(self, cx, cy, radius, rpm, scale):
        """Draw central fighter-jet HUD round RPM reticle (0..8000, blue->yellow->red)."""
        max_rpm = 8000.0
        start_deg = 225.0
        sweep_deg = 270.0
        arc_width = max(8, int(12 * scale))

        # Outer dashed avionics ring
        outer_r = radius + arc_width * 0.65
        self.canvas.create_oval(
            cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r,
            outline=HUD_BORDER, width=max(1, int(scale)), dash=(4, 4),
        )

        # Inner targeting crosshair ring
        inner_r = radius * 0.46
        self.canvas.create_oval(
            cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r,
            outline=HUD_GRID, width=max(1, int(scale)),
        )
        cross_r = int(6 * scale)
        self.canvas.create_line(cx - cross_r, cy, cx + cross_r, cy, fill=HUD_BORDER)
        self.canvas.create_line(cx, cy - cross_r, cx, cy + cross_r, fill=HUD_BORDER)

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

        # Radial tick marks & numbers (0..8)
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
                width=max(1, int((2 if is_major else 1) * scale)),
            )

            if is_major:
                label_r = tick_inner - int(10 * scale)
                lx = cx + math.cos(rad) * label_r
                ly = cy - math.sin(rad) * label_r
                self.canvas.create_text(
                    lx,
                    ly,
                    text=str(i // 2),
                    fill=TEXT_PRIMARY if frac * max_rpm <= rpm_clamped else TEXT_MUTED,
                    font=("DejaVu Sans Mono", max(7, int(8 * scale)), "bold"),
                )

        # Sharp vector HUD needle
        needle_angle = math.radians(start_deg - active_sweep)
        needle_len = radius - arc_width * 0.72
        tail_len = int(10 * scale)
        perp_angle = needle_angle + math.pi / 2.0
        half_base = max(1.8, 2.8 * scale)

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

        # Center target hub
        hub_r = max(4, int(6 * scale))
        self.canvas.create_oval(
            cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r,
            fill=BG_COLOR, outline=rpm_color, width=max(1, int(2 * scale)),
        )

        # Bracketed digital RPM box at bottom of dial
        box_w = radius * 0.90
        box_h = int(22 * scale)
        bx1 = cx - box_w / 2
        bx2 = cx + box_w / 2
        by1 = cy + radius * 0.34
        by2 = by1 + box_h
        self.canvas.create_rectangle(
            bx1, by1, bx2, by2,
            fill=HUD_PANEL_BG, outline=rpm_color, width=max(1, int(scale)),
        )
        self.canvas.create_text(
            cx,
            (by1 + by2) / 2,
            text=f"{int(round(rpm_clamped)):04d}",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans Mono", max(11, int(15 * scale)), "bold"),
        )
        self.canvas.create_text(
            cx,
            by2 + int(8 * scale),
            text="RPM x1000",
            fill=TEXT_MUTED,
            font=("DejaVu Sans Mono", max(6, int(7 * scale)), "bold"),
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