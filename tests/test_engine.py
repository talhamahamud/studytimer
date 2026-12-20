import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import (FINISHED, IDLE, MAX_DURATION, PAUSED, RUNNING, Countdown, DailyLog, Stopwatch,
                    fmt_countdown, fmt_stopwatch, fmt_total, parse_duration, split_stopwatch)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def tick(self, s):
        self.t += s


class TestFormat(unittest.TestCase):
    def test_countdown(self):
        self.assertEqual(fmt_countdown(1500), "25:00")
        self.assertEqual(fmt_countdown(1499.2), "25:00")  # rounds up
        self.assertEqual(fmt_countdown(0.01), "00:01")
        self.assertEqual(fmt_countdown(0), "00:00")
        self.assertEqual(fmt_countdown(-3), "00:00")
        self.assertEqual(fmt_countdown(3600), "1:00:00")
        self.assertEqual(fmt_countdown(5025), "1:23:45")

    def test_stopwatch(self):
        self.assertEqual(split_stopwatch(0), ("00:00", ".00"))
        self.assertEqual(split_stopwatch(0.29), ("00:00", ".29"))
        self.assertEqual(split_stopwatch(65.42), ("01:05", ".42"))
        self.assertEqual(split_stopwatch(3725.5), ("1:02:05", ""))
        self.assertEqual(fmt_stopwatch(59.999), "00:59.99")

    def test_parse(self):
        cases = {"25": 1500, " 25 ": 1500, "1.5": 90, "25:30": 1530, "1:30:00": 5400,
                 "1h30m": 5400, "1h 30m": 5400, "45m": 2700, "45min": 2700, "90s": 90,
                 "1h5m10s": 3910, "2h": 7200, "0:45": 45}
        for text, want in cases.items():
            self.assertEqual(parse_duration(text), want, text)
        for bad in ["", "abc", "0", "-5", "1::2", "1:2:3:4", "10h", "12:xx", "m"]:
            self.assertIsNone(parse_duration(bad), bad)
        self.assertEqual(parse_duration("9:59:59"), MAX_DURATION)


class TestStopwatch(unittest.TestCase):
    def test_flow(self):
        c = Clock()
        sw = Stopwatch(c)
        self.assertFalse(sw.running)
        self.assertEqual(sw.elapsed, 0)
        self.assertIsNone(sw.lap())  # no laps while stopped
        sw.start()
        c.tick(10)
        self.assertAlmostEqual(sw.elapsed, 10)
        self.assertEqual(sw.lap(), (10, 10))
        c.tick(4)
        lap = sw.lap()
        self.assertAlmostEqual(lap[0], 4)
        self.assertAlmostEqual(lap[1], 14)
        sw.pause()
        c.tick(100)  # paused time is not counted
        self.assertAlmostEqual(sw.elapsed, 14)
        sw.toggle()
        c.tick(1)
        self.assertAlmostEqual(sw.elapsed, 15)
        sw.start()  # starting twice changes nothing
        c.tick(1)
        self.assertAlmostEqual(sw.elapsed, 16)
        sw.reset()
        self.assertEqual(sw.elapsed, 0)
        self.assertEqual(sw.laps, [])
        self.assertFalse(sw.running)


