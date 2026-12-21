"""Study Timer - a small, distraction-free floating Timer & Stopwatch for Windows.

Run:  pythonw timer_app.py      (or double-click "Study Timer.pyw")

Mouse
  drag anywhere ............ move the window
  click the time ........... type a duration (25, 1:30:00, 1h30m, 90s ...)
  wheel over the ring ...... timer -/+ 1 min  (Ctrl = 5 min)
  wheel over the top bar ... window transparency
Keys
  Space start/pause   R reset   L lap / +1 min   T switch tab   G tags   S study tracker
  C compact mode      P pin on top   Up/Down -/+ 1 min   Esc back   Ctrl+Q quit
"""
import ctypes
import datetime
from datetime import date as dt_date
import queue
import threading
import json
import math
import os
import re
import struct
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
import wave

from PIL import Image, ImageDraw, ImageFilter, ImageTk

import db
import tracker as tr

from engine import (FINISHED, IDLE, PAUSED, RUNNING, Countdown, DailyLog, Stopwatch,
                    fmt_countdown, fmt_stopwatch, fmt_total, parse_duration, split_stopwatch)

APP_NAME = "Study Timer"
IS_WIN = sys.platform == "win32"

# ----------------------------------------------------------------------------- theme
# "Refined dark night": deep blue-black, thin gradient ring, few boxes
BG_TOP = "#10131f"
BG_BOT = "#090b14"
SURFACE = "#161a2a"      # hover backgrounds
SURFACE_HI = "#1e2336"
TRACK = "#1a1e30"
TEXT = "#eef0f8"
MUTED = "#7d8299"
FAINT = "#4a4f66"
BORDER = "#1d2133"
MINT = "#6ee7b7"          # the timer colour (the user asked for mint)
SKY = "#7dd3fc"           # the stopwatch colour: a soft sky blue that sits next to mint
AMBER = "#fcc07a"         # time is up: one warm colour so it stands out
# ring + play button colours as (start, end); kept solid on purpose: the user disliked
# multi-colour gradients
GRAD = {
    "timer": (MINT, MINT),
    "stopwatch": (SKY, SKY),
    "done": (AMBER, AMBER),
}
ACCENT = {"timer": MINT, "stopwatch": SKY}  # text accents
DONE = AMBER                                # text when time is up
ON_ACCENT = "#0b0d16"
GLOW = {"timer": "#2fbf8f", "stopwatch": "#3aa7e0"}  # soft bloom behind the ring

FULL_W, FULL_H = 240, 304
MINI_W, MINI_H = 140, 48
RING_D, RING_W = 146, 5
CX, CY = FULL_W // 2, 140
SEG_X, SEG_W = 10, 130  # Timer | Stopwatch tabs
PRESETS = [5, 15, 25, 45, 60]
SS = 3  # supersampling for smooth (anti-aliased) shapes

ICON_RESET = "\ue72c"
ICON_FLAG, ICON_CLOSE, ICON_PIN = "\ue7c1", "\ue8bb", "\ue718"
ICON_MINI, ICON_EXPAND, ICON_CLOUD = "\ue73f", "\ue740", "\ue753"
ICON_CHECK, ICON_MORE, ICON_ADD = "\ue73e", "\ue712", "\ue710"
TAG_Y = 52           # the tag line, between the top bar and the ring
TAG_COLOR_NAMES = dict(zip(db.TAG_COLORS, ["Mint", "Sky", "Lavender", "Pink", "Gold", "Peach",
                                           "Lime", "Teal", "Coral", "Silver"]))
UNTAGGED_COLOR = "#9aa3bf"


# ----------------------------------------------------------------------------- helpers
def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def mix(a, b, t):
    """Blend colour a toward b by t (0..1)."""
    ra, rb = rgb(a), rgb(b)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ra, rb))


def spaced(text):
    """Letter-spaced small caps for status labels: 'time's up' -> 'T I M E ' S   U P'."""
    return "   ".join(" ".join(w) for w in text.upper().split())


def round_corners(hwnd):
    """Windows 11 rounded corners + subtle border for a borderless window."""
    if not IS_WIN:
        return
    try:
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
        r, g, b = rgb(BORDER)
        col = ctypes.c_int(r | (g << 8) | (b << 16))
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(col), 4)
    except Exception:
        pass


def settings_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "StudyTimer")
    os.makedirs(path, exist_ok=True)
    return path


# ----------------------------------------------------------------------------- drawing
def img_pill(w, h, fill, alpha=255, outline=None):
    W, H = w * SS, h * SS
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    kw = {"outline": rgb(outline) + (255,), "width": SS} if outline else {}
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=H // 2, fill=rgb(fill) + (alpha,), **kw)
    return im.resize((w, h), Image.LANCZOS)


def img_circle(d, fill, alpha=255):
    D = d * SS
    im = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((0, 0, D - 1, D - 1), fill=rgb(fill) + (alpha,))
    return im.resize((d, d), Image.LANCZOS)


def draw_glyph(d, kind, size, color, scale=1.0):
    """Solid play / pause / check symbols, centred in a size x size box (already supersampled)."""
    col = rgb(color) + (255,)
    u = size * scale  # glyph box
    o = (size - u) / 2
    P = lambda x, y: (o + x * u, o + y * u)
    if kind == "play":
        pts = [P(0.38, 0.29), P(0.38, 0.71), P(0.73, 0.5)]
        d.polygon(pts, fill=col)
        d.line(pts + [pts[0]], fill=col, width=int(u * 0.06), joint="curve")
    elif kind == "pause":
        r = u * 0.035
        for x in (0.355, 0.545):
            d.rounded_rectangle((*P(x, 0.3), *P(x + 0.1, 0.7)), radius=r, fill=col)
    elif kind == "check":
        w = int(u * 0.075)
        pts = [P(0.31, 0.52), P(0.44, 0.65), P(0.7, 0.37)]
        d.line(pts, fill=col, width=w, joint="curve")
        for x, y in (pts[0], pts[-1]):
            d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=col)


def mix_rgb(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


_conic_cache = {}


def img_conic(S, c0, c1):
    """Square image whose colour goes c0 -> c1 -> c0 clockwise from 12 o'clock (cached).
    Going there and back means a full ring has no seam at the top."""
    key = (S, c0, c1)
    if key not in _conic_cache:
        im = Image.new("RGB", (S, S))
        d = ImageDraw.Draw(im)
        a, b = rgb(c0), rgb(c1)
        for i in range(360):
            d.pieslice((-S // 2, -S // 2, S + S // 2, S + S // 2), -90 + i, -90 + i + 1.6,
                       fill=mix_rgb(a, b, _ease(1 - abs(i / 180 - 1))))
        _conic_cache[key] = im
    return _conic_cache[key]


def _ease(t):
    return t * t * (3 - 2 * t)  # smoothstep


def img_linear(S, c0, c1):
    """Diagonal gradient, top-left c0 -> bottom-right c1."""
    v = Image.linear_gradient("L")
    g = Image.blend(v, v.rotate(90), 0.5).resize((S, S))
    return Image.composite(Image.new("RGB", (S, S), rgb(c1)), Image.new("RGB", (S, S), rgb(c0)), g)


def img_button(d, fill, kind, color, lighten=0.0):
    """Round button. fill: a colour, a (start, end) gradient, or None (icon only)."""
    D = d * SS
    im = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    if fill:
        mask = Image.new("L", (D, D), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, D - 1, D - 1), fill=255)
        c0, c1 = fill if isinstance(fill, tuple) else (fill, fill)
        if lighten:
            c0, c1 = mix(c0, "#ffffff", lighten), mix(c1, "#ffffff", lighten)
        im.paste(img_linear(D, c0, c1), mask=mask)
    draw_glyph(ImageDraw.Draw(im), kind, D, color)
    return im.resize((d, d), Image.LANCZOS)


def img_bar(w, h, grad):
    """Small rounded gradient bar (the active-tab underline)."""
    W, H = w * SS, h * SS
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=H // 2, fill=255)
    g = Image.linear_gradient("L").rotate(90).resize((W, H))
    col = Image.composite(Image.new("RGB", (W, H), rgb(grad[0])), Image.new("RGB", (W, H), rgb(grad[1])), g)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    im.paste(col, mask=mask)
    return im.resize((w, h), Image.LANCZOS)


def img_background(w, h, accent, glow_xy, glow_r, strength=0.13):
    grad = Image.linear_gradient("L").resize((w, h))
    base = Image.composite(Image.new("RGB", (w, h), rgb(BG_BOT)),
                           Image.new("RGB", (w, h), rgb(BG_TOP)), grad)
    mask = Image.new("L", (w, h), 0)
    gx, gy = glow_xy
    ImageDraw.Draw(mask).ellipse((gx - glow_r, gy - glow_r, gx + glow_r, gy + glow_r), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(glow_r * 0.55)).point(lambda v: int(v * strength))
    return Image.composite(Image.new("RGB", (w, h), rgb(accent)), base, mask)


def ring_pad(width):
    return width * 2


_track_cache = {}


def img_ring(d, width, progress, grad, glow=0.55):
    """Thin progress ring painted with a gradient along its length, round caps and a soft
    glow. grad = (start colour, end colour). Image is d + 2*pad square.
    Drawn at 2x and box-reduced (fast enough to redraw every frame); the track is cached."""
    RS = 2
    pad = ring_pad(width)
    size = d + 2 * pad
    S, wpx = size * RS, width * RS
    box = (pad * RS, pad * RS, S - pad * RS - 1, S - pad * RS - 1)
    key = (d, width)
    if key not in _track_cache:
        track = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(track).ellipse(box, outline=rgb(TRACK) + (255,), width=wpx)
        _track_cache[key] = track.reduce(RS)
    out = _track_cache[key].copy()
    if progress <= 0.0005:
        return out
    mask = Image.new("L", (S, S), 0)
    da = ImageDraw.Draw(mask)
    if progress >= 0.9995:
        da.ellipse(box, outline=255, width=wpx)
    else:
        start, end = -90.0, -90.0 + 360.0 * progress
        da.arc(box, start, end, fill=255, width=wpx)
        rc = (box[2] - box[0]) / 2 - wpx / 2 + 0.5
        c = S / 2
        for ang in (start, end):
            a = math.radians(ang)
            px, py = c + rc * math.cos(a), c + rc * math.sin(a)
            da.ellipse((px - wpx / 2, py - wpx / 2, px + wpx / 2, py + wpx / 2), fill=255)
    mask = mask.reduce(RS)
    arc = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    arc.paste(img_conic(size, *grad), mask=mask)
    if glow > 0:
        g = arc.filter(ImageFilter.GaussianBlur(width * 1.1))
        g.putalpha(g.getchannel("A").point(lambda v: int(v * glow)))
        out = Image.alpha_composite(out, g)
    return Image.alpha_composite(out, arc)


def img_app_icon(size=256):
    S = size * SS
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=S // 4, fill=rgb(BG_TOP) + (255,))
    w = S // 12
    box = (int(S * 0.2), int(S * 0.2), int(S * 0.8), int(S * 0.8))
    d.ellipse(box, outline=rgb("#262b42") + (255,), width=w)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).arc(box, -90, 180, fill=255, width=w)
    im.paste(img_conic(S, *GRAD["timer"]), mask=mask)
    return im.resize((size, size), Image.LANCZOS)


def make_chime(path):
    """A soft three-note chime (sine waves with gentle decay)."""
    rate = 44100
    notes = [(0.00, 659.25), (0.16, 783.99), (0.32, 1046.5)]  # E5 G5 C6
    length = 1.9
    n = int(rate * length)
    samples = [0.0] * n
    for start, freq in notes:
        s0 = int(start * rate)
        for i in range(n - s0):
            t = i / rate
            env = math.exp(-t * 3.2) * min(1.0, t * 200)
            samples[s0 + i] += 0.22 * env * (math.sin(2 * math.pi * freq * t)
                                             + 0.25 * math.sin(4 * math.pi * freq * t))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, v)) * 32000)) for v in samples))


