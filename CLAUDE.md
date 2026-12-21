# Study Timer

A small, distraction-free **floating Timer + Stopwatch** for Windows 11. The user built it to use while studying.
It works like the Microsoft Clock app but is smaller and calmer, and it stays on top of other windows.
The user runs it as an installed `.exe` that is pinned to the Windows taskbar.

Stack: Python 3.12, Tkinter (UI), Pillow (anti-aliased drawing), pystray (tray icon), PyInstaller (exe).
Git repo: https://github.com/talhamahamud/studytimer (branch `main`, MIT license). `build/`, caches and `*.db` files are git-ignored; the user's real data lives in `%APPDATA%\StudyTimer`, never in the repo.

## Files

| File | What it is |
|---|---|
| `engine.py` | Timing logic only, no UI: `Countdown`, `Stopwatch`, `DailyLog`, formatting and `parse_duration`. Takes an injectable `clock`, so it can be tested without waiting in real time. |
| `tracker.py` | Study-tracker maths, no UI: colour `level()`, the month-grouped `layout()`, streaks, `summary()` and the per-tag `tag_breakdown()`. |
| `db.py` | SQLite database (`Store`, including tags) and the backup mirror (`sync_backup`). No UI. |
| `timer_app.py` | The whole UI: the `App` class, `TrackerWindow`, `TagPicker`, Pillow image renderers, tray, single-instance logic and `main()`. |
| `Study Timer.pyw` | Launcher used for running without a console and as the PyInstaller entry point. |
| `icon.ico` | App icon (a mint ring on dark), made by `img_app_icon()`. |
| `tests/test_engine.py` | Unit tests for `engine.py`. |
| `tests/test_tracker.py` | Tests for `tracker.py` (levels, layout, ranges, streaks, tag breakdown). |
| `tests/test_db.py` | Database and backup-sync tests (drift, damaged backup, restore onto an empty main copy, missing folder, tags, schema-1 backups). |
| `tests/test_ui.py` | Drives the real Tk window: simulated clicks and keys, a fake clock, and optional screenshots. |
| `requirements.txt` | `Pillow`, `pystray` (`pyinstaller` is needed only to build). |
| `build/` | PyInstaller output. Generated, so it is safe to delete and rebuild. |

## Features (current behaviour)

- **Two tabs:** Timer and Stopwatch. They run **independently and at the same time**. A small dot on a tab shows that the other mode is running.
- **Setting the timer:**
  - Preset chips: 5/15/25/45/60 min.
  - Mouse wheel over the ring: ±1 min (Ctrl: ±5).
  - Click the digits to type a duration: `25`, `1.5`, `25:30`, `1:30:00`, `1h30m`, `90s`.
  - **+1** adds a minute in any state.
  - **Reset** returns to the time the user chose (`Countdown.base`), not to the time extended by +1.
- **Timer finished:**
  - A soft amber ring and "TIME'S UP" appear.
  - A soft 3-note chime plays 3 times. It is generated as a WAV and played with `winsound`.
  - The window comes back and comes to the front, even if it was hidden in the tray.
  - Clicking anywhere dismisses it.
- **Stopwatch:** start/pause, laps (the last 2 are shown), reset. It shows centiseconds while under 1 h.
- **Worked-today total** ("today 1h 25m", small and faint inside the ring below the time, on both tabs; also in the tray tooltip):
  - **Timer time counts automatically**, but only time it actually ran. `App._credit_timer()` adds the growth of `Countdown.elapsed` (`duration - remaining`) every frame.
    - Pauses don't count. A run stopped halfway by Reset still counts what was worked (`reset()` credits before resetting).
    - It can never count more than the timer's length, even if the PC slept.
  - **Stopwatch time is added only when the user chooses** (they asked for it to be optional).
    - When the stopwatch is paused with time not yet added, a soft sky-blue pill "+ add 12:34 to today" (`b_add`, group `g_add`) replaces the laps line. The `A` key does the same.
    - `self.sw_added` remembers how much was already added, so the same time can't be added twice, and the next pause offers only the new part. Stopwatch Reset clears it; time that was never added is simply not counted.
  - Totals come from the **database** (see below). A new day starts at 0 and old days are kept. Tests inject `today=` to fake the date.
