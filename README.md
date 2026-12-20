# Study Timer

A small, distraction-free floating **Timer + Stopwatch** for Windows 11, made for studying.

- Timer with presets (5/15/25/45/60 min), scroll or type any length, +1 min, soft chime when done
- Stopwatch with laps
- **Worked today** total: timer time counts automatically; stopwatch time only when you choose to add it
- Every session is stored in a local SQLite database, with an optional mirrored backup in a folder
  of your choice (e.g. Google Drive). The local copy is always the reference.
- Floating, always-on-top, compact "time only" mode, hides to the system tray when closed

## Run from source

```powershell
pip install -r requirements.txt
pythonw "Study Timer.pyw"
```

## Tests

```powershell
python -m unittest tests.test_engine tests.test_db tests.test_ui
```

## Build the .exe

See the build section in [CLAUDE.md](CLAUDE.md).
