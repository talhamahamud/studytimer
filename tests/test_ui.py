"""Drives the real window: simulated mouse clicks/keys + a fake clock.

Set SHOTS=<folder> to also save screenshots of each state.
"""
import json
import os
import sys
import tempfile
import tkinter as tk
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
import timer_app
from engine import FINISHED, IDLE, PAUSED, RUNNING

SHOTS = os.environ.get("SHOTS")


class Clock:
    def __init__(self):
        self.t = 5000.0

    def __call__(self):
        return self.t


class UITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        timer_app.enable_dpi_awareness()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = os.path.join(self.tmp, "settings.json")
        self.clock = Clock()
        self.root = tk.Tk()
        self.errors = []
        self.root.report_callback_exception = lambda *exc: self.errors.append(exc)
        self.day = ["2026-12-20"]
        self.app = timer_app.App(self.root, clock=self.clock, settings_path=self.cfg, sound=False,
                                 today=lambda: self.day[0], background_sync=False)
        self.app._update_pointer = lambda: None  # pretend the mouse is over the window
        self.app.pointer_inside = True
        self.settle()
        self.foreground()

    def settle(self, ms=150):
        """Let the startup window styling (hide/show for the taskbar button) finish."""
        done = []
        self.root.after(ms, lambda: done.append(1))
        while not done:
            self.root.update()
        self.pump()

    def foreground(self):
        """Bring the test window to the front so it gets keyboard focus (Windows only allows
        this right after a key press, so tap Alt first)."""
        import ctypes
        u = ctypes.windll.user32
        u.keybd_event(0x12, 0, 0, 0)
        u.keybd_event(0x12, 0, 2, 0)
        u.SetForegroundWindow(self.app._hwnd())
        self.root.focus_force()
        self.pump()

    def tearDown(self):
        self.assertEqual(self.errors, [], "an error happened inside a Tk callback")
        try:
            if self.app._loop_job and self.root.winfo_exists():
                self.root.after_cancel(self.app._loop_job)
            self.root.update()
            self.root.destroy()
        except tk.TclError:
            pass

    # -- helpers
    def pump(self, n=3):
        for _ in range(n):
            self.root.update()

    def canvas(self):
        return self.app.mini if self.app.compact else self.app.full

    def click(self, tag, double=False):
        c = self.canvas()
        items = [i for i in c.find_withtag(tag) if c.itemcget(i, "state") != "hidden"]
        self.assertTrue(items, f"{tag} is not visible")
        x1, y1, x2, y2 = c.bbox(*items)
        x, y = (x1 + x2) // 2, (y1 + y2) // 2
        c.event_generate("<Motion>", x=x, y=y)
        c.event_generate("<ButtonPress-1>", x=x, y=y)
        c.event_generate("<ButtonRelease-1>", x=x, y=y)
        if double:
            c.event_generate("<Double-Button-1>", x=x, y=y)
        self.pump()

    def key(self, keysym):
        self.root.focus_force()
        self.pump()
        self.root.event_generate(f"<KeyPress-{keysym}>")
        self.pump()

    def wheel(self, delta, y=140, state=0):
        c = self.canvas()
        c.event_generate("<MouseWheel>", x=self.app.s(120), y=self.app.s(y), delta=delta, state=state)
        self.pump()

    def tick(self, seconds):
        self.clock.t += seconds
        self.app.render()
        self.pump()

    def digits(self):
        c = self.canvas()
        if self.app.compact:
            return c.itemcget(self.app.mini_main, "text") + c.itemcget(self.app.mini_suf, "text")
        return c.itemcget(self.app.dig_main, "text") + c.itemcget(self.app.dig_suf, "text")

    def text(self, item):
        return self.app.full.itemcget(item, "text")

    def visible(self, tag):
        c = self.canvas()
        return any(c.itemcget(i, "state") != "hidden" for i in c.find_withtag(tag))

    def shot(self, name):
        if not SHOTS:
            return
        from PIL import ImageGrab
        self.root.lift()
        for _ in range(5):
            self.root.update()
        self.root.after(250)
        self.root.update()
        r = self.root
        r.geometry("+300+300")
        for _ in range(5):
            r.update()
        box = (r.winfo_rootx(), r.winfo_rooty(), r.winfo_rootx() + r.winfo_width(),
               r.winfo_rooty() + r.winfo_height())
        ImageGrab.grab(box, all_screens=True).save(os.path.join(SHOTS, name + ".png"))

    # -- tests
    def test_timer_full_flow(self):
        a = self.app
        self.assertEqual(a.mode, "timer")
        self.assertEqual(self.digits(), "25:00")
        self.assertTrue(self.visible("g_chips"))
        self.shot("01_timer_idle")

        self.click("chip_5")
        self.assertEqual(a.timer.duration, 300)
        self.assertEqual(self.digits(), "05:00")

        self.click("b_toggle")  # start
        self.assertEqual(a.timer.state, RUNNING)
        self.assertEqual(a.pri_icon, "pause")
        self.assertFalse(self.visible("g_chips"))
        self.assertIn("ends at", self.text(a.line))
        self.tick(61)
        self.assertEqual(self.digits(), "03:59")
        self.assertEqual(self.text(a.sub), timer_app.spaced("focus"))
        self.shot("02_timer_running")

        self.click("b_toggle")  # pause
        self.assertEqual(a.timer.state, PAUSED)
        self.tick(500)
        self.assertEqual(self.digits(), "03:59")  # frozen while paused
        self.assertIn("left", self.text(a.line))

        self.click("b_third")  # +1 min
        self.assertEqual(self.digits(), "04:59")
        self.click("b_toggle")  # resume
        self.assertEqual(a.timer.state, RUNNING)

        self.tick(299)
        self.assertEqual(a.timer.state, FINISHED)
        self.assertEqual(self.text(a.sub), timer_app.spaced("time's up"))
        self.assertEqual(a.pri_icon, "check")
        self.shot("03_timer_done")

        self.click("b_reset")  # any click dismisses
        self.assertEqual(a.timer.state, IDLE)
        self.assertEqual(self.digits(), "05:00")  # back to the chosen duration

        self.click("b_toggle")
        self.tick(10)
        self.click("b_reset")
        self.assertEqual(a.timer.state, IDLE)
        self.assertEqual(self.digits(), "05:00")

    def test_finish_switches_to_timer_and_dismiss_by_click(self):
        a = self.app
        self.click("chip_5")
        self.click("b_toggle")
        self.click("tab_stopwatch")
        self.assertEqual(a.mode, "stopwatch")
        self.assertTrue(self.visible(a.tab_dot))  # "timer still running" dot
        self.tick(301)
        self.assertEqual(a.mode, "timer")
        self.assertEqual(a.timer.state, FINISHED)
        c = a.full
        c.event_generate("<Motion>", x=a.s(30), y=a.s(200))
        c.event_generate("<ButtonPress-1>", x=a.s(30), y=a.s(200))
        c.event_generate("<ButtonRelease-1>", x=a.s(30), y=a.s(200))
        self.pump()
        self.assertEqual(a.timer.state, IDLE)

    def test_wheel_and_keys(self):
        a = self.app
        self.wheel(120)
        self.assertEqual(self.digits(), "26:00")
        self.wheel(-120)
        self.wheel(-120)
        self.assertEqual(self.digits(), "24:00")
        self.wheel(120, state=0x0004)  # ctrl = 5 min
        self.assertEqual(self.digits(), "29:00")
        self.key("Up")
        self.assertEqual(self.digits(), "30:00")
        self.key("Down")
        self.assertEqual(self.digits(), "29:00")
        self.key("space")
        self.assertEqual(a.timer.state, RUNNING)
        self.key("space")
        self.assertEqual(a.timer.state, PAUSED)
        self.key("r")
        self.assertEqual(a.timer.state, IDLE)
        self.key("t")
        self.assertEqual(a.mode, "stopwatch")
        self.key("space")
        self.assertTrue(a.stopwatch.running)
        self.tick(3)
        self.key("l")
        self.assertEqual(len(a.stopwatch.laps), 1)
        self.key("c")
        self.assertTrue(a.compact)
        self.key("Escape")
        self.assertFalse(a.compact)
        self.key("p")
        self.assertFalse(a.pinned)
        self.assertEqual(self.root.attributes("-topmost"), 0)
        self.key("p")
        self.assertTrue(a.pinned)
        # opacity: wheel over the top bar
        self.wheel(-120, y=20)
        self.assertAlmostEqual(float(self.root.attributes("-alpha")), 0.95, places=2)
        self.wheel(120, y=20)
        self.assertAlmostEqual(float(self.root.attributes("-alpha")), 1.0, places=2)

    def test_type_duration(self):
        a = self.app
        self.click("digits")
        self.assertIsNotNone(a.editing)
        entry = a.editing[0]
        self.assertEqual(entry.get(), "25:00")
        entry.delete(0, "end")
        entry.insert(0, "1h30m")
        entry.event_generate("<Return>")
        self.pump()
        self.assertIsNone(a.editing)
        self.assertEqual(self.digits(), "1:30:00")
        self.shot("04_timer_long")

        self.click("digits")
        a.editing[0].delete(0, "end")
        a.editing[0].insert(0, "nonsense")
        a.editing[0].event_generate("<Return>")
        self.pump()
        self.assertEqual(self.digits(), "1:30:00")  # unchanged
        self.assertIn("try", self.text(a.line))  # hint shown

        self.foreground()
        self.click("digits")
        a.editing[0].focus_force()
        self.pump()
        a.editing[0].insert("end", "9")
        a.editing[0].event_generate("<Escape>")
        self.pump()
        self.assertIsNone(a.editing)
        self.assertEqual(self.digits(), "1:30:00")

        self.click("digits")
        a.editing[0].delete(0, "end")
        a.editing[0].insert(0, "45")
        self.root.event_generate("<KeyPress-space>")  # typing must not start the timer
        self.click("b_reset")  # clicking elsewhere commits the edit
        self.assertEqual(a.timer.duration, 45 * 60)
        self.assertEqual(a.timer.state, IDLE)

    def test_stopwatch_flow(self):
        a = self.app
        self.click("tab_stopwatch")
        self.assertEqual(a.mode, "stopwatch")
        self.assertEqual(self.digits(), "00:00.00")
        self.assertEqual(self.text(a.third_text), timer_app.ICON_FLAG)
        self.assertFalse(self.visible("g_chips"))
        self.shot("05_stopwatch_idle")
        self.click("b_toggle")
        self.tick(12.34)
        self.assertEqual(self.digits(), "00:12.34")
        self.click("b_third")
        self.tick(5.5)
        self.click("b_third")
        self.tick(65.2)
        self.assertEqual(self.digits(), "01:23.04")
        self.assertIn("lap 2  00:05.50", self.text(a.line))
        self.assertIn("lap 1  00:12.34", self.text(a.line))
        self.assertEqual(self.text(a.sub), timer_app.spaced("lap 3"))
        self.shot("06_stopwatch_running")
        self.click("b_toggle")
        self.tick(30)
        self.assertEqual(self.digits(), "01:23.04")
        self.click("b_reset")
        self.assertEqual(self.digits(), "00:00.00")
        self.assertEqual(a.stopwatch.laps, [])
        self.assertEqual(self.text(a.line), "")

    def test_both_run_independently(self):
        a = self.app
        self.click("chip_15")
        self.click("b_toggle")
        self.click("tab_stopwatch")
        self.click("b_toggle")
        self.tick(60)
        self.assertEqual(self.digits(), "01:00.00")
        self.click("tab_timer")
        self.assertEqual(self.digits(), "14:00")
        self.assertTrue(self.visible(a.tab_dot))

    def test_compact_mode_shows_only_time(self):
        a = self.app
        self.click("b_mini")
        self.assertTrue(a.compact)
        self.assertEqual(self.root.winfo_width(), a.s(timer_app.MINI_W))
        self.assertEqual(self.root.winfo_height(), a.s(timer_app.MINI_H))
        self.assertEqual(self.digits(), "25:00")
        # nothing but the time (+ the hover-only expand icon) is on the pill
        kinds = {a.mini.type(i) for i in a.mini.find_all() if a.mini.itemcget(i, "state") != "hidden"}
        self.assertNotIn("oval", kinds)
        self.assertEqual(len([i for i in a.mini.find_all() if a.mini.type(i) == "image"]), 2)  # bg + hover
        self.key("space")
        self.assertEqual(a.timer.state, RUNNING)
        self.tick(90)
        self.assertEqual(self.digits(), "23:30")
        self.shot("07_compact_timer")
        a.pointer_inside = False
        self.tick(0)
        self.assertFalse(self.visible("g_mini"))  # expand icon hides when mouse is away
        self.shot("07b_compact_mouse_away")
        a.pointer_inside = True
        self.key("space")
        self.assertEqual(a.timer.state, PAUSED)
        self.key("t")
        self.key("space")
        self.tick(12.5)
        self.assertEqual(self.digits(), "00:12.50")
        self.shot("07c_compact_stopwatch")
        self.click("m_expand")
        self.assertFalse(a.compact)
        self.assertEqual(self.root.winfo_width(), a.s(timer_app.FULL_W))
        # double-click on the pill also expands
        self.click("b_mini")
        c = a.mini
        c.event_generate("<Motion>", x=a.s(70), y=a.s(24))
        for _ in range(2):  # two quick clicks = double-click
            c.event_generate("<ButtonPress-1>", x=a.s(70), y=a.s(24))
            c.event_generate("<ButtonRelease-1>", x=a.s(70), y=a.s(24))
        self.pump()
        self.assertFalse(a.compact)

    def test_close_runs_in_background(self):
        a = self.app

        class FakeTray:
            title, notes, stopped = "", [], False
            def notify(self, msg, title): self.notes.append(msg)
            def stop(self): self.stopped = True
        a.tray = tray = FakeTray()
        self.click("chip_5")
        self.click("b_toggle")
        self.click("b_close")
        self.assertTrue(a.hidden)
        self.assertEqual(self.root.state(), "withdrawn")
        self.assertEqual(len(tray.notes), 1)  # one-time hint
        self.tick(60)
        self.assertEqual(a.timer.state, RUNNING)  # still counting in the background
        a._update_tray_title()
        self.assertEqual(tray.title, "Study Timer - 04:00 left\ntoday 1m")
        a.show()
        self.pump()
        self.assertFalse(a.hidden)
        self.assertEqual(self.root.state(), "normal")
        self.click("b_close")
        self.assertEqual(len(tray.notes), 1)  # hint not repeated
        a._calls.put(a.toggle)  # "Pause" from the tray menu runs on the Tk thread
        self.settle(80)
        self.assertEqual(a.timer.state, PAUSED)
        a._calls.put(a.toggle)
        self.settle(80)
        self.assertEqual(a.timer.state, RUNNING)
        self.tick(240)  # time is up while hidden -> window comes back
        self.assertEqual(a.timer.state, FINISHED)
        self.assertFalse(a.hidden)
        self.assertEqual(self.root.state(), "normal")
        a._update_tray_title()
        self.assertEqual(tray.title, "Study Timer - time's up\ntoday 5m")
        a._loop_job and self.root.after_cancel(a._loop_job)
        a._loop_job = None
        a.quit()
        self.assertTrue(tray.stopped)
        self.root = tk.Tk()  # tearDown destroys this one
        self.app._loop_job = None

    def test_fast_repeated_clicks_all_count(self):
        a = self.app
        self.click("chip_5")
        for _ in range(3):  # three quick clicks = 3 minutes, even though Tk sees double-clicks
            self.click("b_third")
        self.assertEqual(self.digits(), "08:00")
        self.click("b_toggle")
        self.click("b_toggle")
        self.assertEqual(a.timer.state, PAUSED)

    def test_controls_hide_when_mouse_away(self):
        a = self.app
        self.click("b_toggle")
        a.pointer_inside = False
        self.tick(1)
        self.assertFalse(self.visible("g_ctrl"))
        self.assertFalse(self.visible("g_top"))
        self.assertTrue(self.visible("digits"))
        self.shot("08_focus_mouse_away")
        a.pointer_inside = True
        self.tick(1)
        self.assertTrue(self.visible("g_ctrl"))

    def test_both_running_with_mouse_away(self):
        """Regression: this combination used to crash the refresh loop."""
        a = self.app
        self.click("b_toggle")
        self.click("tab_stopwatch")
        self.click("b_toggle")
        a.pointer_inside = False
        self.tick(5)
        self.tick(5)
        self.assertFalse(self.visible(a.tab_dot))  # hidden along with the top bar
        self.assertEqual(self.digits(), "00:10.00")
        a.pointer_inside = True
        self.tick(1)
        self.assertTrue(self.visible(a.tab_dot))
        self.click("tab_timer")
        self.assertEqual(self.digits(), "24:49")

    def test_drag_moves_window(self):
        a = self.app
        c = a.full
        x0, y0 = self.root.winfo_x(), self.root.winfo_y()
        rx, ry = c.winfo_rootx() + a.s(30), c.winfo_rooty() + a.s(200)
        c.event_generate("<Motion>", x=a.s(30), y=a.s(200))
        c.event_generate("<ButtonPress-1>", x=a.s(30), y=a.s(200), rootx=rx, rooty=ry)
        c.event_generate("<Motion>", x=a.s(10), y=a.s(180), rootx=rx - 20, rooty=ry - 20, state=0x100)
        c.event_generate("<ButtonRelease-1>", x=a.s(10), y=a.s(180), rootx=rx - 20, rooty=ry - 20)
        self.pump()
        self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), (x0 - 20, y0 - 20))
        self.assertEqual(a.timer.state, IDLE)  # a drag is not a click
        with open(self.cfg) as f:
            self.assertEqual(json.load(f)["x"], x0 - 20)

    def test_settings_persist(self):
        self.click("chip_45")
        self.click("tab_stopwatch")
        self.click("b_pin")
        self.click("b_close")
        with open(self.cfg) as f:
            data = json.load(f)
        self.assertEqual(data["duration"], 45 * 60)
        self.assertEqual(data["mode"], "stopwatch")
        self.assertFalse(data["pinned"])
        root2 = tk.Tk()
        app2 = timer_app.App(root2, clock=self.clock, settings_path=self.cfg, sound=False,
                             background_sync=False)
        root2.update()
        root2.after_cancel(app2._loop_job)
        self.assertEqual(app2.timer.duration, 45 * 60)
        self.assertEqual(app2.mode, "stopwatch")
        self.assertFalse(app2.pinned)
        root2.destroy()

    def today(self):
        return self.text(self.app.today_item)

    def test_timer_counts_toward_today(self):
        a = self.app
        self.assertEqual(self.today(), "today 0m")
        self.click("chip_5")
        self.click("b_toggle")
        self.tick(61)
        self.assertEqual(self.today(), "today 1m")
        self.click("b_toggle")  # paused time does not count
        self.tick(600)
        self.assertEqual(self.today(), "today 1m")
        self.click("b_toggle")
        self.tick(119)
        self.click("b_reset")  # stopped halfway: the 3 minutes worked still count
        self.assertAlmostEqual(a.log.today, 180, delta=0.01)
        self.assertEqual(self.today(), "today 3m")
        self.click("b_toggle")
        self.tick(400)  # full 5-minute run; time after the end is not counted
        self.assertEqual(a.timer.state, FINISHED)
        self.assertAlmostEqual(a.log.today, 480, delta=0.01)
        self.click("b_reset")  # dismiss
        self.tick(100)
        self.assertAlmostEqual(a.log.today, 480, delta=0.01)
        self.shot("09_today_total")
        # saved in the database as 2 sessions: the 3-minute part run and the full 5-minute run
        ses = a.store.sessions("2026-12-20")
        self.assertEqual(sorted(round(x["seconds"]) for x in ses), [180, 300])
        self.assertTrue(all(x["kind"] == "timer" and x["planned"] == 300 for x in ses))

    def test_stopwatch_added_only_when_chosen(self):
        a = self.app
        self.click("tab_stopwatch")
        self.assertFalse(self.visible("g_add"))
        self.click("b_toggle")
        self.tick(754)
        self.assertFalse(self.visible("g_add"))  # not offered while running
        self.assertEqual(self.today(), "today 0m")  # stopwatch never counts by itself
        self.click("b_toggle")  # pause -> offer to add
        self.assertTrue(self.visible("g_add"))
        self.assertFalse(self.visible("g_line"))
        self.assertEqual(self.text(a.add_text), "+ add 12:34 to today")
        self.shot("10_stopwatch_add")
        self.click("b_add")
        self.assertEqual(self.today(), "today 12m")
        self.assertFalse(self.visible("g_add"))  # can't add the same time twice
        self.assertIn("added 12:34", self.text(a.line))
        self.click("b_toggle")
        self.tick(180)
        self.click("b_toggle")
        self.assertEqual(self.text(a.add_text), "+ add 03:00 to today")  # only the new part
        self.key("a")
        self.assertAlmostEqual(a.log.today, 934, delta=0.01)
        self.click("b_toggle")
        self.tick(90)
        self.click("b_toggle")
        self.click("b_reset")  # reset without adding: not counted
        self.assertAlmostEqual(a.log.today, 934, delta=0.01)
        self.click("b_toggle")
        self.tick(30)
        self.click("b_toggle")
        self.assertEqual(self.text(a.add_text), "+ add 00:30 to today")

    def test_today_total_persists_and_rolls_over(self):
        a = self.app
        self.click("b_toggle")
        self.tick(600)
        self.click("b_close")  # no tray in tests -> quits and saves
        check = db.Store(os.path.join(self.tmp, db.DB_NAME))
        self.assertAlmostEqual(check.day_totals()["2026-12-20"], 600, delta=0.01)
        check.close()
        root2 = tk.Tk()
        app2 = timer_app.App(root2, clock=self.clock, settings_path=self.cfg, sound=False,
                             today=lambda: self.day[0], background_sync=False)
        root2.after_cancel(app2._loop_job)
        root2.update()
        self.assertEqual(app2.full.itemcget(app2.today_item, "text"), "today 10m")
        self.day[0] = "2026-12-21"  # next day starts from zero
        app2.render()
        self.assertEqual(app2.full.itemcget(app2.today_item, "text"), "today 0m")
        root2.destroy()

    def test_stopwatch_add_is_saved_as_session(self):
        a = self.app
        self.click("tab_stopwatch")
        self.click("b_toggle")
        self.tick(125)
        self.click("b_toggle")
        self.click("b_add")
        ses = a.store.sessions()
        self.assertEqual(len(ses), 1)
        self.assertEqual(ses[0]["kind"], "stopwatch")
        self.assertAlmostEqual(ses[0]["seconds"], 125, delta=0.01)
        self.assertIsNone(ses[0]["planned"])

    def test_long_run_saved_while_running(self):
        """A crash mid-session loses at most ~30 s: the run is written while it runs."""
        a = self.app
        self.click("b_toggle")
        for _ in range(10):
            self.tick(20)
        ses = a.store.sessions()
        self.assertEqual(len(ses), 1)
        self.assertGreaterEqual(ses[0]["seconds"], 160)

    def test_timer_run_across_midnight_is_split(self):
        a = self.app
        self.click("b_toggle")
        self.tick(300)
        self.day[0] = "2026-12-21"
        self.tick(120)
        self.click("b_reset")
        totals = a.store.day_totals()
        self.assertAlmostEqual(totals["2026-12-20"], 300, delta=0.01)
        self.assertAlmostEqual(totals["2026-12-21"], 120, delta=0.01)
        self.assertEqual(self.today(), "today 2m")

    def test_old_history_json_is_imported_once(self):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, "history.json"), "w") as f:
            json.dump({"2026-12-19": 3000, "2026-12-20": 600}, f)
        root2 = tk.Tk()
        app2 = timer_app.App(root2, clock=self.clock, settings_path=os.path.join(tmp, "settings.json"),
                             sound=False, today=lambda: self.day[0], background_sync=False)
        root2.after_cancel(app2._loop_job)
        root2.update()
        self.assertAlmostEqual(app2.log.today, 600, delta=0.01)
        self.assertEqual(app2.store.day_totals(), {"2026-12-19": 3000, "2026-12-20": 600})
        self.assertFalse(os.path.exists(os.path.join(tmp, "history.json")))
        self.assertTrue(os.path.exists(os.path.join(tmp, "history.json.imported")))
        app2.store.close()
        root2.destroy()

    def test_backup_folder_and_cloud_icon(self):
        a = self.app
        drive = os.path.join(self.tmp, "My Drive")
        os.makedirs(drive)
        self.assertEqual(a.full.itemcget(a.cloud_text, "fill"), timer_app.FAINT)  # off
        self.click("chip_5")
        self.click("b_toggle")
        self.tick(301)  # finished -> session saved
        self.click("b_reset")
        a.set_backup_dir(drive)
        self.pump()
        self.assertTrue(a.sync_status["ok"], a.sync_status)
        backup = db.backup_file(drive)
        self.assertTrue(os.path.exists(backup))
        b = db.Store(backup)
        self.assertEqual(b.day_totals(), {"2026-12-20": 300})
        b.close()
        a.render()
        self.assertEqual(a.full.itemcget(a.cloud_text, "fill"), timer_app.ACCENT["timer"])  # ok
        self.shot("11_backup_on")
        with open(self.cfg) as f:
            self.assertEqual(json.load(f)["backup_dir"], os.path.normpath(drive))
        # the backup drifts (e.g. edited elsewhere): the next sync makes it match the main copy
        con = db.sqlite3.connect(backup)
        con.execute("UPDATE sessions SET seconds = 1")
        con.execute("INSERT INTO sessions VALUES ('x', 'timer', '2026-01-01', 'a', 'b', 5, NULL)")
        con.commit()
        con.close()
        self.click("tab_stopwatch")
        self.click("b_toggle")
        self.tick(60)
        self.click("b_toggle")
        self.click("b_add")  # adding forces a sync
        b = db.Store(backup)
        self.assertEqual(b.day_totals(), {"2026-12-20": 360})
        b.close()
        # backup folder disappears (e.g. Drive not mounted): peach icon, app keeps working
        a.backup_dir = os.path.join(self.tmp, "gone")
        a._request_sync(force=True)
        a.render()
        self.assertFalse(a.sync_status["ok"])
        self.assertEqual(a.full.itemcget(a.cloud_text, "fill"), timer_app.DONE)
        self.assertIn("failed", a.backup_status_text())
        a.set_backup_dir(None)
        a.render()
        self.assertEqual(a.full.itemcget(a.cloud_text, "fill"), timer_app.FAINT)
        self.assertEqual(a.backup_status_text(), "Backup is off")

    def test_cloud_menu(self):
        a = self.app
        popups = []
        orig = tk.Menu.tk_popup
        tk.Menu.tk_popup = lambda m, x, y, entry="": popups.append(m)  # the real one waits for a click
        try:
            self.click("b_cloud")
            self.assertEqual(len(popups), 1)
            m = a.backup_menu
            labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) == "command"]
            self.assertEqual(labels, ["Backup is off", "Choose backup folder...", "Open data folder"])
            drive = os.path.join(self.tmp, "Drive")
            os.makedirs(drive)
            a.set_backup_dir(drive)
            self.click("b_cloud")
            m = a.backup_menu
            labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) == "command"]
            self.assertEqual(labels[0], "Backup folder:  " + os.path.normpath(drive))
            self.assertTrue(labels[1].startswith("Last backup"))
            self.assertEqual(labels[2:], ["Change backup folder...", "Back up now", "Turn off backup",
                                          "Open data folder"])
            idx = next(i for i in range(m.index("end") + 1)
                       if m.type(i) == "command" and m.entrycget(i, "label") == "Turn off backup")
            m.invoke(idx)
            self.assertIsNone(a.backup_dir)
        finally:
            tk.Menu.tk_popup = orig

    def test_fresh_install_restores_from_backup(self):
        drive = os.path.join(self.tmp, "Drive")
        os.makedirs(drive)
        self.app.set_backup_dir(drive)
        self.click("b_toggle")
        self.tick(900)
        self.click("b_reset")
        self.app._request_sync(force=True)
        self.app.quit()
        # new PC: empty data folder, user points the app at the same Drive folder
        tmp2 = tempfile.mkdtemp()
        root2 = tk.Tk()
        app2 = timer_app.App(root2, clock=self.clock, settings_path=os.path.join(tmp2, "settings.json"),
                             sound=False, today=lambda: self.day[0], background_sync=False)
        root2.after_cancel(app2._loop_job)
        self.assertEqual(app2.log.today, 0)
        app2.set_backup_dir(drive)
        self.assertEqual(app2.sync_status["mode"], "restored")
        self.assertAlmostEqual(app2.log.today, 900, delta=0.01)
        app2.render()
        self.assertEqual(app2.full.itemcget(app2.today_item, "text"), "today 15m")
        app2.store.close()
        root2.destroy()
        self.root = tk.Tk()
        self.app._loop_job = None

    # -- study tracker
    def seed_days(self):
        H = 3600
        self.app.log.days.update({"2026-12-20": 0.5 * H, "2026-12-19": 3 * H, "2026-12-18": 5 * H,
                                  "2026-12-17": 7 * H, "2026-12-16": 9 * H, "2026-12-14": 30,
                                  "2026-03-02": 2 * H, "2025-06-01": 4 * H})

    def open_tracker_by_click(self):
        self.click("b_today")
        self.pump()
        self.assertIsNotNone(self.app.tracker)
        return self.app.tracker

    def test_tracker_opens_from_today_label_and_shows_levels(self):
        import datetime as dt
        D = dt.date
        self.seed_days()
        t = self.open_tracker_by_click()
        self.assertEqual(t.top.state(), "normal")
        self.assertEqual(t.header_text, "26.5 hours studied in the past year")
        self.assertIn("Active days: 6", t.stats_text)
        self.assertIn("Max streak: 5", t.stats_text)      # 16th-20th
        self.assertIn("Current streak: 5", t.stats_text)
        self.assertIn("Best day: 9h", t.stats_text)
        lv = t.cell_levels
        self.assertEqual([lv[D(2026, 12, d)] for d in (14, 15, 16, 17, 18, 19, 20)], [0, 0, 5, 4, 3, 2, 1])
        self.assertEqual(lv[D(2026, 3, 2)], 2)
        self.assertNotIn(D(2025, 6, 1), lv)              # before the past-year range
        self.assertEqual(len(t.cells), (D(2026, 12, 20) - D(2025, 12, 1)).days + 1)
        self.assertEqual(len({c[4] for c in t.cells}), len(t.cells))  # every day once
        # squares never overlap
        boxes = sorted((c[0], c[1], c[2], c[3]) for c in t.cells)
        for a, b in zip(boxes, boxes[1:]):
            self.assertTrue(a[2] <= b[0] or a[1] >= b[3] or a[3] <= b[1] or a[0] == b[0])
        self.shot_tracker("12_tracker")

    def test_tracker_hover_tooltip(self):
        import datetime as dt
        self.seed_days()
        t = self.open_tracker_by_click()
        x0, y0, x1, y1, d, secs = next(c for c in t.cells if c[4] == dt.date(2026, 12, 17))
        t.c.event_generate("<Motion>", x=(x0 + x1) // 2, y=(y0 + y1) // 2)
        self.pump()
        self.assertEqual(t.tip_text, "7h studied  \u00b7  Thu, Dec 17, 2026")
        x0, y0, x1, y1, d, secs = next(c for c in t.cells if c[4] == dt.date(2026, 12, 15))
        t.c.event_generate("<Motion>", x=(x0 + x1) // 2, y=(y0 + y1) // 2)
        self.pump()
        self.assertTrue(t.tip_text.startswith("No study"))
        lx0, ly0, lx1, ly1, lvl = next(l for l in t.legend if l[4] == 5)
        t.c.event_generate("<Motion>", x=(lx0 + lx1) // 2, y=(ly0 + ly1) // 2)
        self.pump()
        self.assertEqual(t.tip_text, "8h or more")
        t.c.event_generate("<Motion>", x=2, y=2)
        self.pump()
        self.assertIsNone(t.tip_text)

    def test_tracker_year_view_and_close(self):
        import datetime as dt
        self.seed_days()
        t = self.open_tracker_by_click()
        popups = []
        orig = tk.Menu.tk_popup
        tk.Menu.tk_popup = lambda m, x, y, entry="": popups.append(m)
        try:
            c = t.c
            x1, y1, x2, y2 = c.bbox("t_view")
            x, y = (x1 + x2) // 2, (y1 + y2) // 2
            c.event_generate("<Motion>", x=x, y=y)
            c.event_generate("<ButtonPress-1>", x=x, y=y)
            c.event_generate("<ButtonRelease-1>", x=x, y=y)
            self.pump()
            m = t.view_menu
            labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1)]
            self.assertEqual(labels, ["Past year", "2026", "2025"])
            m.invoke(2)  # 2025
        finally:
            tk.Menu.tk_popup = orig
        self.pump()
        self.assertEqual(t.header_text, "4.0 hours studied in 2025")
        self.assertEqual(len(t.cells), 365)
        self.assertEqual(t.cell_levels[dt.date(2025, 6, 1)], 3)
        t.set_view(2026)
        self.assertEqual(len(t.cells), 365)
        self.assertIsNone(t.cell_levels[dt.date(2026, 12, 25)])  # future day: not coloured
        # close with the x button
        c = t.c
        x1, y1, x2, y2 = c.bbox("t_close")
        x, y = (x1 + x2) // 2, (y1 + y2) // 2
        c.event_generate("<Motion>", x=x, y=y)
        c.event_generate("<ButtonPress-1>", x=x, y=y)
        c.event_generate("<ButtonRelease-1>", x=x, y=y)
        self.pump()
        self.assertIsNone(self.app.tracker)

    def test_tracker_key_and_live_update(self):
        a = self.app
        self.key("s")
        self.assertIsNotNone(a.tracker)
        t = a.tracker
        self.assertEqual(t.header_text, "0.0 hours studied in the past year")
        self.click("b_toggle")  # study while it is open
        self.tick(1800)
        self.clock.t += 31  # next refresh is due
        t.tick()
        self.pump()
        # the 25-minute timer finished: 25 min counted, not the extra 5 -> 0.4 h
        self.assertEqual(t.header_text, "0.4 hours studied in the past year")
        self.key("s")  # S again closes it (main window focused)
        self.assertIsNone(a.tracker)
        self.key("s")
        t = a.tracker
        t.top.focus_force()  # the tracker itself has the keyboard focus
        self.pump()
        t.top.event_generate("<KeyPress-s>")
        self.pump()
        self.assertIsNone(a.tracker)
        self.key("s")
        a.tracker.top.focus_force()
        self.pump()
        a.tracker.top.event_generate("<KeyPress-Escape>")
        self.pump()
        self.assertIsNone(a.tracker)

    def shot_tracker(self, name):
        if not SHOTS:
            return
        from PIL import ImageGrab
        t = self.app.tracker.top
        t.geometry("+300+300")
        for _ in range(5):
            self.root.update()
        self.root.after(250)
        self.root.update()
        box = (t.winfo_rootx(), t.winfo_rooty(), t.winfo_rootx() + t.winfo_width(), t.winfo_rooty() + t.winfo_height())
        ImageGrab.grab(box, all_screens=True).save(os.path.join(SHOTS, name + ".png"))

    # -- the time must not shake
    def cell_layout(self):
        """(x, y, font) of every shown character of the time."""
        a, c = self.app, self.canvas()
        holder = a.mini_main if a.compact else a.dig_main
        return [(round(c.coords(i)[0]), round(c.coords(i)[1]), c.itemcget(i, "font"))
                for i in a._digit_cells[holder] if c.itemcget(i, "text")]

    def test_stopwatch_digits_stay_still(self):
        """Proportional digits ("1" is narrower) used to re-centre the time on every frame,
        so the running stopwatch shook sideways. Each digit now has a fixed-width cell."""
        a = self.app
        self.key("t")
        self.click("b_toggle")
        for compact in (False, True):
            if compact:
                self.key("c")
            first = None
            # times with many "1"s and none, and every centisecond pattern in between
            for step in [0.01, 0.11, 1.0, 10.0, 0.37, 49.13, 61.0, 0.5, 100.0, 11.11] * 3:
                self.tick(step)
                layout = self.cell_layout()
                self.assertEqual(len(layout), 8, self.digits())  # "mm:ss" + ".cc"
                if first is None:
                    first = layout
                self.assertEqual(layout, first, f"the time moved at {self.digits()}")
        self.key("c")
        # the shown characters really are the time
        c = self.canvas()
        shown = "".join(c.itemcget(i, "text") for i in a._digit_cells[a.dig_main])
        self.assertEqual(shown, self.digits())

    def test_timer_digits_stay_still(self):
        a = self.app
        a.set_minutes(15)
        self.click("b_toggle")
        first = self.cell_layout()
        for _ in range(40):
            self.tick(7.3)  # 15:00 -> 10:08, through 14:11, 11:1x, ...
            self.assertEqual(self.cell_layout(), first, f"the time moved at {self.digits()}")

    def test_digits_hide_while_editing_and_change_shape(self):
        a = self.app
        self.click("digits")
        self.assertFalse(self.visible("digits"))
        a.editing[0].delete(0, "end")
        a.editing[0].insert(0, "1:30:00")
        a.edit_commit()
        self.pump()
        self.assertEqual(self.digits(), "1:30:00")
        self.assertTrue(self.visible("digits"))
        self.assertEqual(len(self.cell_layout()), 7)
        a.set_minutes(5)
        self.assertEqual(self.digits(), "05:00")
        self.assertEqual(len(self.cell_layout()), 5)  # leftover cells are emptied

    # -- tags
    def click_in(self, c, tag):
        """Click an item of another window's canvas (tag picker / tracker)."""
        items = [i for i in c.find_withtag(tag) if c.itemcget(i, "state") != "hidden"]
        self.assertTrue(items, f"{tag} is not there")
        x1, y1, x2, y2 = c.bbox(*items)
        x, y = (x1 + x2) // 2, (y1 + y2) // 2
        c.event_generate("<Motion>", x=x, y=y)
        c.event_generate("<ButtonPress-1>", x=x, y=y)
        c.event_generate("<ButtonRelease-1>", x=x, y=y)
        self.pump()

    def sessions(self):
        a = self.app
        return [(r["kind"], round(r["seconds"]), a.store.session_tags(r["id"])) for r in a.store.sessions()]

    def test_tag_line_and_picker_choose_several(self):
        a = self.app
        self.assertEqual(a.tagline_text, "+ tag")
        self.assertTrue(self.visible("b_tags"))
        self.click("b_tags")
        p = a.tag_picker
        self.assertIsNotNone(p)
        self.assertEqual(p.top.state(), "normal")
        self.assertEqual(p.rows, ["tag-quran", "tag-deep-work", "tag-research-paper", "tag-study", "tag-book"])
        self.click_in(p.c, "p_row:tag-quran")
        self.click_in(p.c, "p_row:tag-study")
        self.assertEqual(a.tags_sel, ["tag-quran", "tag-study"])
        self.assertEqual(p.hint_text, "2 chosen")
        self.assertEqual(a.tagline_text, "Quran  Study")
        self.shot_picker("14_tag_picker")
        self.click_in(p.c, "p_row:tag-quran")  # click again: un-chosen
        self.assertEqual(a.tagline_text, "Study")
        self.click_in(p.c, "p_row:tag-book")
        self.click_in(p.c, "p_row:tag-quran")  # kept in the picker's order, not click order
        self.assertEqual(a.tags_sel, ["tag-quran", "tag-study", "tag-book"])
        self.click_in(p.c, "p_clear")
        self.assertEqual(a.tags_sel, [])
        self.click_in(p.c, "p_row:tag-deep-work")
        self.click("b_tags")  # the tag line again closes it
        self.assertIsNone(a.tag_picker)
        self.key("g")         # G opens it, Esc closes it
        self.assertIsNotNone(a.tag_picker)
        a.tag_picker.top.event_generate("<KeyPress-Escape>")
        self.pump()
        self.assertIsNone(a.tag_picker)
        self.key("g")
        self.click("b_reset")  # clicking the main window closes it too
        self.assertIsNone(a.tag_picker)
        # remembered across restarts
        a._save_settings()
        with open(self.cfg, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["tags"], ["tag-deep-work"])
        self.shot("15_tagged")

    def test_many_tags_fit_on_the_tag_line(self):
        a = self.app
        a.set_tags(a.tag_ids())
        self.pump()
        self.assertTrue(a.tagline_text.endswith(("+2", "+3", "+4")), a.tagline_text)
        a.create_tag("A really long tag name here")
        a.set_tags([a.tag_ids()[-1]])
        self.assertTrue(a.tagline_text.startswith("A really"))
        items = self.app.full.find_withtag("tagline")
        x1, _y1, x2, _y2 = self.app.full.bbox(*items)
        self.assertLessEqual(x2 - x1, a.s(200))
        self.assertGreaterEqual(x1, 0)

    def test_timer_time_is_saved_with_all_chosen_tags(self):
        a = self.app
        a.set_tags(["tag-quran", "tag-deep-work"])
        self.click("b_toggle")
        self.tick(600)
        self.click("b_reset")
        self.assertEqual(self.sessions(), [("timer", 600, ["tag-quran", "tag-deep-work"])])
        totals = a.store.tag_day_totals()
        self.assertEqual(round(totals["tag-quran"]["2026-12-20"]), 600)
        self.assertEqual(round(totals["tag-deep-work"]["2026-12-20"]), 600)
        self.assertNotIn(None, totals)
        self.assertAlmostEqual(a.log.today, 600, delta=0.01)  # the day total counts it once

    def test_changing_tags_during_a_run(self):
        a = self.app
        a.set_tags(["tag-study"])
        self.click("b_toggle")
        self.tick(20)
        a.set_tags(["tag-quran"])   # under a minute in: the run is just re-tagged
        self.tick(600)
        a.set_tags(["tag-quran", "tag-book"])  # later: a new row starts, so each row's tags are true
        self.tick(300)
        a.toggle()                  # pause: changing tags while paused also starts a new row
        a.set_tags([])
        a.toggle()
        self.tick(120)
        self.click("b_reset")
        # (rows are ordered by wall-clock start time, which the fake clock doesn't move)
        self.assertCountEqual(self.sessions(), [("timer", 620, ["tag-quran"]),
                                                ("timer", 300, ["tag-quran", "tag-book"]),
                                                ("timer", 120, [])])
        self.assertAlmostEqual(a.log.today, 1040, delta=0.01)

    def test_stopwatch_time_is_added_with_tags(self):
        a = self.app
        self.key("t")
        a.set_tags(["tag-research-paper"])
        self.click("b_toggle")
        self.tick(900)
        self.click("b_toggle")
        self.click("b_add")
        self.assertEqual(self.sessions(), [("stopwatch", 900, ["tag-research-paper"])])

    def test_new_tag_rename_recolour_move_delete(self):
        a = self.app
        self.key("g")
        p = a.tag_picker
        p.top.focus_force()
        p.entry.focus_force()
        self.pump()
        p.entry.insert(0, "  Arabic ")
        p.entry.event_generate("<Return>")
        self.pump()
        arabic = a.store.find_tag("Arabic")
        self.assertIsNotNone(arabic)
        self.assertEqual(a.tags_sel, [arabic["id"]])  # a new tag is chosen right away
        self.assertEqual(p.entry.get(), "")
        self.assertIn(arabic["id"], p.rows)
        p.entry.insert(0, "quran")                    # an existing name: chosen, not duplicated
        p.entry.event_generate("<Return>")
        self.pump()
        self.assertEqual(len(a.tag_list), 6)
        self.assertEqual(a.tags_sel, ["tag-quran", arabic["id"]])
        # the "..." menu
        popups = []
        orig = tk.Menu.tk_popup
        tk.Menu.tk_popup = lambda m, x, y, entry="": popups.append(m)
        try:
            c = p.c
            c.event_generate("<Motion>", x=a.s(p.W / 2), y=a.s(p.HEAD + 5 * p.ROW + p.ROW / 2))
            self.pump()
            self.assertTrue(self.visible_in(c, f"p_more:{arabic['id']}"))  # shown on hover
            self.click_in(c, f"p_more:{arabic['id']}")
            m = p.tag_menu
            labels = [m.entrycget(i, "label") if m.type(i) != "separator" else "-"
                      for i in range(m.index("end") + 1)]
            self.assertEqual(labels, ["Rename", "Colour", "Move up", "Move down", "-", "Delete..."])
            self.assertEqual(m.entrycget(3, "state"), "disabled")  # it is last already
            m.invoke(2)  # move up
            self.pump()
            self.assertEqual(a.tag_ids().index(arabic["id"]), 4)
            self.assertEqual(a.tags_sel, ["tag-quran", arabic["id"]])
            self.more(p, arabic["id"])
            colours = p.tag_menu.nametowidget(p.tag_menu.entrycget(1, "menu"))
            colours.invoke(2)  # lavender
            self.pump()
            self.assertEqual(a.store.tag(arabic["id"])["color"], db.TAG_COLORS[2])
            self.more(p, arabic["id"])
            p.tag_menu.invoke(0)  # rename inline
            self.pump()
            tid, e, _w = p.renaming
            e.delete(0, "end")
            e.insert(0, "Quran")  # taken
            e.event_generate("<Return>")
            self.pump()
            self.assertEqual(p.hint_text, "that name is taken")
            self.assertEqual(a.store.tag(arabic["id"])["name"], "Arabic")
            p.rename_start(arabic["id"])
            self.pump()  # key events go to the focused box: let the focus move first
            p.renaming[1].delete(0, "end")
            p.renaming[1].insert(0, "Arabic grammar")
            p.renaming[1].event_generate("<Return>")
            self.pump()
            self.assertEqual(a.store.tag(arabic["id"])["name"], "Arabic grammar")
            self.assertEqual(a.tagline_text, "Quran  Arabic grammar")
        finally:
            tk.Menu.tk_popup = orig
        # delete: asks first when the tag has time
        self.click("b_toggle")
        self.tick(300)
        self.click("b_reset")
        p = a.tag_picker or (self.key("g") or a.tag_picker)
        answers = []
        p.delete(arabic["id"], confirm=lambda t, m: answers.append(m) or False)
        self.assertIn("5m", answers[0])
        self.assertIn(arabic["id"], a.tag_ids())  # said no
        p.delete(arabic["id"], confirm=lambda t, m: True)
        self.assertNotIn(arabic["id"], a.tag_ids())
        self.assertEqual(a.tags_sel, ["tag-quran"])
        self.assertEqual(self.sessions(), [("timer", 300, ["tag-quran"])])
        p.delete("tag-book", confirm=lambda t, m: self.fail("no time: no question"))
        self.assertNotIn("tag-book", a.tag_ids())

    def more(self, p, tid):
        """Hover a picker row (its "..." icon appears) and click the icon."""
        y = self.app.s(p.HEAD + p.rows.index(tid) * p.ROW + p.ROW / 2)
        p.c.event_generate("<Motion>", x=self.app.s(40), y=y)
        self.pump()
        self.click_in(p.c, f"p_more:{tid}")

    def visible_in(self, c, tag):
        return any(c.itemcget(i, "state") != "hidden" for i in c.find_withtag(tag))

    def test_tag_line_hides_in_focus_mode_and_compact(self):
        a = self.app
        self.click("b_toggle")
        a.pointer_inside = False
        self.tick(1)
        self.assertFalse(self.visible("b_tags"))
        a.pointer_inside = True
        self.tick(1)
        self.assertTrue(self.visible("b_tags"))
        self.key("g")
        self.key("c")  # compact closes the picker; G does nothing there
        self.assertIsNone(a.tag_picker)
        self.key("g")
        self.assertIsNone(a.tag_picker)

    def seed_tagged(self):
        H = 3600
        st = self.app.store
        for sid, day, secs, tags in (("1", "2026-12-20", 2 * H, ["tag-quran"]),
                                     ("2", "2026-12-19", 3 * H, ["tag-deep-work", "tag-study"]),
                                     ("3", "2026-12-01", 1 * H, ["tag-quran"]),
                                     ("4", "2026-06-01", 0.5 * H, []),
                                     ("5", "2025-03-01", 4 * H, ["tag-book"])):
            st.save_session(sid, "timer", day, f"{day}T10:00:00", f"{day}T11:00:00", secs, 1500, tags=tags)
        self.app.log.days.update(st.day_totals())

    def test_tracker_by_tag_and_filter(self):
        import datetime as dt
        a = self.app
        self.seed_tagged()
        t = self.open_tracker_by_click()
        self.assertEqual([k for k, _r in t.row_boxes],
                         ["tag-quran", "tag-deep-work", "tag-study", timer_app.UNTAGGED_KEY])
        self.assertEqual(t.by_tag_text, "Quran 3h  Deep Work 3h  Study 3h  Untagged 30m")
        quran = t.row_boxes[0][1]
        self.assertAlmostEqual(quran["share"], 3 / 6.5)
        self.assertEqual(quran["last7"], 2 * 3600)
        self.assertEqual(t.header_text, "6.5 hours studied in the past year")
        self.shot_tracker("16_tracker_by_tag")
        # click a row: the heatmap shows only that tag, in its colour
        self.click_in(t.c, "t_row:tag-quran")
        self.assertEqual(t.tag_filter, "tag-quran")
        self.assertEqual(t.header_text, "3.0 hours of Quran in the past year")
        self.assertEqual(t.filter_label, "Quran")
        self.assertEqual(t.cell_levels[dt.date(2026, 12, 19)], 0)
        self.assertEqual(t.cell_levels[dt.date(2026, 12, 20)], 2)
        self.assertIn("Active days: 2", t.stats_text)
        self.shot_tracker("17_tracker_quran")
        self.click_in(t.c, "t_row:tag-quran")  # again: everything
        self.assertEqual(t.tag_filter, timer_app.ALL_TAGS)
        self.assertEqual(t.cell_levels[dt.date(2026, 12, 19)], 2)
        self.click_in(t.c, f"t_row:{timer_app.UNTAGGED_KEY}")
        self.assertIsNone(t.tag_filter)
        self.assertEqual(t.header_text, "0.5 hours of untagged in the past year")
        # the filter menu
        orig = tk.Menu.tk_popup
        tk.Menu.tk_popup = lambda m, x, y, entry="": None
        try:
            self.click_in(t.c, "t_filter")
            m = t.filter_menu
            labels = [m.entrycget(i, "label") if m.type(i) != "separator" else "-"
                      for i in range(m.index("end") + 1)]
            self.assertEqual(labels, ["All tags", "-", "Quran", "Deep Work", "Research Paper", "Study", "Book",
                                      "Untagged"])
            m.invoke(6)  # Book: no time in the past year
            self.assertEqual(t.header_text, "0.0 hours of Book in the past year")
            t.set_view(2025)
            self.assertEqual(t.header_text, "4.0 hours of Book in 2025")
            self.assertEqual([k for k, _r in t.row_boxes], ["tag-book"])
            m = None
        finally:
            tk.Menu.tk_popup = orig
        # deleting the filtered tag goes back to all
        a.delete_tag("tag-book")
        self.assertEqual(t.tag_filter, timer_app.ALL_TAGS)
        self.assertEqual(t.by_tag_text, "Untagged 4h")
        # the window is tall enough for every row
        self.assertGreaterEqual(t.c.winfo_reqheight(), max(b[3] for b in [t.c.bbox("all")]) - 2)

    def test_tracker_by_tag_is_live_and_empty_hint(self):
        a = self.app
        self.key("s")
        t = a.tracker
        self.assertEqual(t.row_boxes, [])
        self.assertEqual(t.by_tag_text, "")
        a.set_tags(["tag-quran"])
        self.click("b_toggle")
        self.tick(600)
        self.clock.t += 31
        t.tick()  # the running session shows up (it is saved first)
        self.pump()
        self.assertEqual(t.by_tag_text, "Quran 10m")

    def shot_picker(self, name):
        if not SHOTS:
            return
        from PIL import ImageGrab
        self.root.geometry("+600+300")
        p = self.app.tag_picker
        p._place()
        for _ in range(5):
            self.root.update()
        self.root.after(250)
        self.root.update()
        x0 = min(p.top.winfo_rootx(), self.root.winfo_rootx())
        box = (x0, self.root.winfo_rooty(), self.root.winfo_rootx() + self.root.winfo_width(),
               max(self.root.winfo_rooty() + self.root.winfo_height(), p.top.winfo_rooty() + p.top.winfo_height()))
        ImageGrab.grab(box, all_screens=True).save(os.path.join(SHOTS, name + ".png"))

    def test_chime_file(self):
        path = os.path.join(self.tmp, "c.wav")
        timer_app.make_chime(path)
        import wave
        with wave.open(path) as w:
            self.assertEqual(w.getframerate(), 44100)
            self.assertGreater(w.getnframes(), 44100)


if __name__ == "__main__":
    unittest.main()
