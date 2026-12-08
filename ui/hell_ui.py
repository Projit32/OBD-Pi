import json
import math
import queue
import random
import threading
import time
import tkinter as tk


# Hellfire / Inferno palette (Black, Red, Yellow + Molten Lava & Burning Oil)
BG_BLACK = "#050202"
OIL_DARK = "#0f0404"
OBSIDIAN = "#140606"
LAVA_DEEP = "#450a0a"
LAVA_GLOW = "#b91c1c"
EMBER_ORANGE = "#ea580c"
HELL_YELLOW = "#facc15"
HELL_RED = "#ef4444"
BORDER_CRIMSON = "#7f1d1d"
TRACK_COLOR = "#1c0808"

TEXT_PRIMARY = "#fef2f2"
TEXT_YELLOW = "#fde047"
TEXT_MUTED = "#a86464"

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
        self.root.title("OBD-II Hellfire Console")
        self.root.configure(bg=BG_BLACK)
        self.root.geometry("480x320")
        self.root.minsize(480, 320)

        self.is_fullscreen = False
        self.root.bind("<Escape>", lambda e: self.root.quit())
        self.root.bind("<F11>", self.toggle_fullscreen)

        # Queue for receiving data from OBD reader thread (unchanged input API)
        self.data_queue = queue.Queue(maxsize=1)

        # Latest parsed sensor targets
        self.elm_version = "N/A"
        self.connection_status = "IGNITION WAIT"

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

        # Animated rising embers: [x_norm, y_norm, speed, size, color]
        rng = random.Random(666)
        ember_cols = [HELL_RED, EMBER_ORANGE, HELL_YELLOW]
        self.embers = [
            [rng.random(), rng.random(), 0.12 + rng.random() * 0.25, rng.choice((2, 2, 3)), rng.choice(ember_cols)]
            for _ in range(14)
        ]
        self.anim_time = 0.0

        # Responsive dimensions
        self.width = 480
        self.height = 320
        self.needs_redraw = True
        self.last_frame_time = time.perf_counter()

        # Main canvas
        self.canvas = tk.Canvas(
            root, bg=BG_BLACK, highlightthickness=0, bd=0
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

        self.connection_status = "INFERNO BT LINK"
        self.elm_version = extract_str(sensors, "ELM_VERSION", "N/A")
        self.targets["rpm"] = max(0.0, min(8000.0, extract_float(sensors, "RPM", 0.0)))
        self.targets["voltage"] = max(0.0, extract_float(sensors, "CONTROL_MODULE_VOLTAGE", 0.0))
        self.targets["coolant"] = extract_float(sensors, "COOLANT_TEMP", 0.0)
        self.targets["load"] = max(0.0, min(100.0, extract_float(sensors, "ENGINE_LOAD", 0.0)))
        self.needs_redraw = True

    def _animate_step(self, dt):
        """Smoothly interpolate gauges and animate rising embers / lava waves."""
        alpha = 1.0 - math.exp(-13.0 * dt)
        epsilons = {"rpm": 1.0, "voltage": 0.005, "coolant": 0.05, "load": 0.05}

        for key, target in self.targets.items():
            curr = self.displayed[key]
            diff = target - curr
            if abs(diff) > epsilons[key]:
                self.displayed[key] = curr + diff * alpha
            elif curr != target:
                self.displayed[key] = target

        self.anim_time += dt
        for emb in self.embers:
            emb[1] -= emb[2] * dt
            emb[0] += math.sin(self.anim_time * 3.0 + emb[1] * 10.0) * 0.015 * dt
            if emb[1] < 0.0:
                emb[1] = 1.0
        return True

    def _draw_lava_and_embers(self, w, h, s):
        """Draw burning oil floor, undulating molten lava wave, and rising embers."""
        oil_y = h * 0.80
        self.canvas.create_rectangle(0, oil_y, w, h, fill=OIL_DARK, outline="")

        lava_pts = [0, h]
        steps = 16
        for i in range(steps + 1):
            lx = (i / steps) * w
            wave = math.sin(self.anim_time * 2.6 + i * 0.8) * (4 * s)
            ly = h - int(10 * s) + wave
            lava_pts.extend([lx, ly])
        lava_pts.extend([w, h])
        self.canvas.create_polygon(lava_pts, fill=LAVA_DEEP, outline=LAVA_GLOW, width=max(1, int(1.5 * s)))

        for ex_n, ey_n, _, sz, col in self.embers:
            ex = ex_n * w
            ey = ey_n * h
            r = max(1, int(sz * s * 0.7))
            self.canvas.create_polygon(
                ex, ey - r, ex + r, ey, ex, ey + r, ex - r, ey,
                fill=col, outline="",
            )

    def draw_dashboard(self):
        self.canvas.delete("all")

        w = self.width
        h = self.height
        s = min(w / 480.0, h / 320.0)

        self._draw_lava_and_embers(w, h, s)

        pad = max(10, int(12 * s))
        hy = pad + int(6 * s)

        # === OPEN JAGGED HEADER (ZERO BOXES) ===
        self.canvas.create_text(
            pad,
            hy,
            text="INFERNO // OBD-II",
            anchor="w",
            fill=HELL_YELLOW,
            font=("DejaVu Sans", max(8, int(9.5 * s)), "bold"),
        )

        linked = "INFERNO" in self.connection_status
        st_col = HELL_YELLOW if linked else HELL_RED
        self.canvas.create_text(
            w / 2,
            hy,
            text=f"▲ {self.connection_status} ▲",
            fill=st_col,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )

        self.canvas.create_text(
            w - pad,
            hy,
            text=self.elm_version,
            anchor="e",
            fill=HELL_RED,
            font=("DejaVu Sans", max(7, int(8 * s)), "bold"),
        )

        # Jagged lightning-like divider under header
        div_y = hy + int(13 * s)
        div_pts = []
        segs = 16
        for i in range(segs + 1):
            dx = pad + (i / segs) * (w - 2 * pad)
            dy = div_y + ((2.5 * s) if i % 2 == 1 else (-2.5 * s))
            div_pts.extend([dx, dy])
        self.canvas.create_line(div_pts, fill=BORDER_CRIMSON, width=max(1, int(1.3 * s)))

        # === ASYMMETRIC OPEN LAYOUT: WAVY BARS ON LEFT, SPIKED RPM DIAL ON RIGHT ===
        top_y = div_y + int(10 * s)
        bot_y = h - int(18 * s)
        content_h = bot_y - top_y
        gap = max(8, int(10 * s))

        left_w = int((w - 2 * pad - gap) * 0.50)
        right_x = pad + left_w + gap
        right_w = w - right_x - pad

        # Left: 3 Open Floating Wavy Lava Bars (no boxes!)
        row_h = (content_h - 2 * gap) / 3.0

        # 1. ENGINE_LOAD
        load_val = self.displayed["load"]
        self._draw_wavy_lava_bar(
            x=pad, y=top_y, w=left_w, h=row_h,
            title="FURNACE LOAD",
            value_text=f"{load_val:.1f}%",
            ratio=load_val / 100.0,
            color=get_load_color(load_val),
            tag="BLAZE" if load_val > 75 else "BURN" if load_val > 50 else "IDLE",
            phase=0.0,
            scale=s,
        )

        # 2. COOLANT_TEMP
        cool_val = self.displayed["coolant"]
        self._draw_wavy_lava_bar(
            x=pad, y=top_y + row_h + gap, w=left_w, h=row_h,
            title="MAGMA TEMP",
            value_text=f"{cool_val:.0f}°C",
            ratio=max(0.0, min(1.0, cool_val / 130.0)),
            color=get_coolant_color(cool_val),
            tag="HELL" if cool_val > 100 else "HOT" if cool_val > 75 else "COOL",
            phase=2.1,
            scale=s,
        )

        # 3. CONTROL_MODULE_VOLTAGE
        volt_val = self.displayed["voltage"]
        self._draw_wavy_lava_bar(
            x=pad, y=top_y + 2 * (row_h + gap), w=left_w, h=row_h,
            title="IGNITION VOLT",
            value_text=f"{volt_val:.2f}V",
            ratio=max(0.0, min(1.0, (volt_val - 8.0) / 8.0)),
            color=get_voltage_color(volt_val),
            tag="DEAD" if volt_val < 11.0 else "LOW" if volt_val < 12.0 else "SURGE",
            phase=4.2,
            scale=s,
        )

        # Right: Spiked Forge RPM Dial (0..8000, Blue->Yellow->Red)
        self._draw_hell_rpm_dial(
            cx=right_x + right_w / 2,
            cy=top_y + content_h / 2 + int(2 * s),
            radius=min(right_w, content_h) * 0.42,
            rpm=self.displayed["rpm"],
            scale=s,
        )

    def _draw_wavy_lava_bar(self, x, y, w, h, title, value_text, ratio, color, tag, phase, scale):
        """Draw an open, box-free floating label + undulating wavy molten bar."""
        # Top row: Title (left) & Value + Tag (right)
        txt_y = y + int(12 * scale)
        self.canvas.create_text(
            x,
            txt_y,
            text=f"{title} [{tag}]",
            anchor="w",
            fill=TEXT_YELLOW,
            font=("DejaVu Sans", max(7, int(7.5 * scale)), "bold"),
        )
        self.canvas.create_text(
            x + w,
            txt_y,
            text=value_text,
            anchor="e",
            fill=color,
            font=("DejaVu Sans", max(13, int(16 * scale)), "bold"),
        )

        # Wavy molten bar below text
        bar_top = y + int(28 * scale)
        bar_bot = y + h - int(6 * scale)
        bar_mid = (bar_top + bar_bot) / 2
        amp = max(2.5, (bar_bot - bar_top) * 0.22)
        bar_h_half = max(4.0, (bar_bot - bar_top) * 0.28)

        steps = 20
        # Background wavy track
        bg_top_pts = []
        bg_bot_pts = []
        for i in range(steps + 1):
            frac = i / steps
            px = x + frac * w
            wave = math.sin(self.anim_time * 3.5 + phase + frac * 10.0) * amp
            bg_top_pts.extend([px, bar_mid - bar_h_half + wave])
            bg_bot_pts = [px, bar_mid + bar_h_half + wave] + bg_bot_pts

        self.canvas.create_polygon(
            bg_top_pts + bg_bot_pts,
            fill=TRACK_COLOR,
            outline=BORDER_CRIMSON,
            width=1,
            smooth=True,
        )

        # Filled wavy lava stream up to `ratio`
        clamped = max(0.0, min(1.0, ratio))
        if clamped > 0.02:
            fill_w = w * clamped
            f_steps = max(4, int(round(steps * clamped)))
            f_top_pts = []
            f_bot_pts = []
            for i in range(f_steps + 1):
                frac_local = i / f_steps
                px = x + frac_local * fill_w
                frac_global = (px - x) / w
                wave = math.sin(self.anim_time * 3.5 + phase + frac_global * 10.0) * amp
                f_top_pts.extend([px, bar_mid - bar_h_half + wave])
                f_bot_pts = [px, bar_mid + bar_h_half + wave] + f_bot_pts

            self.canvas.create_polygon(
                f_top_pts + f_bot_pts,
                fill=color,
                outline=HELL_YELLOW,
                width=max(1, int(scale)),
                smooth=True,
            )

            # Glowing tip diamond at end of wavy bar
            tip_x = x + fill_w
            tip_wave = math.sin(self.anim_time * 3.5 + phase + clamped * 10.0) * amp
            tip_y = bar_mid + tip_wave
            tr = max(3, int(4.5 * scale))
            self.canvas.create_polygon(
                tip_x, tip_y - tr, tip_x + tr, tip_y, tip_x, tip_y + tr, tip_x - tr, tip_y,
                fill=HELL_YELLOW, outline=HELL_RED, width=1,
            )

    def _draw_hell_rpm_dial(self, cx, cy, radius, rpm, scale):
        """Draw a spiked demonic forge RPM dial (0..8000, Blue->Yellow->Red)."""
        max_rpm = 8000.0
        start_deg = 225.0
        sweep_deg = 270.0
        arc_w = max(8, int(12 * scale))

        # Spiked saw-tooth outer ring
        num_spikes = 16
        r_in = radius + arc_w * 0.65
        r_out = r_in + int(8 * scale)
        spike_pts = []
        for i in range(num_spikes * 2):
            ang = (i / (num_spikes * 2)) * 2 * math.pi
            rr = r_out if i % 2 == 0 else r_in
            spike_pts.extend([cx + math.cos(ang) * rr, cy + math.sin(ang) * rr])
        self.canvas.create_polygon(
            spike_pts, fill=OBSIDIAN, outline=BORDER_CRIMSON, width=max(1, int(scale)),
        )

        # Track arc
        self.canvas.create_arc(
            cx - radius, cy - radius, cx + radius, cy + radius,
            start=start_deg - sweep_deg, extent=sweep_deg,
            style=tk.ARC, outline=TRACK_COLOR, width=arc_w,
        )

        # Active colored arc (Blue -> Yellow -> Red)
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

        # Sharp radial ticks & numbers (0..8)
        tick_outer = radius - arc_w * 0.65
        for i in range(17):
            frac = i / 16.0
            rad = math.radians(start_deg - frac * sweep_deg)
            is_major = (i % 2 == 0)
            tick_len = int((7 if is_major else 4) * scale)
            tick_inner = tick_outer - tick_len
            self.canvas.create_line(
                cx + math.cos(rad) * tick_inner, cy - math.sin(rad) * tick_inner,
                cx + math.cos(rad) * tick_outer, cy - math.sin(rad) * tick_outer,
                fill=HELL_YELLOW if is_major else TEXT_MUTED,
                width=max(1, int((2 if is_major else 1) * scale)),
            )
            if is_major:
                lr = tick_inner - int(10 * scale)
                self.canvas.create_text(
                    cx + math.cos(rad) * lr, cy - math.sin(rad) * lr,
                    text=str(i // 2),
                    fill=TEXT_YELLOW if frac * max_rpm <= rpm_clamped else TEXT_MUTED,
                    font=("DejaVu Sans", max(7, int(8 * scale)), "bold"),
                )

        # Sharp spearhead needle
        needle_ang = math.radians(start_deg - active_sweep)
        needle_len = radius - arc_w * 0.72
        tail_len = int(12 * scale)
        perp_ang = needle_ang + math.pi / 2.0
        half_base = max(2.2, 3.5 * scale)

        tip_x = cx + math.cos(needle_ang) * needle_len
        tip_y = cy - math.sin(needle_ang) * needle_len
        bcx = cx - math.cos(needle_ang) * tail_len
        bcy = cy + math.sin(needle_ang) * tail_len

        rpm_color = get_rpm_color(rpm_clamped, max_rpm)
        self.canvas.create_polygon(
            tip_x, tip_y,
            bcx + math.cos(perp_ang) * half_base, bcy - math.sin(perp_ang) * half_base,
            bcx - math.cos(perp_ang) * half_base, bcy + math.sin(perp_ang) * half_base,
            fill=HELL_YELLOW if rpm_clamped < 6000 else HELL_RED,
            outline=HELL_RED, width=1,
        )

        # Center molten hub
        hub_r = max(5, int(7 * scale))
        self.canvas.create_polygon(
            cx, cy - hub_r, cx + hub_r, cy, cx, cy + hub_r, cx - hub_r, cy,
            fill=LAVA_GLOW, outline=HELL_YELLOW, width=max(1, int(1.5 * scale)),
        )

        # Digital RPM readout
        self.canvas.create_text(
            cx,
            cy + radius * 0.46,
            text=f"{int(round(rpm_clamped))}",
            fill=TEXT_PRIMARY,
            font=("DejaVu Sans", max(14, int(18 * scale)), "bold"),
        )
        self.canvas.create_text(
            cx,
            cy + radius * 0.73,
            text="RPM",
            fill=rpm_color,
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