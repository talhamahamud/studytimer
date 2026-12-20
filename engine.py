"""Time-keeping logic for Study Timer (no UI code here, so it can be tested on its own)."""
import datetime
import math
import re
import time

MAX_DURATION = 9 * 3600 + 59 * 60 + 59  # 9:59:59

IDLE, RUNNING, PAUSED, FINISHED = "idle", "running", "paused", "finished"


# --------------------------------------------------------------------------- formatting
def fmt_countdown(seconds):
    """Countdown display. Rounds *up* so 25:00 shows at start and 00:01 until it ends."""
    total = int(math.ceil(seconds - 1e-9)) if seconds > 0 else 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def split_stopwatch(seconds):
    """Stopwatch display as (main, suffix), e.g. ('01:05', '.42')."""
    cs_total = int(max(0.0, seconds) * 100 + 1e-6)
    h = cs_total // 360000
    m = (cs_total // 6000) % 60
    s = (cs_total // 100) % 60
    cs = cs_total % 100
    if h:
        return f"{h}:{m:02d}:{s:02d}", ""
    return f"{m:02d}:{s:02d}", f".{cs:02d}"


def fmt_stopwatch(seconds):
    main, suffix = split_stopwatch(seconds)
    return main + suffix


def fmt_total(seconds):
    """Worked-today total: '0m', '45m', '1h 05m'."""
    minutes = int(max(0.0, seconds) // 60)
    h, m = divmod(minutes, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def parse_duration(text):
    """Parse what the user typed into the timer.

    "25" -> 25 min, "1.5" -> 90 s, "25:30" -> mm:ss, "1:30:00" -> h:mm:ss,
    "1h30m", "45m", "90s", "1h 5m 10s". Returns seconds, or None if not valid.
    """
    t = text.strip().lower().replace(" ", "")
    if not t:
        return None
    total = None
    if ":" in t:
        parts = t.split(":")
        if len(parts) > 3 or any(not p.isdigit() for p in parts):
            return None
        nums = [int(p) for p in parts]
        if len(nums) == 2:
            total = nums[0] * 60 + nums[1]
        else:
            total = nums[0] * 3600 + nums[1] * 60 + nums[2]
    else:
        num = r"(\d+(?:\.\d+)?)"
        m = re.fullmatch(rf"(?:{num}h(?:rs?|ours?)?)?(?:{num}m(?:in)?s?)?(?:{num}s(?:ec)?s?)?", t)
        if m and any(m.groups()):
            h, mi, s = (float(g) if g else 0.0 for g in m.groups())
            total = h * 3600 + mi * 60 + s
        else:
            try:
                total = float(t) * 60
            except ValueError:
                return None
    total = int(round(total))
    if total <= 0 or total > MAX_DURATION:
        return None
    return total


# --------------------------------------------------------------------------- stopwatch
class Stopwatch:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.reset()

    def reset(self):
        self._accum = 0.0
        self._start = None
        self.laps = []  # list of (lap_duration, total_at_lap)

    @property
    def running(self):
        return self._start is not None

    @property
    def elapsed(self):
        e = self._accum
        if self._start is not None:
            e += self._clock() - self._start
        return e

    def start(self):
        if self._start is None:
            self._start = self._clock()

    def pause(self):
        if self._start is not None:
            self._accum += self._clock() - self._start
            self._start = None

    def toggle(self):
        self.pause() if self.running else self.start()

    def lap(self):
        if not self.running:
            return None
        total = self.elapsed
        prev = self.laps[-1][1] if self.laps else 0.0
        self.laps.append((total - prev, total))
        return self.laps[-1]


# --------------------------------------------------------------------------- countdown
class Countdown:
    def __init__(self, duration=25 * 60, clock=time.monotonic):
        self._clock = clock
        self.duration = 0
        self.state = IDLE
        self._end = None
        self._left = 0.0
        self.set_duration(duration)

    # -- state
    @property
    def running(self):
        return self.state == RUNNING

    @property
    def remaining(self):
        if self.state == RUNNING:
            return max(0.0, self._end - self._clock())
        if self.state == FINISHED:
            return 0.0
        return self._left

    @property
    def elapsed(self):
        """How much of the current run has been used (0 when idle)."""
        if self.state == IDLE:
            return 0.0
        return max(0.0, self.duration - self.remaining)

    @property
    def progress(self):
        """Fraction of time left (1.0 = full, 0.0 = done)."""
        if self.duration <= 0:
            return 0.0
        return max(0.0, min(1.0, self.remaining / self.duration))

    # -- setting the time
    def set_duration(self, seconds):
        seconds = int(round(max(1, min(MAX_DURATION, seconds))))
        self.base = seconds      # what the user chose; Reset always returns here
        self.duration = seconds  # length of the current run (grows with "+1 min")
        self.state = IDLE
        self._end = None
        self._left = float(seconds)

    def adjust(self, delta):
        """Wheel / arrow-key change while idle; never goes below one minute."""
        if self.state != IDLE:
            return
        self.set_duration(max(60, min(MAX_DURATION, self.base + delta)))

    def add_time(self, seconds):
        """'+1 min' button: works in every state."""
        if self.state == RUNNING:
            seconds = min(seconds, MAX_DURATION - self.remaining)
            self._end += seconds
            self.duration = min(MAX_DURATION, self.duration + seconds)
        elif self.state == PAUSED:
            seconds = min(seconds, MAX_DURATION - self._left)
            self._left += seconds
            self.duration = min(MAX_DURATION, self.duration + seconds)
        elif self.state == IDLE:
            self.set_duration(self.base + seconds)
        else:  # FINISHED -> run an extra few minutes, keep the chosen time for Reset
            base = self.base
            self.duration = int(seconds)
            self._left = float(seconds)
            self.state = IDLE
            self.start()
            self.base = base

    # -- controls
    def start(self):
        if self.state in (IDLE, PAUSED) and self._left > 0:
            self._end = self._clock() + self._left
            self.state = RUNNING

    def pause(self):
        if self.state == RUNNING:
            self._left = max(0.0, self._end - self._clock())
            self.state = PAUSED

    def toggle(self):
        if self.state == RUNNING:
            self.pause()
        else:
            self.start()

    def reset(self):
        self.state = IDLE
        self._end = None
        self.duration = self.base
        self._left = float(self.base)

    def update(self):
        """Call regularly. Returns True exactly once, when the countdown reaches zero."""
        if self.state == RUNNING and self._clock() >= self._end:
            self.state = FINISHED
            self._left = 0.0
            self._end = None
            return True
        return False


# --------------------------------------------------------------------------- daily total
class DailyLog:
    """Seconds worked per calendar day, e.g. {"2026-12-20": 5400.0}."""

    def __init__(self, days=None, today=None):
        self.days = {k: float(v) for k, v in (days or {}).items()
                     if isinstance(k, str) and isinstance(v, (int, float)) and v >= 0}
        self._today = today or (lambda: datetime.date.today().isoformat())

    @property
    def today(self):
        return self.days.get(self._today(), 0.0)

    def add(self, seconds):
        if seconds > 0:
            key = self._today()
            self.days[key] = self.days.get(key, 0.0) + seconds