# ----------------------------------------------------------------------------- app
class App:
    def __init__(self, root, clock=time.monotonic, settings_path=None, sound=True,
                 tray=False, show_event=None, history_path=None, today=None, db_path=None,
                 background_sync=True):
        self.root = root
        self.hidden = False
        self._calls = queue.Queue()   # actions from the tray thread, run on the Tk thread
        self._show_event = show_event  # set by a second launch: "bring the window back"
        self.tray = None
        self.tracker = None  # the study tracker window, while it is open
        self._tray_title = None
        self.clock = clock
        self.settings_path = settings_path or os.path.join(settings_dir(), "settings.json")
        data_dir = os.path.dirname(self.settings_path)
        cfg = self._load_settings()
        # database: main copy here, optional mirrored backup in a folder the user picks
        self.db_path = db_path or os.path.join(data_dir, db.DB_NAME)
        self.store = db.Store(self.db_path)
        self._import_old_history(history_path or os.path.join(data_dir, "history.json"))
        self.log = DailyLog(self.store.day_totals(), today)
        self._timer_prev = 0.0      # timer time already credited to today
        self._timer_session = None  # the timer run being recorded (saved every 30 s)
        self._last_flush = clock()
        self.sw_added = 0.0         # stopwatch time already added to today
        # tags: what the time being worked now is for (several at once are allowed)
        self.tag_picker = None
        self.tag_list = []
        self._reload_tags()
        self.tags_sel = [t for t in cfg.get("tags", []) if t in self.tag_ids()] \
            if isinstance(cfg.get("tags"), list) else []
        self._tagline_key = None
        self.backup_dir = cfg.get("backup_dir") or None
        self.sync_status = None     # result of the last backup (dict from db.sync_backup)
        self._sync_lock = threading.Lock()
        self._sync_wanted = threading.Event()
        self._last_sync_req = -1e9
        self.background_sync = background_sync
        if background_sync:
            threading.Thread(target=self._sync_worker, daemon=True).start()
        self.timer = Countdown(cfg.get("duration", 25 * 60), clock)
        self.stopwatch = Stopwatch(clock)
        self.mode = cfg.get("mode", "timer") if cfg.get("mode") in ACCENT else "timer"
        self.pinned = bool(cfg.get("pinned", True))
        self.opacity = float(min(1.0, max(0.35, cfg.get("opacity", 1.0))))
        self.compact = False
        self.sound = sound
        self.editing = None
        self.pointer_inside = True
        self._finish_t = None
        self._chime_jobs = []
        self._buttons = {}
        self._group_state = {}
        self._press = None
        self._dragging = False
        self._flash_msg = None
        self._ring_key = {}
        self._digit_cells = {}      # holder item -> [one text item per character]
        self._cell_cache = {}
        self._loop_job = None

        self.scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self._fonts()
        self._window_setup(cfg)
        self._images()
        self._build_full()
        self._build_mini()
        self.full.pack()
        self._apply_geometry(cfg.get("x"), cfg.get("y"))
        self._bind_keys()
        self.knob_x = self._knob_target()
        self.tray_hint_shown = bool(cfg.get("tray_hint_shown", False))
        if tray:
            self._start_tray()
        self._request_sync(force=True)  # also restores from the backup on a fresh install
        self.render()
        self.root.deiconify()
        self.root.after(30, self._win11_style)
        self._loop()

    # ------------------------------------------------------------------ setup
    def s(self, v):
        return int(round(v * self.scale))

    def _fonts(self):
        fams = set(tkfont.families(self.root))

        def pick(*names):
            return next((n for n in names if n in fams), "Segoe UI")

        self.f_digit = pick("Segoe UI Variable Display Light", "Segoe UI Light", "Segoe UI")
        self.f_text = pick("Segoe UI Variable Text Semibold", "Segoe UI Semibold", "Segoe UI")
        self.f_small = pick("Segoe UI Variable Text", "Segoe UI")
        self.f_icon = pick("Segoe Fluent Icons", "Segoe MDL2 Assets", "Segoe UI Symbol")
        F = lambda fam, px: tkfont.Font(self.root, family=fam, size=-self.s(px))
        self.digit_sizes = [(F(self.f_digit, px), F(self.f_digit, px * 0.45)) for px in (48, 44, 40, 36, 32, 28)]
        # compact pill: semibold digits (the light ones were too thin to read at a glance)
        f_mini = pick("Segoe UI Variable Display Semib", "Segoe UI Semibold", "Segoe UI")
        self.mini_digit = (F(f_mini, 28), F(f_mini, 15))
        self.font_icon_xs = F(self.f_icon, 8)
        self.font_tab = F(self.f_text, 11)
        self.font_chip = F(self.f_text, 11)
        self.font_sub = F(self.f_small, 10.5)
        self.font_status = F(self.f_text, 8.5)
        self.font_line = F(self.f_small, 10.5)
        self.font_icon_s = F(self.f_icon, 11)
        self.font_icon_m = F(self.f_icon, 13)
        self.font_icon_l = F(self.f_icon, 16)
        self.font_plus = F(self.f_text, 12)

    def _window_setup(self, cfg):
        r = self.root
        r.withdraw()
        r.title(APP_NAME)
        r.overrideredirect(True)
        r.configure(bg=BG_TOP)
        r.attributes("-topmost", self.pinned)
        r.attributes("-alpha", self.opacity)
        self._icon_img = ImageTk.PhotoImage(img_app_icon(64), master=r)
        r.iconphoto(True, self._icon_img)
        try:
            img_app_icon(256).save(os.path.join(settings_dir(), "icon.ico"),
                                   sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
        except Exception:
            pass
        r.protocol("WM_DELETE_WINDOW", self.close)

    def _hwnd(self):
        try:
            h = int(self.root.wm_frame(), 16)
            return h or ctypes.windll.user32.GetParent(self.root.winfo_id())
        except Exception:
            return ctypes.windll.user32.GetParent(self.root.winfo_id())

    def _win11_style(self):
        """Rounded corners, subtle border and a taskbar button for the borderless window."""
        if not IS_WIN:
            return
        try:
            hwnd = self._hwnd()
            round_corners(hwnd)
            u = ctypes.windll.user32
            GWL_EXSTYLE, WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = -20, 0x40000, 0x80
            style = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            new = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            if new != style:
                u.SetWindowLongW(hwnd, GWL_EXSTYLE, new)
                self.root.withdraw()
                self.root.after(10, self.root.deiconify)
        except Exception:
            pass

    def _images(self):
        s = self.s
        P = lambda im: ImageTk.PhotoImage(im, master=self.root)
        W, H = s(FULL_W), s(FULL_H)
        self.bg_full = {m: P(img_background(W, H, GLOW[m], (s(CX), s(CY)), s(100), 0.11)) for m in ACCENT}
        self.bg_mini = {m: P(img_background(s(MINI_W), s(MINI_H), GLOW[m], (s(MINI_W / 2), s(MINI_H / 2)),
                                            s(46), 0.08))
                        for m in ACCENT}
        self.bg_sample = {m: "#%02x%02x%02x" % img_background(W, H, GLOW[m], (s(CX), s(CY)), s(100), 0.11)
                          .getpixel((s(CX), s(CY))) for m in ACCENT}
        self.im_knob = {m: P(img_bar(s(18), s(3), GRAD[m])) for m in ACCENT}
        self.im_tab_hit = P(Image.new("RGBA", (s(SEG_W / 2), s(26)), (0, 0, 0, 0)))
        self.im_icon_n = P(Image.new("RGBA", (s(22), s(22)), (0, 0, 0, 0)))
        self.im_icon_h = P(img_circle(s(22), SURFACE_HI))
        # chips: plain numbers; a soft pill only on hover / for the chosen one
        self.im_chip_n = P(Image.new("RGBA", (s(36), s(22)), (0, 0, 0, 0)))
        self.im_chip_h = P(img_pill(s(36), s(22), SURFACE))
        self.im_chip_a = {m: P(img_pill(s(36), s(22), mix(BG_TOP, ACCENT[m], 0.13))) for m in ACCENT}
        self.im_add_n = P(img_pill(s(168), s(24), mix(BG_TOP, ACCENT["stopwatch"], 0.10)))
        self.im_add_h = P(img_pill(s(168), s(24), mix(BG_TOP, ACCENT["stopwatch"], 0.20)))
        # side buttons: bare icons, a faint circle on hover
        self.im_sec_n = P(Image.new("RGBA", (s(38), s(38)), (0, 0, 0, 0)))
        self.im_sec_h = P(img_circle(s(38), SURFACE))
        self.im_pri = {}
        for m, g in GRAD.items():
            for kind in ("play", "pause", "check"):
                self.im_pri[m, kind] = (P(img_button(s(50), g, kind, ON_ACCENT)),
                                        P(img_button(s(50), g, kind, ON_ACCENT, lighten=0.15)))
        self.im_tag_hit = P(Image.new("RGBA", (s(204), s(20)), (0, 0, 0, 0)))
        self.im_icon_xs_n = P(Image.new("RGBA", (s(18), s(18)), (0, 0, 0, 0)))
        self.im_icon_xs_h = P(img_circle(s(18), SURFACE_HI))
        rp = ring_pad(s(RING_W))
        self.im_ring = P(Image.new("RGBA", (s(RING_D) + 2 * rp, s(RING_D) + 2 * rp)))

    # ------------------------------------------------------------------ buttons
    def _add_button(self, c, tag, x, y, imgs, command, group, text=None, font=None,
                    fill=TEXT, cursor="hand2"):
        """imgs = (normal, hover) PhotoImages, or None for a text-only button."""
        items = []
        if imgs:
            items.append(c.create_image(x, y, image=imgs[0], tags=(tag, "btn", group)))
        t = None
        if text is not None:
            t = c.create_text(x, y, text=text, font=font, fill=fill, tags=(tag, "btn", group))
        self._buttons[tag] = dict(canvas=c, img=items[0] if items else None, imgs=imgs,
                                  text=t, command=command, hover=False)

        def enter(_e, tag=tag):
            b = self._buttons[tag]
            b["hover"] = True
            if b["img"] and b["imgs"]:
                c.itemconfigure(b["img"], image=b["imgs"][1])
            c.configure(cursor=cursor)

        def leave(_e, tag=tag):
            b = self._buttons[tag]
            b["hover"] = False
            if b["img"] and b["imgs"]:
                c.itemconfigure(b["img"], image=b["imgs"][0])
            c.configure(cursor="")

        c.tag_bind(tag, "<Enter>", enter)
        c.tag_bind(tag, "<Leave>", leave)
        return t

    def _set_btn_imgs(self, tag, imgs):
        b = self._buttons[tag]
        if b["imgs"] is imgs:
            return
        b["imgs"] = imgs
        b["canvas"].itemconfigure(b["img"], image=imgs[1] if b["hover"] else imgs[0])

    def _set_text(self, c, item, **kw):
        cur = {k: c.itemcget(item, k) for k in kw}
        changed = {k: v for k, v in kw.items() if str(cur[k]) != str(v)}
        if changed:
            c.itemconfigure(item, **changed)

    def _show(self, c, group, visible):
        key = (str(c), group)
        st = "normal" if visible else "hidden"
        if self._group_state.get(key) != st:
            self._group_state[key] = st
            c.itemconfigure(group, state=st)

    # ------------------------------------------------------------------ build
    def _build_full(self):
        s = self.s
        c = self.full = tk.Canvas(self.root, width=s(FULL_W), height=s(FULL_H), bd=0,
                                  highlightthickness=0, bg=BG_TOP)
        self.full_bg = c.create_image(0, 0, anchor="nw", image=self.bg_full[self.mode])

        # tabs: plain text, with a small gradient bar under the active one
        self.knob = c.create_image(0, s(37), anchor="nw", image=self.im_knob[self.mode], tags=("g_top",))
        self.tab_text = {}
        for i, (m, label) in enumerate((("timer", "Timer"), ("stopwatch", "Stopwatch"))):
            x = s(self._tab_center(m))
            c.create_image(x, s(25), image=self.im_tab_hit, tags=(f"tab_{m}", "btn", "g_top"))
            self.tab_text[m] = c.create_text(x, s(25), text=label, font=self.font_tab, fill=MUTED,
                                             tags=(f"tab_{m}", "btn", "g_top"))
            self._buttons[f"tab_{m}"] = dict(canvas=c, img=None, imgs=None, text=None, hover=False,
                                             command=lambda m=m: self.switch_mode(m))
            c.tag_bind(f"tab_{m}", "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(f"tab_{m}", "<Leave>", lambda e: c.configure(cursor=""))
        self.tab_dot = c.create_oval(0, 0, 0, 0, outline="", fill=ACCENT["timer"], state="hidden")

        # window icons
        ic = (self.im_icon_n, self.im_icon_h)
        self._add_button(c, "b_close", s(FULL_W - 18), s(25), ic, self.close, "g_top",
                         ICON_CLOSE, self.font_icon_s, MUTED)
        self.pin_text = self._add_button(c, "b_pin", s(FULL_W - 40), s(25), ic, self.toggle_pin,
                                         "g_top", ICON_PIN, self.font_icon_s, MUTED)
        self._add_button(c, "b_mini", s(FULL_W - 62), s(25), ic, self.toggle_compact, "g_top",
                         ICON_MINI, self.font_icon_s, MUTED)
        self.cloud_text = self._add_button(c, "b_cloud", s(FULL_W - 84), s(25), ic, self.open_backup_menu,
                                           "g_top", ICON_CLOUD, self.font_icon_s, FAINT)

        # tag line: "+ tag", or the chosen tags with their colour dots; click to pick tags
        c.create_image(s(CX), s(TAG_Y), image=self.im_tag_hit, tags=("b_tags", "btn", "g_tags"))
        self._buttons["b_tags"] = dict(canvas=c, img=None, imgs=None, text=None, hover=False,
                                       command=self.open_tag_picker)
        c.tag_bind("b_tags", "<Enter>", lambda e: self._tagline_hover(True))
        c.tag_bind("b_tags", "<Leave>", lambda e: self._tagline_hover(False))

        # ring + digits
        self.ring_item = c.create_image(s(CX), s(CY), image=self.im_ring)
        # the shown digits are one item per character (see _place_digits); these two only hold
        # the current text and stay hidden
        self.dig_main = c.create_text(0, 0, text="", state="hidden")
        self.dig_suf = c.create_text(0, 0, text="", state="hidden")
        self._buttons["digits"] = dict(canvas=c, img=None, imgs=None, text=None, hover=False,
                                       command=self.edit_start)
        c.tag_bind("digits", "<Enter>", lambda e: c.configure(
            cursor="xterm" if self._can_edit() else ""))
        c.tag_bind("digits", "<Leave>", lambda e: c.configure(cursor=""))
        self.sub = c.create_text(s(CX), s(CY - 33), text="", font=self.font_status, fill=MUTED)
        today_col = mix(MUTED, FAINT, 0.25)
        self.today_item = c.create_text(s(CX), s(CY + 31), text="", font=self.font_sub,
                                        fill=today_col, tags=("b_today", "btn"))
        self._buttons["b_today"] = dict(canvas=c, img=None, imgs=None, text=None, hover=False,
                                        command=self.open_tracker)
        c.tag_bind("b_today", "<Enter>", lambda e: (c.itemconfigure(self.today_item, fill=ACCENT["timer"]),
                                                    c.configure(cursor="hand2")))
        c.tag_bind("b_today", "<Leave>", lambda e: (c.itemconfigure(self.today_item, fill=today_col),
                                                    c.configure(cursor="")))

        # preset chips (timer, idle)
        x0 = (FULL_W - (36 * len(PRESETS) + 6 * (len(PRESETS) - 1))) / 2 + 18
        self.chip_tags = []
        for i, mins in enumerate(PRESETS):
            tag = f"chip_{mins}"
            self._add_button(c, tag, s(x0 + 42 * i), s(232), (self.im_chip_n, self.im_chip_h),
                             lambda m=mins: self.set_minutes(m), "g_chips", str(mins), self.font_chip, MUTED)
            self.chip_tags.append((tag, mins))
        self.line = c.create_text(s(CX), s(232), text="", font=self.font_line, fill=MUTED, tags=("g_line",))
        self.add_text = self._add_button(c, "b_add", s(CX), s(232), (self.im_add_n, self.im_add_h),
                                         self.add_stopwatch, "g_add", "", self.font_chip,
                                         ACCENT["stopwatch"])

        # controls
        sec = (self.im_sec_n, self.im_sec_h)
        self._add_button(c, "b_reset", s(CX - 58), s(274), sec, self.reset, "g_ctrl",
                         ICON_RESET, self.font_icon_m, mix(TEXT, MUTED, 0.35))
        self.pri_icon = "play"
        self._add_button(c, "b_toggle", s(CX), s(274), self.im_pri[self.mode, "play"],
                         self.toggle, "g_ctrl")
        self.third_text = self._add_button(c, "b_third", s(CX + 58), s(274), sec, self.third_action,
                                           "g_ctrl", "+1", self.font_plus, mix(TEXT, MUTED, 0.35))
        self._bind_canvas(c)

    def _build_mini(self):
        s = self.s
        c = self.mini = tk.Canvas(self.root, width=s(MINI_W), height=s(MINI_H), bd=0,
                                  highlightthickness=0, bg=BG_TOP)
        self.mini_bg = c.create_image(0, 0, anchor="nw", image=self.bg_mini[self.mode])
        self.mini_main = c.create_text(0, 0, text="", state="hidden")
        self.mini_suf = c.create_text(0, 0, text="", state="hidden")
        # small "expand" icon in the corner, only visible while the mouse is over the pill
        self._add_button(c, "m_expand", s(MINI_W - 11), s(11), (self.im_icon_xs_n, self.im_icon_xs_h),
                         self.toggle_compact, "g_mini", ICON_EXPAND, self.font_icon_xs, MUTED)
        self._bind_canvas(c)

    # ------------------------------------------------------------------ input
    def _bind_canvas(self, c):
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_motion)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Double-Button-1>", self._on_double)
        c.bind("<MouseWheel>", self._on_wheel)

    def _tag_under_pointer(self, c):
        for item in c.find_withtag("current"):
            tags = c.gettags(item)
            if "btn" in tags:
                return next(t for t in tags if t in self._buttons)
        return None

    def _on_press(self, e):
        self.root.focus_force()
        if self.editing:
            self.edit_commit()
        tag = self._tag_under_pointer(e.widget)
        if self.tag_picker and tag != "b_tags":
            self.tag_picker.close()  # clicking the main window closes the tag picker
        self._press = (e.x_root, e.y_root, *self._win_pos(), tag)
        self._dragging = False

    def _on_motion(self, e):
        if not self._press:
            return
        x0, y0, wx, wy, _tag = self._press
        dx, dy = e.x_root - x0, e.y_root - y0
        if not self._dragging and abs(dx) + abs(dy) > 4:
            self._dragging = True
        if self._dragging:
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _on_release(self, e):
        press, self._press = self._press, None
        if self._dragging:
            self._dragging = False
            self._save_settings()
            return
        if not press:
            return
        tag = self._tag_under_pointer(e.widget)
        if self.timer.state == FINISHED and tag not in ("b_close", "b_pin", "b_mini", "b_cloud", "m_expand", "b_third"):
            self.dismiss()
            return
        if tag and tag == press[4]:
            self._buttons[tag]["command"]()

    def _on_double(self, e):
        if self.compact and not self._tag_under_pointer(e.widget):
            self._press = None
            self.toggle_compact()
            return
        # Tk sends the 2nd click of a fast double-click here instead of <ButtonPress-1>:
        # treat it as a normal press so quick repeated clicks (e.g. "+1" twice) all count.
        self._on_press(e)

    def _on_wheel(self, e):
        step = 1 if e.delta > 0 else -1
        if self.compact or e.y < self.s(44):
            self.set_opacity(self.opacity + 0.05 * step)
        elif self.mode == "timer" and self.timer.state == IDLE and not self.editing:
            ctrl = e.state & 0x0004
            self.timer.adjust(step * (300 if ctrl else 60))
            self.render()

    def _bind_keys(self):
        r = self.root

        def key(fn):
            def handler(_e):
                if self.editing:
                    return None
                fn()
                return "break"
            return handler

        for seq, fn in (("<space>", self.toggle), ("<r>", self.reset), ("<R>", self.reset),
                        ("<l>", self.third_action), ("<L>", self.third_action),
                        ("<t>", self.next_mode), ("<T>", self.next_mode), ("<Tab>", self.next_mode),
                        ("<c>", self.toggle_compact), ("<C>", self.toggle_compact),
                        ("<p>", self.toggle_pin), ("<P>", self.toggle_pin),
                        ("<a>", self.add_stopwatch), ("<A>", self.add_stopwatch),
                        ("<s>", self.open_tracker), ("<S>", self.open_tracker),
                        ("<g>", self.open_tag_picker), ("<G>", self.open_tag_picker),
                        ("<Up>", lambda: self.arrow(60)), ("<Down>", lambda: self.arrow(-60)),
                        ("<Return>", self.edit_start), ("<Escape>", self.escape)):
            r.bind(seq, key(fn))
        r.bind("<Control-q>", lambda e: self.quit())
        r.bind("<Alt-F4>", lambda e: self.close())

    # ------------------------------------------------------------------ actions
    def switch_mode(self, mode):
        if mode not in ACCENT or mode == self.mode:
            return
        self.edit_cancel()
        self.mode = mode
        self.full.itemconfigure(self.full_bg, image=self.bg_full[mode])
        self.mini.itemconfigure(self.mini_bg, image=self.bg_mini[mode])
        self._ring_key.clear()
        self.render()

    def next_mode(self):
        self.switch_mode("stopwatch" if self.mode == "timer" else "timer")

    def toggle(self):
        if self.mode == "timer":
            if self.timer.state == FINISHED:
                self.dismiss()
            else:
                self.timer.toggle()
        else:
            self.stopwatch.toggle()
        self.render()

    def reset(self):
        if self.mode == "timer":
            self._credit_timer()  # time worked before a reset still counts
            self.dismiss() if self.timer.state == FINISHED else self.timer.reset()
        else:
            self.stopwatch.reset()
            self.sw_added = 0.0
        self.render()

    def third_action(self):
        if self.mode == "timer":
            if self.timer.state == FINISHED:
                self._stop_chime()
                self._finish_t = None
            self.timer.add_time(60)
        else:
            self.stopwatch.lap()
        self.render()

    def set_minutes(self, minutes):
        if self.timer.state == IDLE:
            self.timer.set_duration(minutes * 60)
            self._save_settings()
            self.render()

    def arrow(self, delta):
        if self.mode == "timer" and self.timer.state == IDLE:
            self.timer.adjust(delta)
            self.render()

    def toggle_pin(self):
        self.pinned = not self.pinned
        self.root.attributes("-topmost", self.pinned)
        self._save_settings()
        self.render()

    def set_opacity(self, value):
        self.opacity = round(min(1.0, max(0.35, value)), 2)
        self.root.attributes("-alpha", self.opacity)
        self.flash(f"opacity {int(self.opacity * 100)}%")
        self._save_settings()

    def toggle_compact(self):
        self.edit_cancel()
        if self.tag_picker:
            self.tag_picker.close()
        x, y = self._win_pos()
        self.compact = not self.compact
        (self.full if self.compact else self.mini).pack_forget()
        (self.mini if self.compact else self.full).pack()
        self._ring_key.clear()
        self._apply_geometry(x, y)
        self.render()

    def escape(self):
        if self.timer.state == FINISHED:
            self.dismiss()
        elif self.compact:
            self.toggle_compact()

    def dismiss(self):
        self._stop_chime()
        self._finish_t = None
        if self.timer.state == FINISHED:
            self.timer.reset()
        self.render()

    def flash(self, msg, ms=1400):
        self._flash_msg = (msg, self.clock() + ms / 1000)
        self.render()

    # ------------------------------------------------------------------ editing the timer
    def _can_edit(self):
        return self.mode == "timer" and self.timer.state == IDLE and not self.compact

    def edit_start(self):
        if not self._can_edit() or self.editing:
            return
        s = self.s
        e = tk.Entry(self.full, font=self.digit_sizes[2][0], justify="center", bd=0,
                     relief="flat", highlightthickness=0, width=7,
                     bg=self.bg_sample[self.mode], fg=TEXT, insertbackground=ACCENT[self.mode],
                     selectbackground=mix(SURFACE_HI, ACCENT[self.mode], 0.35), selectforeground=TEXT)
        e.insert(0, fmt_countdown(self.timer.duration))
        e.select_range(0, "end")
        e.icursor("end")
        win = self.full.create_window(s(CX), s(CY - 6), window=e, width=s(118))
        self.editing = (e, win)
        e.bind("<Return>", lambda _e: (self.edit_commit(), "break")[1])
        e.bind("<KP_Enter>", lambda _e: (self.edit_commit(), "break")[1])
        e.bind("<Escape>", lambda _e: (self.edit_cancel(), "break")[1])
        e.focus_force()
        self.render()

    def edit_commit(self):
        if not self.editing:
            return
        value = parse_duration(self.editing[0].get())
        self.edit_cancel()
        if value is None:
            self.flash("try 25, 1:30:00 or 90s", 2200)
        else:
            self.timer.set_duration(value)
            self._save_settings()
        self.render()

    def edit_cancel(self):
        if not self.editing:
            return
        e, win = self.editing
        self.editing = None
        self.full.delete(win)
        e.destroy()
        self.root.focus_force()
        self.render()

    # ------------------------------------------------------------------ finish + sound
    def _on_finish(self):
        self._finish_t = self.clock()
        if self.mode != "timer":
            self.switch_mode("timer")
        try:
            self.hidden = False
            self.root.deiconify()
            self.root.lift()
            if not self.pinned:
                self.root.attributes("-topmost", True)
                self.root.after(1500, lambda: self.root.attributes("-topmost", self.pinned))
        except tk.TclError:
            pass
        if self.sound:
            for i in range(3):
                self._chime_jobs.append(self.root.after(i * 2300, self._play_chime))

    def _play_chime(self):
        if not IS_WIN:
            self.root.bell()
            return
        try:
            import winsound
            path = os.path.join(settings_dir(), "chime.wav")
            if not os.path.exists(path):
                make_chime(path)
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:
            self.root.bell()

    def _stop_chime(self):
        for job in self._chime_jobs:
            try:
                self.root.after_cancel(job)
            except tk.TclError:
                pass
        self._chime_jobs = []
        if IS_WIN and self.sound:
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:
                pass

    # ------------------------------------------------------------------ rendering
    def _knob_target(self):
        return self.s(self._tab_center(self.mode) - 9)

    @staticmethod
    def _tab_center(mode):
        return SEG_X + SEG_W / 4 + (SEG_W / 2 if mode == "stopwatch" else 0)

    def _cell_w(self, font, ch):
        """Width of one character cell. Every digit gets the widest digit's width (tabular
        figures), so the time never shifts sideways when a narrow "1" comes or goes."""
        key = (str(font), ch.isdigit() or ch)
        w = self._cell_cache.get(key)
        if w is None:
            w = self._cell_cache[key] = (max(font.measure(d) for d in "0123456789") if ch.isdigit()
                                         else font.measure(ch))
        return w

    def _place_digits(self, c, main_item, suf_item, x, baseline, align, main, suffix, fonts, max_w,
                      color=TEXT, tags=("digits", "btn")):
        """Draw the time as one canvas item per character, each centred in a fixed-width cell.
        The size and position depend only on the shape of the text (e.g. "00:00.00"), not on
        its digits, so the time stays perfectly still while it counts (the stopwatch changes
        30 times a second)."""
        cells = lambda fm, fs: ([(ch, fm, self._cell_w(fm, ch)) for ch in main]
                                + [(ch, fs, self._cell_w(fs, ch)) for ch in suffix])
        for fm, fs in fonts:
            layout = cells(fm, fs)
            w = sum(cw for _ch, _f, cw in layout)
            if w <= max_w:
                break
        self._set_text(c, main_item, text=main)   # the hidden holders keep the plain text
        self._set_text(c, suf_item, text=suffix)
        pool = self._digit_cells.setdefault(main_item, [])
        if len(pool) < len(layout):
            while len(pool) < len(layout):
                pool.append(c.create_text(0, 0, text="", anchor="s", tags=tags))
            self._group_state.pop((str(c), tags[0]), None)  # new items: apply visibility again
        x0 = x - w / 2 if align == "center" else x
        for i, item in enumerate(pool):
            if i >= len(layout):
                self._set_text(c, item, text="")
                continue
            ch, f, cw = layout[i]
            self._set_text(c, item, text=ch, font=f, fill=color if i < len(main) else MUTED)
            c.coords(item, round(x0 + cw / 2), baseline + f.metrics("descent"))
            x0 += cw

    def _ring(self, which, photo, d, width, progress, color, glow):
        key = (round(progress * 1440), color, round(glow, 2))
        if self._ring_key.get(which) != key:
            self._ring_key[which] = key
            photo.paste(img_ring(d, width, progress, GRAD[color], glow))

    def _view_state(self):
        """Everything both views need: (progress, colour, main, suffix, subtitle, running, glow)."""
        now = self.clock()
        if self.mode == "timer":
            t = self.timer
            if t.state == FINISHED:
                pulse = 0.5 + 0.5 * math.sin((now - (self._finish_t or now)) * 4.0)
                return 1.0, "done", "00:00", "", "time's up", False, 0.35 + 0.6 * pulse
            prog = 1.0 if t.state == IDLE else t.progress
            sub = {IDLE: "ready", RUNNING: "focus", PAUSED: "paused"}[t.state]
            return prog, "timer", fmt_countdown(t.remaining), "", sub, t.state == RUNNING, 0.6
        sw = self.stopwatch
        e = sw.elapsed
        main, suf = split_stopwatch(e)
        sub = "running" if sw.running else ("paused" if e > 0 else "stopwatch")
        if sw.laps:
            sub = f"lap {len(sw.laps) + 1}" if sw.running else sub
        return (e % 60) / 60, "stopwatch", main, suf, sub, sw.running, 0.6

    def render(self):
        finished = self.timer.update()
        self._credit_timer()
        if finished:
            self._end_timer_session()
            self._on_finish()
        if self._flash_msg and self.clock() > self._flash_msg[1]:
            self._flash_msg = None
        if self.compact:
            self._render_mini()
        else:
            self._render_full()

    def _render_full(self):
        c, s = self.full, self.s
        prog, color, main, suf, sub, running, glow = self._view_state()
        finished = self.mode == "timer" and self.timer.state == FINISHED
        acc = ACCENT[self.mode]

        self._ring("full", self.im_ring, s(RING_D), s(RING_W), prog, color, glow)
        editing = bool(self.editing)
        self._show(c, "digits", not editing)
        self._place_digits(c, self.dig_main, self.dig_suf, s(CX), s(CY + 11), "center", main, suf,
                           self.digit_sizes, s(122))
        self.status = sub
        self._set_text(c, self.sub, text=spaced(sub), fill=DONE if finished else MUTED)
        self._set_text(c, self.today_item, text="today " + fmt_total(self.log.today))

        # tabs
        target = self._knob_target()
        self.knob_x += (target - self.knob_x) * 0.45
        if abs(target - self.knob_x) < 0.6:
            self.knob_x = target
        c.coords(self.knob, self.knob_x, s(37))
        c.itemconfigure(self.knob, image=self.im_knob[self.mode])
        for m, item in self.tab_text.items():
            self._set_text(c, item, fill=TEXT if m == self.mode else MUTED)
        other = "stopwatch" if self.mode == "timer" else "timer"
        other_running = self.stopwatch.running if other == "stopwatch" else self.timer.state == RUNNING
        if other_running:
            # measured from the font, not bbox(): bbox() is None while the top bar is hidden
            label = c.itemcget(self.tab_text[other], "text")
            right = s(self._tab_center(other)) + self.font_tab.measure(label) / 2
            r = s(2.5)
            c.coords(self.tab_dot, right + s(3), s(25) - r - s(5), right + s(3) + 2 * r, s(25) - s(5) + r)
            self._set_text(c, self.tab_dot, fill=ACCENT[other])
        self._set_text(c, self.pin_text, fill=acc if self.pinned else FAINT)
        if not self.backup_dir:
            cloud = FAINT
        elif self.sync_status and not self.sync_status["ok"]:
            cloud = DONE
        else:
            cloud = acc if self.sync_status else MUTED
        self._set_text(c, self.cloud_text, fill=cloud)

        # chips / info line
        idle_timer = self.mode == "timer" and self.timer.state == IDLE
        for tag, mins in self.chip_tags:
            active = self.timer.duration == mins * 60
            self._set_btn_imgs(tag, (self.im_chip_a[self.mode], self.im_chip_a[self.mode]) if active
                               else (self.im_chip_n, self.im_chip_h))
            self._set_text(c, self._buttons[tag]["text"], fill=acc if active else MUTED)
        if self.mode == "timer":
            st = self.timer.state
            if st == RUNNING:
                end = time.localtime(time.time() + self.timer.remaining)
                line = "ends at " + time.strftime("%I:%M %p", end).lstrip("0")
            elif st == PAUSED:
                line = f"{fmt_countdown(self.timer.remaining)} of {fmt_countdown(self.timer.duration)} left"
            elif st == FINISHED:
                line = "click anywhere to dismiss"
            else:
                line = ""
        else:
            laps = self.stopwatch.laps
            line = "   ".join(f"lap {i + 1}  {fmt_stopwatch(laps[i][0])}"
                              for i in range(len(laps) - 1, max(-1, len(laps) - 3), -1))
        message = self._flash_msg[0] if self._flash_msg else (
            "enter to set · esc to cancel" if editing else None)
        if message:
            line = message
        self._set_text(c, self.line, text=line, fill=DONE if finished else MUTED)

        chrome = self.pointer_inside or not running or editing
        self._render_tagline()
        self._show(c, "g_tags", chrome)
        self._show(c, "g_top", chrome)
        self._show(c, self.tab_dot, other_running and chrome)
        self._show(c, "g_ctrl", chrome)
        self._show(c, "g_chips", idle_timer and chrome and not message)
        show_add = (self.mode == "stopwatch" and not self.stopwatch.running
                    and self.sw_unadded() >= 1 and chrome and not message)
        if show_add:
            self._set_text(c, self.add_text,
                           text=f"+ add {split_stopwatch(self.sw_unadded())[0]} to today")
        self._show(c, "g_add", show_add)
        self._show(c, "g_line", (not idle_timer and not show_add) or bool(message))

        # buttons
        self.pri_icon = "check" if finished else ("pause" if running else "play")
        self._set_btn_imgs("b_toggle", self.im_pri["done" if finished else self.mode, self.pri_icon])
        if self.mode == "timer":
            self._set_text(c, self.third_text, text="+1", font=self.font_plus)
        else:
            self._set_text(c, self.third_text, text=ICON_FLAG, font=self.font_icon_m)

    def _render_tagline(self):
        """Redraw the tag line only when the chosen tags (or their names/colours) change."""
        sel = self.selected_tags()
        key = tuple((t["id"], t["name"], t["color"]) for t in sel)
        if key == self._tagline_key:
            return
        self._tagline_key = key
        c, s = self.full, self.s
        c.delete("tagline")
        hover = self._buttons["b_tags"]["hover"]
        tags = ("b_tags", "btn", "g_tags", "tagline")
        if not sel:
            self.tagline_text = "+ tag"
            c.create_text(s(CX), s(TAG_Y), text="+ tag", font=self.font_sub,
                          fill=ACCENT[self.mode] if hover else FAINT, tags=tags + ("tagname",))
        else:
            r, gap, sep = s(3), s(5), s(11)
            max_w = s(196)
            names = [t["name"] for t in sel]
            width = lambda parts, more: (sum(2 * r + gap + self.font_sub.measure(n) for n in parts)
                                         + sep * (len(parts) - 1)
                                         + (sep + self.font_sub.measure(more) if more else 0))
            k = len(sel)
            while k > 1 and width(names[:k], f"+{len(sel) - k}" if k < len(sel) else "") > max_w:
                k -= 1
            more = f"+{len(sel) - k}" if k < len(sel) else ""
            shown = sel[:k]
            if width(names[:k], more) > max_w:  # one very long name: cut it
                n = names[0]
                while len(n) > 1 and width([n + "\u2026"], more) > max_w:
                    n = n[:-1]
                names[0] = n + "\u2026"
            x = s(CX) - width(names[:k], more) / 2
            col = TEXT if hover else mix(MUTED, TEXT, 0.3)
            for t, n in zip(shown, names):
                c.create_oval(x, s(TAG_Y) - r, x + 2 * r, s(TAG_Y) + r, fill=t["color"], outline="", tags=tags)
                x += 2 * r + gap
                c.create_text(x, s(TAG_Y), text=n, font=self.font_sub, fill=col, anchor="w",
                              tags=tags + ("tagname",))
                x += self.font_sub.measure(n) + sep
            if more:
                c.create_text(x, s(TAG_Y), text=more, font=self.font_sub, fill=MUTED, anchor="w",
                              tags=tags + ("tagname",))
            self.tagline_text = "  ".join(names[:k]) + (f"  {more}" if more else "")
        self._group_state.pop((str(c), "g_tags"), None)  # new items: apply visibility again

    def _tagline_hover(self, on):
        c = self.full
        self._buttons["b_tags"]["hover"] = on
        c.configure(cursor="hand2" if on else "")
        col = (ACCENT[self.mode] if on else FAINT) if not self.tags_sel else (TEXT if on else mix(MUTED, TEXT, 0.3))
        c.itemconfigure("tagname", fill=col)

    def _render_mini(self):
        c, s = self.mini, self.s
        prog, color, main, suf, sub, running, glow = self._view_state()
        finished = self.mode == "timer" and self.timer.state == FINISHED
        # just the time: bright while running, softer when paused, peach when time is up
        col = DONE if finished else (TEXT if running else mix(MUTED, TEXT, 0.35))
        self._place_digits(c, self.mini_main, self.mini_suf, s(MINI_W / 2), s(MINI_H / 2) + s(10),
                           "center", main, suf, [self.mini_digit], s(124), color=col, tags=("mini_digits",))
        self._show(c, "g_mini", self.pointer_inside)

    def _update_pointer(self):
        try:
            px, py = self.root.winfo_pointerxy()
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            self.pointer_inside = x <= px < x + w and y <= py < y + h
        except tk.TclError:
            pass

    def _loop(self):
        # schedule the next frame first, so one bad frame can never freeze the clock
        self._loop_job = self.root.after(33, self._loop)
        while not self._calls.empty():
            self._calls.get_nowait()()
        if self._show_event and ctypes.windll.kernel32.WaitForSingleObject(self._show_event, 0) == 0:
            self.show()  # the app was launched again (e.g. from the taskbar): bring it back
        if self.hidden:
            self.render()  # keep the timer ticking (and finishing) while in the tray
        else:
            self._update_pointer()
            self.render()
        self._update_tray_title()
        if self.tracker:
            self.tracker.tick()

    # ------------------------------------------------------------------ geometry + settings
    def _apply_geometry(self, x=None, y=None):
        s = self.s
        w, h = (s(MINI_W), s(MINI_H)) if self.compact else (s(FULL_W), s(FULL_H))
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if x is None or y is None:
            x, y = sw - w - s(32), s(72)
        vx, vy = self.root.winfo_vrootx(), self.root.winfo_vrooty()
        vw = max(sw, self.root.winfo_vrootwidth())
        vh = max(sh, self.root.winfo_vrootheight())
        x = int(min(max(x, vx), vx + vw - w))
        y = int(min(max(y, vy), vy + vh - h))
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _load_settings(self):
        return self._load_json(self.settings_path)

    @staticmethod
    def _load_json(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    # ------------------------------------------------------------------ worked-today total
    def _import_old_history(self, path):
        """One time: move the totals from the old history.json into the database."""
        if os.path.exists(path) and not self.store.get_meta("imported_history"):
            self.store.import_day_totals(self._load_json(path))
            self.store.set_meta("imported_history", db.now_iso())
            try:
                os.replace(path, path + ".imported")
            except OSError:
                pass

    def _credit_timer(self):
        """Add the timer time that ran since the last call to today's total and to the
        current session. Uses the timer's own progress, so pauses and PC sleep beyond the
        end never count."""
        used = self.timer.elapsed
        if used > self._timer_prev:
            delta = used - self._timer_prev
            day = self.log._today()
            ses = self._timer_session
            if ses is None or ses["day"] != day:  # a new run, or it is past midnight
                if ses:
                    self._flush_session()
                ses = self._timer_session = dict(
                    id=db.new_id(), day=day, seconds=0.0, planned=float(self.timer.base),
                    tags=list(self.tags_sel),
                    started_at=(datetime.datetime.now() - datetime.timedelta(seconds=delta))
                    .isoformat(timespec="seconds"))
            ses["seconds"] += delta
            ses["dirty"] = True
            self.log.add(delta)
        elif used < self._timer_prev:  # the timer was reset or restarted: that run is over
            self._end_timer_session()
        self._timer_prev = used
        if self._timer_session and self._timer_session.get("dirty") and self.clock() - self._last_flush >= 30:
            self._flush_session()

    def _flush_session(self, force_sync=False):
        """Write the current timer run to the database."""
        ses = self._timer_session
        self._last_flush = self.clock()
        if ses and ses.get("dirty") and ses["seconds"] > 0:
            ses["dirty"] = False
            try:
                self.store.save_session(ses["id"], "timer", ses["day"], ses["started_at"], db.now_iso(),
                                        ses["seconds"], ses["planned"], tags=ses["tags"])
            except Exception:
                ses["dirty"] = True  # try again next time
            self._request_sync(force=force_sync)

    def _end_timer_session(self):
        self._flush_session(force_sync=True)
        self._timer_session = None

    def sw_unadded(self):
        return max(0.0, self.stopwatch.elapsed - self.sw_added)

    def add_stopwatch(self):
        """Add the stopwatch time not yet added to today's total (user's choice)."""
        extra = self.sw_unadded()
        if extra < 1:
            return
        now = datetime.datetime.now()
        try:
            self.store.save_session(db.new_id(), "stopwatch", self.log._today(),
                                    (now - datetime.timedelta(seconds=extra)).isoformat(timespec="seconds"),
                                    now.isoformat(timespec="seconds"), extra, None, tags=list(self.tags_sel))
        except Exception:
            self.flash("could not save - try again", 2200)
            return
        self.log.add(extra)
        self.sw_added = self.stopwatch.elapsed
        self._request_sync(force=True)
        self.flash(f"added {split_stopwatch(extra)[0]} to today", 1800)

    # ------------------------------------------------------------------ tags
    def _reload_tags(self):
        self.tag_list = self.store.tags()
        self._tagline_key = None

    def tag_ids(self):
        return [t["id"] for t in self.tag_list]

    def selected_tags(self):
        by_id = {t["id"]: t for t in self.tag_list}
        return [by_id[i] for i in self.tags_sel if i in by_id]

    def set_tags(self, ids):
        """Choose the tags for the time worked from now on (any number, in picker order).
        A running timer run that already has a minute or more is ended and a new row starts,
        so each row's tags stay true; under a minute, the run is simply re-tagged."""
        order = self.tag_ids()
        ids = sorted(dict.fromkeys(i for i in ids if i in order), key=order.index)
        if ids == self.tags_sel:
            return
        self.tags_sel = ids
        ses = self._timer_session
        if ses and set(ses["tags"]) != set(ids):
            if ses["seconds"] < 60:
                ses["tags"] = list(ids)
                ses["dirty"] = True
                self._flush_session()
            else:
                self._end_timer_session()
        self._tagline_key = None
        self._save_settings()
        self._tags_changed()

    def toggle_tag(self, tid):
        self.set_tags([t for t in self.tags_sel if t != tid] if tid in self.tags_sel
                      else self.tags_sel + [tid])

    def create_tag(self, name, select=True):
        """Add a tag (or find the one with that name) and choose it. Returns the tag or None."""
        t = self.store.add_tag(name)
        if t is None:
            return None
        self._reload_tags()
        if select and t["id"] not in self.tags_sel:
            self.set_tags(self.tags_sel + [t["id"]])
        self._tags_changed(sync=True)
        return t

    def rename_tag(self, tid, name):
        ok = self.store.rename_tag(tid, name)
        if ok:
            self._reload_tags()
            self._tags_changed(sync=True)
        return ok

    def recolor_tag(self, tid, color):
        self.store.set_tag_color(tid, color)
        self._reload_tags()
        self._tags_changed(sync=True)

    def move_tag(self, tid, step):
        self.store.move_tag(tid, step)
        self._reload_tags()
        self.tags_sel = sorted(self.tags_sel, key=self.tag_ids().index)
        self._tags_changed(sync=True)

    def delete_tag(self, tid):
        self._flush_session()
        self.store.delete_tag(tid)
        ses = self._timer_session
        if ses and tid in ses["tags"]:
            ses["tags"].remove(tid)
        self._reload_tags()
        if tid in self.tags_sel:
            self.tags_sel = [t for t in self.tags_sel if t != tid]
            self._save_settings()
        self._tags_changed(sync=True)

    def _tags_changed(self, sync=False):
        if sync:
            self._request_sync(force=True)
        if self.tag_picker:
            self.tag_picker.draw()
        if self.tracker:
            self.tracker.redraw()
        self.render()

    def open_tag_picker(self):
        """Open (or close, if open) the tag picker."""
        if self.compact:
            return
        if self.tag_picker:
            self.tag_picker.close()
        else:
            self.tag_picker = TagPicker(self)

    # ------------------------------------------------------------------ backup copy
    def _request_sync(self, force=False):
        """Ask for the backup to be brought up to date (at most every 5 min unless forced)."""
        if not self.backup_dir:
            return
        if not force and self.clock() - self._last_sync_req < 300:
            return
        self._last_sync_req = self.clock()
        if self.background_sync:
            self._sync_wanted.set()
        else:
            self._on_sync(self._run_sync())

    def _run_sync(self):
        folder = self.backup_dir
        if not folder:
            return None
        with self._sync_lock:
            return db.sync_backup(self.db_path, folder)

    def _sync_worker(self):
        """Background thread: never touches Tk, hands results back through self._calls."""
        while True:
            self._sync_wanted.wait()
            self._sync_wanted.clear()
            result = self._run_sync()
            self._calls.put(lambda r=result: self._on_sync(r))

    def _on_sync(self, result):
        if result is None:
            return
        self.sync_status = result
        if result["mode"] == "restored":
            self.log = DailyLog(self.store.day_totals(), self.log._today)
            self._reload_tags()
            self.tags_sel = [t for t in self.tags_sel if t in self.tag_ids()]
            self.flash("data restored from backup", 2600)

    def set_backup_dir(self, folder):
        folder = os.path.normpath(folder) if folder else None
        self.backup_dir = folder
        self.sync_status = None
        self._save_settings()
        if folder:
            self._flush_session()
            self._request_sync(force=True)
            self.flash("backup on", 1600)
        else:
            self.flash("backup off", 1600)

    def choose_backup_dir(self):
        from tkinter import filedialog
        start = self.backup_dir or db.detect_google_drive() or os.path.expanduser("~")
        self.root.attributes("-topmost", False)  # so the dialog isn't hidden behind us
        try:
            folder = filedialog.askdirectory(parent=self.root, initialdir=start, mustexist=True,
                                             title="Choose a folder for the backup (e.g. your Google Drive)")
        finally:
            self.root.attributes("-topmost", self.pinned)
        if folder:
            self.set_backup_dir(folder)

    def backup_status_text(self):
        if not self.backup_dir:
            return "Backup is off"
        r = self.sync_status
        if r is None:
            return "Backing up..."
        if not r["ok"]:
            return "Last backup failed: " + r["error"][:70]
        when = r["at"][11:16]
        return f"Last backup {when}  ({'restored' if r['mode'] == 'restored' else 'up to date'})"

    def open_backup_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        if self.backup_dir:
            m.add_command(label="Backup folder:  " + self.backup_dir, state="disabled")
        m.add_command(label=self.backup_status_text(), state="disabled")
        m.add_separator()
        m.add_command(label="Change backup folder..." if self.backup_dir else "Choose backup folder...",
                      command=self.choose_backup_dir)
        if self.backup_dir:
            m.add_command(label="Back up now", command=lambda: self._request_sync(force=True))
            m.add_command(label="Turn off backup", command=lambda: self.set_backup_dir(None))
        m.add_separator()
        m.add_command(label="Open data folder", command=self.open_data_folder)
        self.backup_menu = m
        x, y = self.root.winfo_pointerxy()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def open_tracker(self):
        """Open (or close, if open) the study tracker window."""
        if self.tracker:
            self.tracker.close()
        else:
            self.tracker = TrackerWindow(self)

    def open_data_folder(self):
        try:
            os.startfile(os.path.dirname(self.db_path))
        except Exception:
            pass

    def _win_pos(self):
        """Window position from the geometry we last set (winfo_x can lag behind a move)."""
        m = re.search(r"([+-]-?\d+)([+-]-?\d+)$", self.root.geometry())
        if m:
            return int(m.group(1).replace("+-", "-")), int(m.group(2).replace("+-", "-"))
        return self.root.winfo_x(), self.root.winfo_y()

    def _save_settings(self):
        x, y = self._win_pos()
        data = dict(x=x, y=y, mode=self.mode, duration=self.timer.base, pinned=self.pinned,
                    opacity=self.opacity, tray_hint_shown=getattr(self, "tray_hint_shown", False),
                    backup_dir=self.backup_dir, tags=self.tags_sel)
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError:
            pass

    # ------------------------------------------------------------------ tray / background
    def close(self):
        """The x button: keep running in the system tray (or quit if there is no tray)."""
        if not self.tray:
            self.quit()
            return
        self.edit_cancel()
        if self.tag_picker:
            self.tag_picker.close()
        self._save_settings()
        self._flush_session(force_sync=True)
        self.root.withdraw()
        self.hidden = True
        if not self.tray_hint_shown:
            self.tray_hint_shown = True
            self._save_settings()
            try:
                self.tray.notify("Still running here. Click the icon to show it again, "
                                 "right-click to quit.", APP_NAME)
            except Exception:
                pass

    def show(self):
        if self.hidden:
            self.hidden = False
            self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        if not self.pinned:
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def toggle_visible(self):
        self.close() if not self.hidden else self.show()

    def _start_tray(self):
        try:
            import pystray
        except Exception:
            return
        later = lambda fn: (lambda *_a: self._calls.put(fn))
        menu = pystray.Menu(
            pystray.MenuItem(lambda _i: "Show" if self.hidden else "Hide", later(self.toggle_visible),
                             default=True),
            pystray.MenuItem(lambda _i: "Pause" if self._active_running() else "Start", later(self.toggle)),
            pystray.MenuItem("Reset", later(self.reset)),
            pystray.MenuItem("Study tracker", later(self.open_tracker)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Study Timer", later(self.quit)),
        )
        self.tray = pystray.Icon("StudyTimer", img_app_icon(64), APP_NAME, menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _active_running(self):
        return self.timer.state == RUNNING if self.mode == "timer" else self.stopwatch.running

    def _update_tray_title(self):
        if not self.tray:
            return
        if self.timer.state == FINISHED:
            title = f"{APP_NAME} - time's up"
        elif self.timer.state in (RUNNING, PAUSED):
            word = "left" if self.timer.state == RUNNING else "left (paused)"
            title = f"{APP_NAME} - {fmt_countdown(self.timer.remaining)} {word}"
        elif self.stopwatch.running or self.stopwatch.elapsed > 0:
            title = f"{APP_NAME} - stopwatch {split_stopwatch(self.stopwatch.elapsed)[0]}"
        else:
            title = APP_NAME
        title += f"\ntoday {fmt_total(self.log.today)}"
        if title != self._tray_title:
            self._tray_title = title
            try:
                self.tray.title = title
            except Exception:
                pass

    def quit(self):
        self._credit_timer()
        self._flush_session()
        self._save_settings()
        if self.backup_dir:
            try:
                self._on_sync(self._run_sync())  # final backup before exiting
            except Exception:
                pass
        if self.tracker:
            self.tracker.close()
        if self.tag_picker:
            self.tag_picker.close()
        self.store.close()
        self._stop_chime()
        if self._loop_job:
            self.root.after_cancel(self._loop_job)
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()


# ----------------------------------------------------------------------------- study tracker
TRACK_EMPTY = "#1b2033"
TRACK_FUTURE = "#131726"
# 0 none, 1 <2h, 2 2-4h, 3 4-6h, 4 6-8h, 5 8h+ (max): mint shades, deep to near-white
LEVEL_COLORS = [TRACK_EMPTY, "#174a3b", "#1f7d5f", "#36b888", MINT, "#d6fbe9"]
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
ALL_TAGS = "all"     # tracker filter: every session
UNTAGGED_KEY = "__untagged__"


def tag_level_colors(color):
    """Heatmap shades for one tag, built like LEVEL_COLORS: deep to near-white."""
    return [TRACK_EMPTY] + [mix(TRACK_EMPTY, color, t) for t in (0.3, 0.55, 0.8)] + \
           [color, mix(color, "#ffffff", 0.7)]


def fit_text(font, text, max_px):
    """text, cut with an ellipsis so it is at most max_px wide."""
    if font.measure(text) <= max_px:
        return text
    while len(text) > 1 and font.measure(text + "\u2026") > max_px:
        text = text[:-1]
    return text + "\u2026"


def place_beside(root, anchor_xy, anchor_w, w, h, gap):
    """Geometry for a w x h window next to the main window (left of it if there is room)."""
    mx, my = anchor_xy
    vx, vy, vw, vh = virtual_screen(root)
    x = mx - w - gap
    if x < vx:
        x = mx + anchor_w + gap
    x = int(min(max(x, vx), vx + vw - w))
    y = int(min(max(my, vy), vy + vh - h))
    return f"{w}x{h}+{x}+{y}"


def img_cells(w, h, rects, radius=2):
    """All heatmap squares as one anti-aliased image. rects: [(x0, y0, x1, y1, colour)]."""
    W, H = w * SS, h * SS
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for x0, y0, x1, y1, col in rects:
        d.rounded_rectangle((x0 * SS, y0 * SS, x1 * SS - 1, y1 * SS - 1), radius=radius * SS,
                            fill=rgb(col) + (255,))
    return im.resize((w, h), Image.LANCZOS)


class TrackerWindow:
    """LeetCode-style year heatmap of hours studied per day, in its own floating window."""
    PAD, CELL, GAP, MGAP = 20, 9, 2.5, 6   # logical px
    GRID_Y = 74

    def __init__(self, app):
        self.app = app
        self.s = app.s
        self.view = "past"          # "past" = the past year, or a calendar year (int)
        self.tag_filter = ALL_TAGS  # ALL_TAGS, a tag id, or None (untagged time only)
        self.tag_rows = []          # the "By tag" rows drawn (dicts from tracker.tag_breakdown)
        self._last_refresh = 0.0
        self._press = None
        self._dragging = False
        self.cells = []             # [(x0, y0, x1, y1, date, seconds)] in canvas px
        self.cell_levels = {}       # date -> colour level (for tests and tooltips)
        s = self.s
        F = lambda fam, px: tkfont.Font(app.root, family=fam, size=-s(px))
        self.f_big = F(app.f_text, 22)
        self.f_text = F(app.f_small, 11.5)
        self.f_bold = F(app.f_text, 11.5)
        self.f_small = F(app.f_small, 10)
        self.f_icon = app.font_icon_s

        t = self.top = tk.Toplevel(app.root)
        t.withdraw()
        t.overrideredirect(True)
        t.configure(bg=BG_TOP)
        t.attributes("-topmost", app.pinned)
        self.c = tk.Canvas(t, bd=0, highlightthickness=0, bg=BG_TOP)
        self.c.pack()
        self.c.bind("<ButtonPress-1>", self._on_press)
        self.c.bind("<B1-Motion>", self._on_motion)
        self.c.bind("<ButtonRelease-1>", self._on_release)
        self.c.bind("<Motion>", self._on_hover)
        self.c.bind("<Leave>", lambda e: self._tooltip(None))
        self.c.tag_bind("tbtn", "<Enter>", lambda e: self.c.configure(cursor="hand2"))
        self.c.tag_bind("tbtn", "<Leave>", lambda e: self.c.configure(cursor=""))
        t.title("Study tracker")
        for key in ("<Escape>", "<s>", "<S>"):  # same keys as the main window: S toggles it
            t.bind(key, lambda e: self.close())
        self.draw()
        self._place()
        t.deiconify()
        t.after(20, lambda: round_corners(int(t.wm_frame(), 16)))
        t.focus_force()

    # -- data
    def _range(self):
        today = self.today()
        if self.view == "past":
            return tr.past_year_range(today)
        return tr.year_range(self.view)

    def today(self):
        return dt_date.fromisoformat(self.app.log._today())

    # -- drawing
    def draw(self):
        app, s, c = self.app, self.s, self.c
        c.delete("all")
        app._flush_session()        # so the tag numbers include the run going on right now
        tags = app.tag_list
        tag_days = app.store.tag_day_totals()
        all_days = dict(app.log.days)   # live: includes the session that is running right now
        if self.tag_filter not in (ALL_TAGS, None) and self.tag_filter not in app.tag_ids():
            self.tag_filter = ALL_TAGS  # that tag was deleted
        filt = self.tag_filter
        if filt == ALL_TAGS:
            days, colors, fname = all_days, LEVEL_COLORS, None
        else:
            tag = next((t for t in tags if t["id"] == filt), None)
            days = dict(tag_days.get(filt, {}))
            colors = tag_level_colors(tag["color"] if tag else UNTAGGED_COLOR)
            fname = tag["name"] if tag else tr.UNTAGGED.lower()
        data = tr.by_date(days)
        today = self.today()
        start, end = self._range()
        months = tr.layout(start, end)
        info = tr.summary(days, start, end, today)
        self.tag_rows = rows = tr.tag_breakdown(tag_days, tags, start, end, today,
                                                total=tr.range_seconds(all_days, start, end))

        pitch = self.CELL + self.GAP
        ncols = sum(len(cols) for _y, _m, cols in months)
        grid_w = ncols * pitch - self.GAP + (len(months) - 1) * self.MGAP
        W = max(560, int(self.PAD * 2 + grid_w))
        RY = 236                    # top of the "By tag" section
        hint = not any(r["id"] for r in rows)  # no tagged time yet: one line explaining tags
        H = RY + 26 + (len(rows) + hint) * self.ROW + 10
        self.W, self.H = W, H
        c.configure(width=s(W), height=s(H))
        self._bg = ImageTk.PhotoImage(img_background(s(W), s(H), GLOW["timer"], (s(W * 0.3), s(40)), s(180), 0.06),
                                      master=app.root)
        c.create_image(0, 0, anchor="nw", image=self._bg)

        # header: "152.5 hours studied in the past year"
        hours = info["total_seconds"] / 3600
        num = f"{hours:,.1f}" if hours < 100 else f"{hours:,.0f}"
        x = s(self.PAD)
        c.create_text(x, s(30), text=num, font=self.f_big, fill=TEXT, anchor="w", tags=("header",))
        x += self.f_big.measure(num) + s(8)
        span = "in the past year" if self.view == "past" else f"in {self.view}"
        what = f"hours of {fname}" if fname else "hours studied"
        what = fit_text(self.f_text, what, s(W - 300) - x)
        c.create_text(x, s(32), text=f"{what} {span}", font=self.f_text, fill=MUTED, anchor="w",
                      tags=("header",))
        self.header_text = f"{num} {what} {span}"

        # stats line
        best = info["best_day"]
        parts = [("Active days", str(info["active_days"])),
                 ("Max streak", str(info["max_streak"])),
                 ("Current streak", str(info["current_streak"])),
                 ("Best day", tr.fmt_hm(best[1]) if best else "-"),
                 ("Average", tr.fmt_hm(info["average_seconds"]))]
        self.stats_text = "   ".join(f"{k}: {v}" for k, v in parts)
        x = s(self.PAD)
        for k, v in parts:
            c.create_text(x, s(56), text=k + ": ", font=self.f_small, fill=MUTED, anchor="w")
            x += self.f_small.measure(k + ": ")
            c.create_text(x, s(56), text=v, font=self.f_bold, fill=TEXT, anchor="w")
            x += self.f_bold.measure(v) + s(16)

        # view selector + close
        label = ("Past year" if self.view == "past" else str(self.view)) + "  \u25be"
        bw = self.f_small.measure(label) / self.app.scale + 22
        self._sel_img = ImageTk.PhotoImage(img_pill(s(bw), s(24), SURFACE), master=app.root)
        self._sel_img_h = ImageTk.PhotoImage(img_pill(s(bw), s(24), SURFACE_HI), master=app.root)
        bx = W - 44 - bw / 2
        sel = c.create_image(s(bx), s(30), image=self._sel_img, tags=("t_view", "tbtn"))
        c.create_text(s(bx), s(30), text=label, font=self.f_small, fill=TEXT, tags=("t_view", "tbtn"))
        self._hover_swap("t_view", sel, self._sel_img, self._sel_img_h)
        # tag filter: "All tags", or one tag (its dot in front)
        flabel = fit_text(self.f_small, fname.capitalize() if filt is None else (fname or "All tags"), s(110))
        flabel += "  \u25be"
        dot = 0 if filt == ALL_TAGS else 12
        fw = self.f_small.measure(flabel) / self.app.scale + 22 + dot
        self._flt_img = ImageTk.PhotoImage(img_pill(s(fw), s(24), SURFACE), master=app.root)
        self._flt_img_h = ImageTk.PhotoImage(img_pill(s(fw), s(24), SURFACE_HI), master=app.root)
        fx = bx - bw / 2 - 8 - fw / 2
        flt = c.create_image(s(fx), s(30), image=self._flt_img, tags=("t_filter", "tbtn"))
        c.create_text(s(fx + dot / 2), s(30), text=flabel, font=self.f_small, fill=TEXT,
                      tags=("t_filter", "tbtn"))
        if dot:
            r, dx = 3, fx - fw / 2 + 12
            c.create_oval(s(dx - r), s(30 - r), s(dx + r), s(30 + r), fill=colors[4], outline="",
                          tags=("t_filter", "tbtn"))
        self._hover_swap("t_filter", flt, self._flt_img, self._flt_img_h)
        self.filter_label = flabel[:-3]
        self._x_n = ImageTk.PhotoImage(Image.new("RGBA", (s(22), s(22)), (0, 0, 0, 0)), master=app.root)
        self._x_h = ImageTk.PhotoImage(img_circle(s(22), SURFACE_HI), master=app.root)
        xb = c.create_image(s(W - 20), s(30), image=self._x_n, tags=("t_close", "tbtn"))
        c.create_text(s(W - 20), s(30), text=ICON_CLOSE, font=self.f_icon, fill=MUTED, tags=("t_close", "tbtn"))
        self._hover_swap("t_close", xb, self._x_n, self._x_h)

        # the grid
        x0 = (W - grid_w) / 2
        y0 = self.GRID_Y
        rects, self.cells, self.cell_levels = [], [], {}
        x = 0.0
        for i, (yy, mm, cols) in enumerate(months):
            mx = x
            for col in cols:
                for d in col:
                    secs = data.get(d, 0.0)
                    if d > today:
                        lvl, col_ = None, TRACK_FUTURE
                    else:
                        lvl = tr.level(secs)
                        col_ = colors[lvl]
                    r = tr.row_of(d)
                    cx0, cy0 = x, r * pitch
                    rects.append((cx0, cy0, cx0 + self.CELL, cy0 + self.CELL, col_))
                    self.cells.append((s(x0 + cx0), s(y0 + cy0), s(x0 + cx0 + self.CELL),
                                       s(y0 + cy0 + self.CELL), d, secs))
                    self.cell_levels[d] = lvl
                x += pitch
            label_x = (mx + x - self.GAP) / 2
            c.create_text(s(x0 + label_x), s(y0 + 7 * pitch + 10), text=MONTHS[mm - 1],
                          font=self.f_small, fill=MUTED)
            x += self.MGAP
        gh = 7 * pitch - self.GAP
        self._grid = ImageTk.PhotoImage(img_cells(s(grid_w), s(gh), [
            tuple(v * app.scale for v in r[:4]) + (r[4],) for r in rects], radius=2 * app.scale),
            master=app.root)
        c.create_image(s(x0), s(y0), anchor="nw", image=self._grid)

        # legend
        ly = y0 + 7 * pitch + 34
        c.create_text(s(self.PAD), s(ly), text="each step = 2 hours  \u00b7  8 hours or more is the max",
                      font=self.f_small, fill=FAINT, anchor="w")
        lx = W - self.PAD - self.f_small.measure("More") / app.scale
        c.create_text(s(lx), s(ly), text="More", font=self.f_small, fill=MUTED, anchor="w")
        lrects = []
        for i in range(5, -1, -1):
            lx -= self.CELL + 3
            lrects.append((lx, ly - self.CELL / 2, i))
        lx -= 6
        c.create_text(s(lx), s(ly), text="Less", font=self.f_small, fill=MUTED, anchor="e")
        lx0 = min(r[0] for r in lrects)
        self._legend = ImageTk.PhotoImage(img_cells(
            s((self.CELL + 3) * 6), s(self.CELL),
            [((r[0] - lx0) * app.scale, 0, (r[0] - lx0 + self.CELL) * app.scale, self.CELL * app.scale,
              colors[r[2]]) for r in lrects], radius=2 * app.scale), master=app.root)
        c.create_image(s(lx0), s(ly - self.CELL / 2), anchor="nw", image=self._legend)
        self.legend = [(s(r[0]), s(r[1]), s(r[0] + self.CELL), s(r[1] + self.CELL), r[2]) for r in lrects]

        self._draw_by_tag(rows, tags, W, RY, filt)

        self.tip_bg = c.create_rectangle(0, 0, 0, 0, fill=SURFACE_HI, outline=BORDER, state="hidden")
        self.tip = c.create_text(0, 0, text="", font=self.f_small, fill=TEXT, state="hidden")
        self._last_refresh = self.app.clock()

    ROW = 22

    def _draw_by_tag(self, rows, tags, W, RY, filt):
        """Horizontal bars: time per tag in the range, its share and the last 7 days.
        Clicking a row shows only that tag in the heatmap (click again for all)."""
        app, s, c = self.app, self.s, self.c
        P, ROW = self.PAD, self.ROW
        c.create_line(s(P), s(RY - 8), s(W - P), s(RY - 8), fill=BORDER)
        c.create_text(s(P), s(RY + 6), text="By tag", font=self.f_bold, fill=TEXT, anchor="w")
        x_time, x_share, x_week = W - P - 112, W - P - 66, W - P
        for x, label in ((x_time, "time"), (x_share, "share"), (x_week, "last 7 days")) if rows else ():
            c.create_text(s(x), s(RY + 6), text=label, font=self.f_small, fill=FAINT, anchor="e")
        if rows and app.store.multi_tagged_seconds() > 0:
            x = s(P) + self.f_bold.measure("By tag") + s(10)
            c.create_text(x, s(RY + 6), text="a session with several tags counts for each",
                          font=self.f_small, fill=FAINT, anchor="w")
        self.row_boxes = []
        self.by_tag_text = ""
        y_of = lambda i: RY + 26 + i * ROW + ROW / 2
        if rows:
            bx0, bx1 = P + 140, x_time - 64
            top = max(r["seconds"] for r in rows)
            bars = []
            for i, r in enumerate(rows):
                dim = filt != ALL_TAGS and filt != r["id"]
                col = r["color"] or UNTAGGED_COLOR
                length = max(6.0, (bx1 - bx0) * r["seconds"] / top)
                bars.append((0, i * ROW, bx1 - bx0, i * ROW + 6, TRACK_EMPTY))  # the track first
                bars.append((0, i * ROW, length, i * ROW + 6, mix(TRACK_EMPTY, col, 0.35) if dim else col))
            self._bars = ImageTk.PhotoImage(img_cells(s(bx1 - bx0), s((len(rows) - 1) * ROW + 6), [
                tuple(v * app.scale for v in b[:4]) + (b[4],) for b in bars], radius=3 * app.scale),
                master=app.root)
            c.create_image(s(bx0), s(y_of(0) - 3), anchor="nw", image=self._bars)
            self._row_hit = ImageTk.PhotoImage(Image.new("RGBA", (s(W - 2 * P + 12), s(ROW)), (0, 0, 0, 0)),
                                               master=app.root)
            for i, r in enumerate(rows):
                y = y_of(i)
                key = UNTAGGED_KEY if r["id"] is None else r["id"]
                chosen = filt == r["id"]
                dim = filt != ALL_TAGS and not chosen
                col = r["color"] or UNTAGGED_COLOR
                tg = (f"t_row:{key}", "tbtn")
                c.create_image(s(W / 2), s(y), image=self._row_hit, tags=tg)  # hit area: the whole row
                c.create_oval(s(P), s(y - 3.5), s(P + 7), s(y + 3.5), outline="", tags=tg,
                              fill=mix(BG_TOP, col, 0.4) if dim else col)
                name = fit_text(self.f_text, r["name"], s(bx0 - P - 24))
                c.create_text(s(P + 15), s(y), text=name, font=self.f_bold if chosen else self.f_text,
                              fill=FAINT if dim else (TEXT if r["id"] else MUTED), anchor="w", tags=tg)
                c.create_text(s(x_time), s(y), text=tr.fmt_hm(r["seconds"]), font=self.f_bold,
                              fill=FAINT if dim else TEXT, anchor="e", tags=tg)
                share = r["share"] * 100
                c.create_text(s(x_share), s(y), text=f"{share:.0f}%" if share >= 1 else "<1%",
                              font=self.f_small, fill=FAINT if dim else MUTED, anchor="e", tags=tg)
                c.create_text(s(x_week), s(y), text=tr.fmt_hm(r["last7"]) if r["last7"] >= 60 else "-",
                              font=self.f_small, fill=FAINT if dim else MUTED, anchor="e", tags=tg)
                self.row_boxes.append((key, r))
            self.by_tag_text = "  ".join(f"{r['name']} {tr.fmt_hm(r['seconds'])}" for r in rows)
        if not any(r["id"] for r in rows):
            c.create_text(s(P), s(y_of(len(rows))), font=self.f_small, fill=MUTED, anchor="w",
                          text="Tag your sessions to see where your time goes: "
                               "click \u201c+ tag\u201d above the timer, or press G.")

    def redraw(self):
        self.draw()
        self._place_keep()

    def set_filter(self, tag_filter):
        self.tag_filter = tag_filter
        self.redraw()

    def open_filter_menu(self):
        m = tk.Menu(self.top, tearoff=0)
        m.add_command(label="All tags", command=lambda: self.set_filter(ALL_TAGS))
        m.add_separator()
        for t in self.app.tag_list:
            m.add_command(label=t["name"], command=lambda i=t["id"]: self.set_filter(i))
        m.add_command(label=tr.UNTAGGED, command=lambda: self.set_filter(None))
        self.filter_menu = m
        x, y = self.top.winfo_pointerxy()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def _hover_swap(self, tag, item, normal, hover):
        c = self.c
        c.tag_bind(tag, "<Enter>", lambda e: (c.itemconfigure(item, image=hover), c.configure(cursor="hand2")))
        c.tag_bind(tag, "<Leave>", lambda e: (c.itemconfigure(item, image=normal), c.configure(cursor="")))

    def _place(self):
        """Open next to the main window (left of it if there is room), on the same screen."""
        r, s = self.app.root, self.s
        self.top.geometry(place_beside(r, self.app._win_pos(), r.winfo_width(), s(self.W), s(self.H), s(12)))

    # -- interaction
    def _tag_at(self):
        for item in self.c.find_withtag("current"):
            for t in self.c.gettags(item):
                if t in ("t_view", "t_close", "t_filter") or t.startswith("t_row:"):
                    return t
        return None

    def _on_press(self, e):
        self._press = (e.x_root, e.y_root, self.top.winfo_x(), self.top.winfo_y(), self._tag_at())
        self._dragging = False

    def _on_motion(self, e):
        if not self._press or self._press[4]:
            return
        x0, y0, wx, wy, _t = self._press
        if abs(e.x_root - x0) + abs(e.y_root - y0) > 4:
            self._dragging = True
        if self._dragging:
            self.top.geometry(f"+{wx + e.x_root - x0}+{wy + e.y_root - y0}")

    def _on_release(self, e):
        press, self._press = self._press, None
        if self._dragging or not press:
            self._dragging = False
            return
        tag = self._tag_at()
        if not tag or tag != press[4]:
            return
        if tag == "t_close":
            self.close()
        elif tag == "t_view":
            self.open_view_menu()
        elif tag == "t_filter":
            self.open_filter_menu()
        else:  # a "By tag" row: show only that tag, or everything again
            key = tag.split(":", 1)[1]
            tid = None if key == UNTAGGED_KEY else key
            self.set_filter(ALL_TAGS if self.tag_filter == tid else tid)

    def open_view_menu(self):
        m = tk.Menu(self.top, tearoff=0)
        m.add_command(label="Past year", command=lambda: self.set_view("past"))
        for y in tr.available_years(self.app.log.days, self.today()):
            m.add_command(label=str(y), command=lambda y=y: self.set_view(y))
        self.view_menu = m
        x, y = self.top.winfo_pointerxy()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def set_view(self, view):
        self.view = view
        self.draw()
        self._place_keep()

    def _place_keep(self):
        """Resize in place after the content width changed."""
        g = self.top.geometry()
        pos = g[g.index("+"):] if "+" in g else ""
        self.top.geometry(f"{self.s(self.W)}x{self.s(self.H)}{pos}")

    def cell_at(self, x, y):
        for x0, y0, x1, y1, d, secs in self.cells:
            if x0 <= x < x1 and y0 <= y < y1:
                return d, secs
        return None

    def _on_hover(self, e):
        if self._press:
            return
        hit = self.cell_at(e.x, e.y)
        if hit:
            d, secs = hit
            if d > self.today():
                text = d.strftime("%a, %b %d, %Y").replace(" 0", " ")
            else:
                what = tr.fmt_hm(secs) + " studied" if secs >= tr.ACTIVE_SECONDS else "No study"
                text = f"{what}  \u00b7  " + d.strftime("%a, %b %d, %Y").replace(" 0", " ")
            self._tooltip(text, e.x, e.y)
            return
        for x0, y0, x1, y1, lvl in self.legend:
            if x0 <= e.x < x1 and y0 <= e.y < y1:
                self._tooltip(tr.LEVEL_LABELS[lvl], e.x, e.y)
                return
        self._tooltip(None)

    def _tooltip(self, text, x=0, y=0):
        c, s = self.c, self.s
        if not text:
            c.itemconfigure(self.tip, state="hidden")
            c.itemconfigure(self.tip_bg, state="hidden")
            self.tip_text = None
            return
        self.tip_text = text
        w = self.f_small.measure(text) + s(16)
        h = s(22)
        tx = min(max(x, w / 2 + s(4)), s(self.W) - w / 2 - s(4))
        ty = y - s(20) if y > s(40) else y + s(24)
        c.coords(self.tip_bg, tx - w / 2, ty - h / 2, tx + w / 2, ty + h / 2)
        c.coords(self.tip, tx, ty)
        c.itemconfigure(self.tip, text=text, state="normal")
        c.itemconfigure(self.tip_bg, state="normal")
        c.tag_raise(self.tip_bg)
        c.tag_raise(self.tip)

    def tick(self):
        """Called by the app loop: keep the numbers live while studying (every 30 s)."""
        if self.app.clock() - self._last_refresh >= 30 and not self._press:
            self.draw()

    def close(self):
        if self.app.tracker is self:
            self.app.tracker = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass


# ----------------------------------------------------------------------------- tag picker
class TagPicker:
    """Small floating list of tags: click to choose one or more, type to add a new one,
    "..." on a row to rename, recolour, move or delete it."""
    W, HEAD, ROW, MAX_ROWS = 224, 46, 28, 10   # logical px

    def __init__(self, app):
        self.app = app
        self.s = s = app.s
        self.offset = 0             # first row shown (the list scrolls past MAX_ROWS)
        self.renaming = None        # (tag id, Entry, canvas window) while renaming inline
        self.message = None
        self.rows = []              # tag ids, in the order shown
        F = lambda fam, px: tkfont.Font(app.root, family=fam, size=-s(px))
        self.f_title = F(app.f_text, 12)
        self.f_text = F(app.f_small, 11.5)
        self.f_bold = F(app.f_text, 11.5)
        self.f_small = F(app.f_small, 10)
        P = lambda im: ImageTk.PhotoImage(im, master=app.root)
        self.im_row_n = P(Image.new("RGBA", (s(self.W - 12), s(self.ROW - 2)), (0, 0, 0, 0)))
        self.im_row_h = P(img_pill(s(self.W - 12), s(self.ROW - 2), SURFACE))
        self.im_x_n = P(Image.new("RGBA", (s(22), s(22)), (0, 0, 0, 0)))
        self.im_x_h = P(img_circle(s(22), SURFACE_HI))

        t = self.top = tk.Toplevel(app.root)
        t.withdraw()
        t.overrideredirect(True)
        t.configure(bg=BG_TOP)
        t.attributes("-topmost", True)
        t.title("Tags")
        self.c = tk.Canvas(t, bd=0, highlightthickness=0, bg=BG_TOP)
        self.c.pack()
        self.c.bind("<ButtonRelease-1>", self._on_release)
        self.c.bind("<ButtonPress-1>", self._on_press)
        self.c.bind("<MouseWheel>", self._on_wheel)
        self._press = None
        # the "new tag" box (stays the same widget across redraws)
        self.entry = tk.Entry(self.c, font=self.f_text, bd=0, relief="flat", highlightthickness=0,
                              bg=SURFACE, fg=TEXT, insertbackground=MINT,
                              selectbackground=mix(SURFACE_HI, MINT, 0.35), selectforeground=TEXT)
        self.entry.bind("<Return>", lambda e: (self.add_from_entry(), "break")[1])
        self.entry.bind("<KP_Enter>", lambda e: (self.add_from_entry(), "break")[1])
        self.entry.bind("<Escape>", lambda e: (self._entry_escape(), "break")[1])
        t.bind("<Escape>", lambda e: self.close())
        self.draw()
        self._place()
        self._placed = True
        t.deiconify()
        t.after(20, lambda: round_corners(int(t.wm_frame(), 16)))
        t.focus_force()
        self.entry.focus_set()

    # -- drawing
    def draw(self):
        if self.renaming:
            self.rename_cancel()
        app, s, c = self.app, self.s, self.c
        c.delete("all")
        tags = app.tag_list
        sel = set(app.tags_sel)
        n = len(tags)
        self.offset = min(max(0, self.offset), max(0, n - self.MAX_ROWS))
        shown = tags[self.offset:self.offset + self.MAX_ROWS]
        self.rows = [t["id"] for t in shown]
        W = self.W
        H = self.HEAD + max(1, len(shown)) * self.ROW + 50
        self.H = H
        c.configure(width=s(W), height=s(H))
        self._bg = ImageTk.PhotoImage(img_background(s(W), s(H), GLOW["timer"], (s(W / 2), s(20)), s(120), 0.06),
                                      master=app.root)
        c.create_image(0, 0, anchor="nw", image=self._bg)

        c.create_text(s(16), s(22), text="Tags", font=self.f_title, fill=TEXT, anchor="w")
        hint = self.message or ("pick one or more" if not sel else f"{len(sel)} chosen")
        self.hint_text = hint
        c.create_text(s(16) + self.f_title.measure("Tags") + s(8), s(23), text=hint, font=self.f_small,
                      fill=AMBER if self.message else FAINT, anchor="w")
        xb = c.create_image(s(W - 18), s(22), image=self.im_x_n, tags=("p_close", "pbtn"))
        c.create_text(s(W - 18), s(22), text=ICON_CLOSE, font=app.font_icon_s, fill=MUTED,
                      tags=("p_close", "pbtn"))
        self._hover(("p_close",), xb, self.im_x_n, self.im_x_h)
        if sel:
            c.create_text(s(W - 36), s(23), text="clear", font=self.f_small, fill=MUTED, anchor="e",
                          tags=("p_clear", "pbtn"))

        if not shown:
            c.create_text(s(W / 2), s(self.HEAD + self.ROW / 2), text="no tags yet: type one below",
                          font=self.f_small, fill=FAINT)
        for i, t in enumerate(shown):
            y = self.HEAD + i * self.ROW + self.ROW / 2
            on = t["id"] in sel
            row = f"p_row:{t['id']}"
            more = f"p_more:{t['id']}"
            bg = c.create_image(s(W / 2), s(y), image=self.im_row_n, tags=(row, "pbtn"))
            c.create_oval(s(18), s(y - 4), s(26), s(y + 4), fill=t["color"], outline="", tags=(row, "pbtn"))
            name = fit_text(self.f_text, t["name"], s(W - 100))
            c.create_text(s(34), s(y), text=name, font=self.f_bold if on else self.f_text,
                          fill=TEXT if on else MUTED, anchor="w", tags=(row, "pbtn"))
            if on:
                c.create_text(s(W - 46), s(y), text=ICON_CHECK, font=app.font_icon_s, fill=t["color"],
                              tags=(row, "pbtn"))
            mi = c.create_text(s(W - 20), s(y), text=ICON_MORE, font=app.font_icon_s, fill=FAINT,
                               state="hidden", tags=(more, "pbtn"))
            self._hover((row, more), bg, self.im_row_n, self.im_row_h, show=mi)
        if n > self.MAX_ROWS:
            c.create_text(s(W - 16), s(self.HEAD - 6), anchor="e", font=self.f_small, fill=FAINT,
                          text=f"{self.offset + 1}-{self.offset + len(shown)} of {n}  \u00b7  scroll")

        # new tag
        y = H - 26
        c.create_text(s(20), s(y), text=ICON_ADD, font=app.font_icon_s, fill=MINT)
        c.create_window(s(34), s(y), window=self.entry, anchor="w", width=s(W - 50), height=s(24))
        if getattr(self, "_placed", False):
            self._resize()

    def _hover(self, tags, item, normal, hover, show=None):
        c = self.c

        def on(_e):
            c.itemconfigure(item, image=hover)
            if show:
                c.itemconfigure(show, state="normal")
            c.configure(cursor="hand2")

        def off(_e):
            c.itemconfigure(item, image=normal)
            if show:
                c.itemconfigure(show, state="hidden")
            c.configure(cursor="")
        for t in tags:
            c.tag_bind(t, "<Enter>", on)
            c.tag_bind(t, "<Leave>", off)

    def _place(self):
        r, s = self.app.root, self.s
        self.top.geometry(place_beside(r, self.app._win_pos(), r.winfo_width(), s(self.W), s(self.H), s(8)))

    def _resize(self):
        g = self.top.geometry()
        pos = g[g.index("+"):] if "+" in g else ""
        self.top.geometry(f"{self.s(self.W)}x{self.s(self.H)}{pos}")

    # -- interaction
    def _tag_at(self):
        for item in self.c.find_withtag("current"):
            for t in self.c.gettags(item):
                if t.startswith("p_"):
                    return t
        return None

    def _on_press(self, e):
        if self.renaming and self._tag_at() != f"p_row:{self.renaming[0]}":
            self.rename_commit()
        self._press = self._tag_at()

    def _on_release(self, e):
        press, self._press = self._press, None
        tag = self._tag_at()
        if not tag or tag != press:
            return
        self.message = None
        if tag == "p_close":
            self.close()
        elif tag == "p_clear":
            self.app.set_tags([])
        elif tag.startswith("p_row:"):
            self.app.toggle_tag(tag.split(":", 1)[1])
        elif tag.startswith("p_more:"):
            self.open_tag_menu(tag.split(":", 1)[1])

    def _on_wheel(self, e):
        step = -1 if e.delta > 0 else 1
        if len(self.app.tag_list) > self.MAX_ROWS:
            self.offset += step
            self.draw()

    def _entry_escape(self):
        if self.entry.get():
            self.entry.delete(0, "end")
        else:
            self.close()

    def add_from_entry(self):
        name = self.entry.get()
        if not db.clean_tag_name(name):
            self.close()  # Enter on an empty box: done
            return
        self.entry.delete(0, "end")
        t = self.app.create_tag(name)
        if t:  # scroll so the new (or found) tag is visible
            ids = self.app.tag_ids()
            i = ids.index(t["id"])
            if not (self.offset <= i < self.offset + self.MAX_ROWS):
                self.offset = i - self.MAX_ROWS + 1
            self.draw()

    def open_tag_menu(self, tid):
        tag = next((t for t in self.app.tag_list if t["id"] == tid), None)
        if not tag:
            return
        m = tk.Menu(self.top, tearoff=0)
        m.add_command(label="Rename", command=lambda: self.rename_start(tid))
        colours = tk.Menu(m, tearoff=0)
        self._color_var = tk.StringVar(self.top, value=tag["color"])
        for col in db.TAG_COLORS:
            colours.add_radiobutton(label=TAG_COLOR_NAMES[col], value=col, variable=self._color_var,
                                    command=lambda col=col: self.app.recolor_tag(tid, col))
        m.add_cascade(label="Colour", menu=colours)
        ids = self.app.tag_ids()
        m.add_command(label="Move up", command=lambda: self.app.move_tag(tid, -1),
                      state="normal" if ids.index(tid) > 0 else "disabled")
        m.add_command(label="Move down", command=lambda: self.app.move_tag(tid, 1),
                      state="normal" if ids.index(tid) < len(ids) - 1 else "disabled")
        m.add_separator()
        m.add_command(label="Delete...", command=lambda: self.delete(tid))
        self.tag_menu = m
        x, y = self.top.winfo_pointerxy()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def delete(self, tid, confirm=None):
        from tkinter import messagebox
        tag = next((t for t in self.app.tag_list if t["id"] == tid), None)
        if not tag:
            return
        secs = self.app.store.tag_seconds(tid)
        if secs >= 60:
            ask = confirm or (lambda title, msg: messagebox.askyesno(title, msg, parent=self.top))
            if not ask("Delete tag", f"Delete \u201c{tag['name']}\u201d?\n\nIts {tr.fmt_hm(secs)} stay in your "
                                     "daily totals, but no longer count for this tag."):
                return
        self.app.delete_tag(tid)

    def rename_start(self, tid):
        if tid not in self.rows:
            return
        s, c = self.s, self.c
        tag = next(t for t in self.app.tag_list if t["id"] == tid)
        y = self.HEAD + self.rows.index(tid) * self.ROW + self.ROW / 2
        e = tk.Entry(c, font=self.f_bold, bd=0, relief="flat", highlightthickness=0, bg=SURFACE_HI, fg=TEXT,
                     insertbackground=tag["color"], selectbackground=mix(SURFACE_HI, tag["color"], 0.35),
                     selectforeground=TEXT)
        e.insert(0, tag["name"])
        e.select_range(0, "end")
        win = c.create_window(s(32), s(y), window=e, anchor="w", width=s(self.W - 62), height=s(self.ROW - 6))
        self.renaming = (tid, e, win)
        e.bind("<Return>", lambda _e: (self.rename_commit(), "break")[1])
        e.bind("<KP_Enter>", lambda _e: (self.rename_commit(), "break")[1])
        e.bind("<Escape>", lambda _e: (self.rename_cancel(), "break")[1])
        e.focus_force()

    def rename_commit(self):
        if not self.renaming:
            return
        tid, e, _w = self.renaming
        name = e.get()
        self.rename_cancel()
        tag = next((t for t in self.app.tag_list if t["id"] == tid), None)
        if tag and db.clean_tag_name(name) != tag["name"]:
            if not self.app.rename_tag(tid, name):
                self.message = "that name is taken" if db.clean_tag_name(name) else "a tag needs a name"
                self.draw()

    def rename_cancel(self):
        if not self.renaming:
            return
        _tid, e, win = self.renaming
        self.renaming = None
        self.c.delete(win)
        e.destroy()
        self.entry.focus_set()

    def close(self):
        if self.app.tag_picker is self:
            self.app.tag_picker = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        try:
            self.app.root.focus_force()
        except tk.TclError:
            pass


def virtual_screen(root):
    """(x, y, width, height) of the whole desktop across all monitors, in pixels."""
    if IS_WIN:
        try:
            u = ctypes.windll.user32
            return u.GetSystemMetrics(76), u.GetSystemMetrics(77), u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        except Exception:
            pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


# ----------------------------------------------------------------------------- entry
def enable_dpi_awareness():
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def single_instance():
    """Returns the 'show' event for this (first) instance, or None if another copy is
    already running - in that case it has been asked to show its window."""
    if not IS_WIN:
        return None
    k = ctypes.windll.kernel32
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CreateEventW.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.SetEvent.argtypes = [ctypes.c_void_p]
    mutex = k.CreateMutexW(None, False, "Local\\StudyTimer.SingleInstance")
    already = k.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    event = k.CreateEventW(None, False, False, "Local\\StudyTimer.Show")  # auto-reset
    if already:
        k.SetEvent(event)
        sys.exit(0)
    single_instance.mutex = mutex  # keep the handle alive for the life of the process
    return event


def main():
    enable_dpi_awareness()
    show_event = single_instance()
    root = tk.Tk()
    App(root, tray=True, show_event=show_event)
    root.mainloop()


if __name__ == "__main__":
    main()