class TestCountdown(unittest.TestCase):
    def test_run_to_finish(self):
        c = Clock()
        t = Countdown(60, c)
        self.assertEqual(t.state, IDLE)
        self.assertEqual(t.progress, 1.0)
        t.start()
        self.assertEqual(t.state, RUNNING)
        c.tick(15)
        self.assertAlmostEqual(t.remaining, 45)
        self.assertAlmostEqual(t.progress, 0.75)
        self.assertFalse(t.update())
        c.tick(45)
        self.assertTrue(t.update())
        self.assertFalse(t.update())  # fires only once
        self.assertEqual(t.state, FINISHED)
        self.assertEqual(t.remaining, 0)
        t.reset()
        self.assertEqual(t.state, IDLE)
        self.assertEqual(t.remaining, 60)

    def test_pause_resume(self):
        c = Clock()
        t = Countdown(100, c)
        t.toggle()
        c.tick(30)
        t.toggle()
        self.assertEqual(t.state, PAUSED)
        c.tick(500)
        self.assertAlmostEqual(t.remaining, 70)
        self.assertFalse(t.update())
        t.toggle()
        c.tick(70)
        self.assertTrue(t.update())

    def test_overshoot(self):
        """If the app was busy, the timer still ends (never goes negative)."""
        c = Clock()
        t = Countdown(10, c)
        t.start()
        c.tick(25)
        self.assertEqual(t.remaining, 0)
        self.assertTrue(t.update())

    def test_adjust_and_add(self):
        c = Clock()
        t = Countdown(25 * 60, c)
        t.adjust(60)
        self.assertEqual(t.duration, 26 * 60)
        t.adjust(-60 * 100)
        self.assertEqual(t.duration, 60)  # never below 1 minute by wheel
        t.adjust(MAX_DURATION * 2)
        self.assertEqual(t.duration, MAX_DURATION)
        t.set_duration(120)
        t.start()
        t.adjust(60)  # ignored while running
        self.assertEqual(t.duration, 120)
        c.tick(100)
        t.add_time(60)  # +1 min while running
        self.assertAlmostEqual(t.remaining, 80)
        self.assertEqual(t.duration, 180)
        t.pause()
        t.add_time(60)
        self.assertAlmostEqual(t.remaining, 140)
        t.start()
        c.tick(140)
        self.assertTrue(t.update())
        t.add_time(60)  # +1 min after finishing: runs again
        self.assertEqual(t.state, RUNNING)
        self.assertAlmostEqual(t.remaining, 60)
        t.reset()  # back to what the user chose, not the extended time
        self.assertEqual(t.remaining, 120)
        self.assertEqual(t.duration, 120)

    def test_set_duration_resets(self):
        c = Clock()
        t = Countdown(60, c)
        t.start()
        c.tick(10)
        t.set_duration(300)
        self.assertEqual(t.state, IDLE)
        self.assertEqual(t.remaining, 300)
        t.set_duration(0)
        self.assertEqual(t.duration, 1)


class TestDailyTotal(unittest.TestCase):
    def test_fmt_total(self):
        self.assertEqual(fmt_total(0), "0m")
        self.assertEqual(fmt_total(59), "0m")
        self.assertEqual(fmt_total(45 * 60 + 30), "45m")
        self.assertEqual(fmt_total(3600), "1h 00m")
        self.assertEqual(fmt_total(3600 + 5 * 60), "1h 05m")
        self.assertEqual(fmt_total(-5), "0m")

    def test_log_per_day(self):
        day = ["2026-12-20"]
        log = DailyLog({"2026-12-19": 100, "bad": "x", 5: 3}, today=lambda: day[0])
        self.assertEqual(log.days, {"2026-12-19": 100.0})  # junk entries ignored
        self.assertEqual(log.today, 0)
        log.add(60)
        log.add(-10)  # never subtracts
        log.add(30)
        self.assertEqual(log.today, 90)
        day[0] = "2026-12-21"  # midnight: new day starts at 0, old days are kept
        self.assertEqual(log.today, 0)
        log.add(5)
        self.assertEqual(log.days, {"2026-12-19": 100.0, "2026-12-20": 90.0, "2026-12-21": 5.0})

    def test_countdown_elapsed(self):
        c = Clock()
        t = Countdown(100, c)
        self.assertEqual(t.elapsed, 0)
        t.start()
        c.tick(30)
        self.assertAlmostEqual(t.elapsed, 30)
        t.add_time(60)  # extending does not change time already used
        self.assertAlmostEqual(t.elapsed, 30)
        t.pause()
        c.tick(500)
        self.assertAlmostEqual(t.elapsed, 30)
        t.start()
        c.tick(10_000)  # e.g. the PC slept: never more than the timer's length
        t.update()
        self.assertAlmostEqual(t.elapsed, 160)
        t.reset()
        self.assertEqual(t.elapsed, 0)


if __name__ == "__main__":
    unittest.main()