- **Database (`db.py`)**, kept so the user can reuse their study data later:
  - The main copy is `%APPDATA%\StudyTimer\studytimer.db`. It is SQLite in WAL mode, so `-wal` and `-shm` files sit next to it. **The main copy is the reference.**
  - Table `sessions(id, kind, day, started_at, ended_at, seconds, planned)`:
    - `kind` is `timer`, `stopwatch` or `imported`.
    - One timer *run* (start until reset or finish, pauses included) is **one row**.
    - The row is written while the timer runs (`_flush_session` every 30 s) and finalised by `_end_timer_session`.
    - A run that crosses midnight is split into one row per day.
    - Each stopwatch "add to today" is its own row.
    - A run whose tags are changed after its first minute is ended there and a new row starts (see Tags), so one run can be several rows.
  - Table `tags(id, name, color, position, created_at)` and `session_tags(id, session_id, tag_id)` (`id` = `"<session>:<tag>"`, so the backup mirror can key on the first column like every table).
  - Table `meta(key, value)` holds `schema_version` (now `2`), `created_at`, `imported_history` and `tags_seeded`.
  - The old `history.json` was imported once as `imported` rows and renamed to `history.json.imported`.
- **Tags** (the user asked for flexible tags like Quran, Deep Work, Research Paper, Study, Book, several at a time, with analysis per tag):
  - The 5 examples are added once (`DEFAULT_TAGS`, fixed ids like `tag-quran`, so a restore can't duplicate them). Deleted ones don't come back.
  - **Tag line** at `TAG_Y = 52`, between the top bar and the ring: faint "+ tag", or the chosen tags with colour dots ("Quran  Study  +2" when they don't fit). Group `g_tags`, hidden in focus mode like the top bar, not shown in compact mode. Redrawn only when `_tagline_key` changes.
  - Clicking it or **G** opens the `TagPicker` popup (beside the main window): click rows to choose any number of tags, type in the box + Enter to add one (it is chosen at once; an existing name, any case, is reused), "clear", and a "…" on hover → Rename (inline Entry), Colour (`db.TAG_COLORS`, names in `TAG_COLOR_NAMES`), Move up/down, Delete (asks first if it has ≥1 min; its sessions stay, just without that tag). Esc, ×, the tag line, or any click on the main window closes it.
  - `App.tags_sel` (saved as `tags` in settings) applies to time from now on: new timer rows and each stopwatch "add". `set_tags()` mid-run: under 1 min worked the run is re-tagged, otherwise `_end_timer_session()` and a new row starts.
  - A session with several tags counts **in full for each** tag (shares can add up to >100%; the tracker says so when it happens). The day total still counts it once.
  - **Tracker "By tag" section** under the heatmap: one row per tag with time in the range (biggest first, "Untagged" last): dot, name, bar, time, share of all study time, last 7 days. Clicking a row (or the "All tags ▾" pill) filters the heatmap/header/stats to that tag, drawn in shades of its colour (`tag_level_colors`). Data: `Store.tag_day_totals()`; `draw()` flushes the running session first so it is live.
- **Backup copy:** the user picks a folder (meant for their Google Drive) with the **cloud icon** in the top bar. The file goes to `<folder>\StudyTimer\studytimer.db`, and the folder is saved as `backup_dir` in settings.
  - `db.sync_backup(main, folder)` makes the backup **identical to the main copy, row by row**. Differing or missing rows are copied from the main copy, and rows only in the backup are deleted. This is the user's rule: "the default folder wins".
    - A damaged backup is renamed `.damaged` and rebuilt with a full copy.
    - The backup stays one plain file (journal mode DELETE).
    - A backup from before tags (schema 1) is still valid: only `sessions`/`meta` are required (`CORE_TABLES`), and `_mirror_rows` adds the missing tables. A restore uses `keep_extra=True`, so it never deletes the main copy's tags.
    - The function never raises; it returns a result dict.
  - **Safety exception:** if the main copy has **zero sessions** and the backup has some (new PC or reinstall), the backup is restored *into* the main copy (mode `restored`) instead of being wiped. Don't remove this.
  - When it syncs: at startup, when a timer run ends, when stopwatch time is added, on choose/"Back up now", on hide, at most every 5 min while running, and synchronously on quit.
    - It runs on a background thread (`_sync_worker`, woken by `_sync_wanted`).
    - Results come back through `self._calls`, and `_sync_lock` stops two syncs from running at once.
  - Cloud icon colour: FAINT = off, MUTED = pending, accent = backed up, amber (`DONE`) = last backup failed.
  - Clicking it opens a `tk.Menu` with: folder (label), status (label), Choose/Change backup folder... (`filedialog.askdirectory`, which starts in the detected Google Drive), Back up now, Turn off backup, Open data folder.
- **Study tracker** (the user asked for one "like LeetCode", from a screenshot of LeetCode's submissions heatmap):
  - It is a separate floating window (`TrackerWindow`, title "Study tracker"), opened by **clicking "today …"** in the main window, the **S** key, or the tray menu.
    - S or Esc closes it. Its own window binds those keys too, because it takes the keyboard focus.
    - It opens next to the main window, left of it if there is room.
  - One square per day. Weeks are columns with Sunday at the top, and a new column starts at each month, so months are visually separated. This is LeetCode's layout.
  - Views: "Past year" (from this month last year up to today, 13 months) or one calendar year (from a menu of years that have data). Future days are drawn dim.
  - **Colour levels (the user's spec): 8 hours split into 4 quarters of 2 h each, and 8 h or more is the max colour.**
    - 0 = none (or under 1 min), 1 = <2h, 2 = 2–4h, 3 = 4–6h, 4 = 6–8h, 5 = 8h+.
    - The colours are `LEVEL_COLORS`, mint shades from deep to near-white.
  - Header: total hours in the range. Stats: active days, max streak, current streak (it counts from yesterday if today is still empty), best day, average per active day.
  - Hovering shows "7h studied · Thu, Dec 17, 2026", and the legend squares show their range.
  - Data comes from `app.log.days` (loaded from the database and live). It redraws every 30 s while open.
- **Focus mode:** while something is running, the top bar and buttons hide when the mouse leaves the window. Only the ring and time stay visible.
- **Compact mode** (the `C` key or the top-bar button):
  - A 140×48 pill showing **only the time**. The user explicitly asked for no ring there.
  - A tiny expand icon appears only on hover. Double-clicking the pill also expands it.
- **Closing (× or Alt+F4) hides to the system tray.** The app keeps running.
  - Tray left-click: show or hide the window.
  - The tray menu has Show/Hide, Start/Pause, Reset, Study tracker and Quit.
  - The tray tooltip shows the remaining time.
  - A one-time notification is shown the first time the app is closed.
  - The real ways to exit are Quit in the tray menu or **Ctrl+Q**.
- **Single instance:** launching again (for example from the pinned taskbar icon while the app is hidden) signals the running copy to show itself, and the new copy then exits.
- **Window:**
  - Borderless (`overrideredirect`) with Windows 11 rounded corners and a border colour set through DWM.
  - It still gets a taskbar button through `WS_EX_APPWINDOW`.
  - It can be dragged from anywhere. Pin toggles always-on-top. Wheel over the top bar changes opacity (35–100%).
- **Keys:** Space start/pause · R reset · L lap / +1 min · A add stopwatch time to today · S study tracker · G tags · T or Tab switch tab · C compact · P pin · ↑/↓ ±1 min · Enter edit time · Esc dismiss/exit compact · Ctrl+Q quit.
- **Settings** are saved in `%APPDATA%\StudyTimer\settings.json`:
  - Keys: `x, y, mode, duration, pinned, opacity, tray_hint_shown, backup_dir, tags`.
  - `studytimer.db`, `chime.wav` and `icon.ico` are in the same folder.

## Design / theme: "Refined dark night"

The user disliked the first design (dark indigo with mint/lavender), mainly its **colours**. They picked "Refined dark night" from four options, so keep this look.

- **Background:** deep blue-black gradient (`BG_TOP #10131f` → `BG_BOT #090b14`) with a very soft bloom (`GLOW`) behind the ring.
- **Colours (changed twice, follow the latest):**
  - The first design used indigo with mint/lavender, and the user disliked its colours. Next came "Refined dark night" with multi-colour gradient rings (teal→violet etc.), and they **disliked the gradient combination** too.
  - They asked for **mint** for the timer, the ring and the other accents, with a stopwatch colour that goes with it.
  - Now: Timer `MINT #6ee7b7`, Stopwatch `SKY #7dd3fc` (soft sky blue), Time's up `AMBER #fcc07a`.
  - `GRAD` still has (start, end) pairs, but **both ends are the same colour on purpose: keep the rings and play button solid, with no multi-colour gradients.**
- **Ring:** a thin solid ring (`RING_D 146`, `RING_W 5`) with a soft glow.
  - `img_conic` still paints it, going start → end → start, so if a gradient is ever wanted again, a full ring has no seam at 12 o'clock.
- **Few boxes:**
  - Tabs are plain text, with a small bar in the mode colour under the active one (`im_knob`, animated).
  - Preset chips are plain numbers. A soft pill appears only on hover or for the chosen one.
  - Reset, +1 and lap are bare icons with a faint circle on hover. Only the play button is filled, in the mode colour.
- **Text:** a letter-spaced uppercase status label above the digits (`spaced()`: READY / FOCUS / PAUSED / TIME'S UP / LAP 3). Large thin digits (48 px and auto-shrinking). "today 1h 05m" below the digits.
  - Messages (flash, editing hint) appear in the info line under the ring, not inside it.
- **Colours:** `ACCENT` (text accents), `DONE` (time-up text), `TEXT/MUTED/FAINT`. All are constants at the top of `timer_app.py`.
- **Fonts:** Segoe UI Variable Display Light for the main window's digits. The **compact pill uses Semibold** (`Segoe UI Variable Display Semib`, the family name Windows reports), because the user found the light digits too thin there. Labels use Segoe UI Variable Text for labels, Segoe Fluent Icons for small icons.
- Play/pause/check are **drawn with Pillow** (`draw_glyph`), not font glyphs, because the font glyphs looked thin.
- The app icon (`img_app_icon` → `icon.ico`) uses the same mint ring. Regenerate `icon.ico` if the palette changes.
- Full window: 240×304 logical px. All sizes go through `self.s()` for DPI scaling. The process is DPI-aware.
- **Performance:** the ring is redrawn every frame while running. `img_ring` draws at 2× with `reduce()` and caches the track, which takes about 4 ms per frame. The first version took 27 ms. Measure if you change it, and keep it well under the 33 ms frame budget.

## Architecture notes (read before changing the UI)

- **Everything is drawn on one `tk.Canvas` per view:** `self.full` and `self.mini`, swapped with `pack`/`pack_forget`.
  - Rings, buttons and backgrounds are Pillow RGBA images rendered at 3× and downsampled (`SS = 3`) for anti-aliasing.
  - The ring is re-rendered only when its quantised progress changes (`_ring` cache). It is pasted into one reused `PhotoImage`.
- **One refresh loop:**
  - `_loop()` runs every 33 ms and calls `render()`. `render()` calls `timer.update()`, which returns True exactly once when the timer finishes (that triggers `_on_finish`).
  - `_loop` schedules its next call *first*, so an exception in one frame can't freeze the clock.
- **Buttons are canvas items tagged `"btn"` plus a unique tag**, registered in `self._buttons` (`_add_button`). Clicks are dispatched in the canvas-level `_on_press`/`_on_release` using the `"current"` item, and only if press and release happen on the same button and it wasn't a drag (>4 px).
- **Visibility is driven by item tags/groups** (`g_top`, `g_ctrl`, `g_chips`, `g_line`, `g_mini`) through `_show()`, which caches state. `render()` decides visibility every frame.
- **Threading:** pystray runs in a daemon thread. Tray callbacks must **never touch Tk directly**. They put functions on `self._calls` (a `queue.Queue`), and `_loop` runs them on the Tk thread.
- **Single instance:** `single_instance()` in `main()` uses the named mutex `Local\StudyTimer.SingleInstance` and the auto-reset event `Local\StudyTimer.Show`. `_loop` polls the event with `WaitForSingleObject(..., 0)`.
- **No explicit AppUserModelID is set, on purpose.** Setting one stopped the running window from merging with the pinned taskbar icon.
- `App(root, clock=..., settings_path=..., sound=..., tray=False, show_event=None, history_path=None, today=None, db_path=None, background_sync=True)`.
  - The database defaults to the settings file's folder, so tests get a temp DB automatically.
  - Tests pass `background_sync=False`, so backups run inline and deterministically. Tests use the defaults (no tray, no sound, temp settings). `main()` passes `tray=True`.

## Gotchas found while building (don't reintroduce)

1. **Tk turns a fast second click into `<Double-Button-1>`** and does not fire `<ButtonPress-1>`. Without handling, quick repeated clicks (play→pause, +1 twice) were lost. `_on_double` forwards to `_on_press` unless it is a double-click on empty space in compact mode.
2. **`canvas.bbox()` returns `None` for hidden items.** This crashed the loop when both modes ran and the mouse was away. Position items with `font.measure()` instead.
3. **`winfo_x()` lags right after `geometry()`.** Use `_win_pos()`, which parses `root.geometry()`, when saving or dragging.
4. **The time-edit Entry must not commit on `<FocusOut>`.** Focus is lost when switching apps. Clicking on the canvas commits it (in `_on_press`), Enter commits, and Esc cancels.
5. **Global key bindings are on the root, so they also fire while typing in the Entry.** Every key handler returns early when `self.editing` is set.
6. **`winsound.SND_ASYNC` cannot be combined with `SND_MEMORY`.** That is why the chime is written to a WAV file.
7. **`_win11_style()` briefly withdraws and re-shows the window** about 40 ms after start, to get the taskbar button. Automated clicks during that moment are lost, so the tests call `settle()` first.
8. **Don't rewrite source files with PowerShell `Get-Content`/`Set-Content`.** It once turned `·` into `Â·` (wrong encoding) and added a BOM. Use the Edit tool or Python with `encoding="utf-8"`.
9. **Create every `PhotoImage` with `master=self.root`.** Otherwise it belongs to the first Tk root, and a second root (in tests) fails with "image doesn't exist".
10. **`tk.Menu.tk_popup` blocks until the menu is dismissed.** Tests replace it (see `test_cloud_menu`) and call `menu.invoke()`.
11. **Top-bar layout is tight** (`SEG_X, SEG_W = 10, 130`; icons at `FULL_W-18/-40/-62/-84`, 22 px hit areas). Recheck the spacing if you add an icon.
12. **Tk sends key events to the focused widget**, and focus moves asynchronously. In tests, `pump()` after focusing an Entry before generating keys on it.
13. **The time must not shake.** Segoe UI digits are proportional ("1" is ~16 px, others ~25 px at 48 px). Drawing the time as one centred string made it slide sideways on every frame (very visible on the running stopwatch, full and compact). `_place_digits` now draws one text item per character in fixed-width cells (`_cell_w`: every digit gets the widest digit's width), and picks the font size from that shape-only width. `dig_main`/`dig_suf`/`mini_main`/`mini_suf` are hidden holders of the plain text (tests read them); the visible items are in `_digit_cells`. Tests: `test_*_digits_stay_still`.

## Testing

Always run the tests after a change. The user asked for every function to be double-checked.

```powershell
python -m unittest tests.test_engine tests.test_db tests.test_tracker tests.test_ui   # 77 tests, ~35 s, opens real windows
$env:SHOTS="C:\some\folder"; python -m unittest tests.test_ui   # also saves PNG screenshots of each state
```

- `test_ui.py` fails a test if **any exception happens inside a Tk callback** (`report_callback_exception` is hooked). Tkinter otherwise only prints those errors.
- It fakes the mouse as being over the window (`_update_pointer` is stubbed). Set `app.pointer_inside = False` to test focus-mode hiding.
- `foreground()` taps Alt and calls `SetForegroundWindow` so key events reach the window.
- The tray is tested with a fake object (`test_close_runs_in_background`).
- Run the suite a few times. Focus and timing issues show up as flakiness.
- Look at screenshots to check visual changes. The user's own Microsoft Clock overlay sits top-right and can cover the default window position, so `shot()` moves the window to +300+300 first.

## Build and install the .exe

The user has the installed exe **pinned to the taskbar**, so keep the same install path and exe name, or the pin breaks.

```powershell
cd "c:\Users\User\Special Projects\Timer"
$ico = (Resolve-Path icon.ico).Path   # must be absolute: --specpath build changes the base dir
python -m PyInstaller --noconfirm --clean --windowed --onedir --name "Study Timer" --icon "$ico" `
  --hidden-import pystray._win32 --distpath build\dist --workpath build\work --specpath build "Study Timer.pyw"

# Install (no admin): first quit the running copy (tray > Quit, or Ctrl+Q), because the files are locked while it runs
$dest = "$env:LOCALAPPDATA\Programs\Study Timer"
Remove-Item -Recurse -Force "$dest\_internal"
Copy-Item -Recurse -Force "build\dist\Study Timer\*" $dest
```

- **Before installing, check whether the installed copy is running, and ask the user before force-closing it.** Force-closing loses a running timer or stopwatch. A copy you started yourself for a smoke test can be quit gracefully: bring it to the front and send Ctrl+Q, which saves first.
- Installed exe: `%LOCALAPPDATA%\Programs\Study Timer\Study Timer.exe`.
- Shortcuts: Start Menu `Study Timer.lnk` and Desktop `Study Timer.lnk`. They were created with `WScript.Shell`, and the icon comes from the exe.
- `--onedir` is used so it starts fast. `--hidden-import pystray._win32` is required because pystray picks its backend dynamically.
- After installing, smoke-test the exe:
  - It launches and its window title is `Study Timer`.
  - A second launch exits with code 0, and only one copy is left running.
  - Pressing S opens the "Study tracker" window, and pressing S again closes it. Find windows by title (`FindWindowW`); the tracker has its own title.
  - Posting `WM_CLOSE` to its window keeps the process alive with the window hidden.
  - Launching again shows the window.

## Working with this user

- They describe features informally (and with typos). Restate what you understood, then build it.
- They want things verified properly, not just written. Run the tests, look at screenshots, and run the installed exe.
- The user has two monitors with different scaling. Monitor 2 is at physical x 2400–4800, and they keep the window there. A screenshot of a window on monitor 2 can come out black; that is a capture problem, not an app bug.
- They like small, calm, distraction-free UI. Don't add clutter, extra rings or indicators unless asked. They removed the ring from compact mode on purpose.
