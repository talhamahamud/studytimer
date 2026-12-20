"""Study Timer database: work sessions in SQLite, plus a mirrored backup copy.

Main copy  : %APPDATA%\\StudyTimer\\studytimer.db  (the reference / source of truth)
Backup copy: <folder the user picks>\\StudyTimer\\studytimer.db  (e.g. inside Google Drive)

sync_backup() makes the backup identical to the main copy, row by row: rows that differ or
are missing are copied from the main copy, rows that only exist in the backup are removed.
A damaged backup is rebuilt. Only exception: if the main copy has no sessions at all (new PC /
reinstall) and the backup has some, the backup is restored into the main copy instead.
"""
import datetime
import os
import sqlite3
import uuid

DB_NAME = "studytimer.db"
BACKUP_SUBDIR = "StudyTimer"
SCHEMA_VERSION = "1"

COLUMNS = {
    "sessions": ("id", "kind", "day", "started_at", "ended_at", "seconds", "planned"),
    "meta": ("key", "value"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,      -- 'timer', 'stopwatch' or 'imported'
    day        TEXT NOT NULL,      -- local date YYYY-MM-DD the time counts for
    started_at TEXT NOT NULL,      -- local ISO time
    ended_at   TEXT NOT NULL,
    seconds    REAL NOT NULL,      -- time worked
    planned    REAL                -- timer length chosen (NULL for stopwatch)
);
CREATE INDEX IF NOT EXISTS sessions_day ON sessions(day);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def new_id():
    return uuid.uuid4().hex


def backup_file(folder):
    """Where the backup database lives inside the folder the user picked."""
    return os.path.join(folder, BACKUP_SUBDIR, DB_NAME)


def detect_google_drive():
    """Best guess for the Google Drive folder, used as the starting point of the folder picker."""
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, "Google Drive"), os.path.join(home, "My Drive")]
    for letter in "GHIJKLMNOPQRSTUVWXYZ":
        candidates += [f"{letter}:\\My Drive", f"{letter}:\\Meine Ablage"]
    return next((c for c in candidates if os.path.isdir(c)), None)


def _connect(path, wal=False):
    con = sqlite3.connect(path, timeout=10)
    con.execute("PRAGMA busy_timeout = 10000")
    if wal:
        con.execute("PRAGMA journal_mode = WAL")
    return con


def _init_schema(con):
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('created_at', ?)", (now_iso(),))
    con.commit()


# ----------------------------------------------------------------------------- main store
class Store:
    """The main (reference) database, used by the app on its own thread."""

    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.con = _connect(path, wal=True)
        _init_schema(self.con)

    def close(self):
        try:
            self.con.close()
        except sqlite3.Error:
            pass

    def session_count(self):
        return self.con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    def day_totals(self):
        return {d: s for d, s in self.con.execute("SELECT day, SUM(seconds) FROM sessions GROUP BY day")}

    def sessions(self, day=None):
        q = "SELECT id, kind, day, started_at, ended_at, seconds, planned FROM sessions"
        args = ()
        if day:
            q += " WHERE day = ?"
            args = (day,)
        return [dict(zip(COLUMNS["sessions"], r)) for r in self.con.execute(q + " ORDER BY started_at", args)]

    def save_session(self, sid, kind, day, started_at, ended_at, seconds, planned=None):
        with self.con:
            self.con.execute(
                "INSERT INTO sessions(id, kind, day, started_at, ended_at, seconds, planned) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "ended_at = excluded.ended_at, seconds = excluded.seconds, planned = excluded.planned",
                (sid, kind, day, started_at, ended_at, round(float(seconds), 3), planned))

    def get_meta(self, key, default=None):
        row = self.con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(value)))

    def import_day_totals(self, days):
        """One-time import of the old history.json ({day: seconds}) as one row per day."""
        with self.con:
            for day, secs in days.items():
                if isinstance(day, str) and isinstance(secs, (int, float)) and secs > 0:
                    self.con.execute(
                        "INSERT OR IGNORE INTO sessions(id, kind, day, started_at, ended_at, seconds, planned) "
                        "VALUES (?, 'imported', ?, ?, ?, ?, NULL)",
                        (f"imported-{day}", day, f"{day}T00:00:00", f"{day}T00:00:00", float(secs)))


# ----------------------------------------------------------------------------- backup sync
def _valid_db(path):
    """True if path is a healthy Study Timer database with the expected columns."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return False
            for table, cols in COLUMNS.items():
                have = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
                if not set(cols) <= set(have):
                    return False
            return True
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _count_sessions(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        return con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    finally:
        con.close()


def _full_copy(src_path, dst_path):
    """Write a complete, consistent copy of src to dst (via a temp file, then swap in)."""
    tmp = dst_path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    src = _connect(src_path)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode = DELETE")  # one plain file, nothing extra to sync
        dst.commit()
    finally:
        dst.close()
        src.close()
    os.replace(tmp, dst_path)


def _mirror_rows(src_path, dst_path, plain_file=True):
    """Make dst's rows identical to src's. Returns (added, updated, removed).
    plain_file: keep dst as one plain file (for the backup); False when dst is the main db."""
    src = _connect(src_path)
    dst = _connect(dst_path)
    added = updated = removed = 0
    try:
        if plain_file:
            dst.execute("PRAGMA journal_mode = DELETE")
        with dst:
            for table, cols in COLUMNS.items():
                key = cols[0]
                sel = f"SELECT {', '.join(cols)} FROM {table}"
                want = {r[0]: r for r in src.execute(sel)}
                have = {r[0]: r for r in dst.execute(sel)}
                put = [r for k, r in want.items() if have.get(k) != r]
                gone = [(k,) for k in have if k not in want]
                if put:
                    dst.executemany(f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) "
                                    f"VALUES ({', '.join('?' * len(cols))})", put)
                if gone:
                    dst.executemany(f"DELETE FROM {table} WHERE {key} = ?", gone)
                if table == "sessions":
                    added = sum(1 for r in put if r[0] not in have)
                    updated = len(put) - added
                    removed = len(gone)
    finally:
        dst.close()
        src.close()
    return added, updated, removed


def sync_backup(main_path, backup_folder):
    """Mirror the main database into backup_folder. Never raises; returns a result dict:
    {"ok": bool, "mode": "copy"|"rows"|"restored"|"error", "added", "updated", "removed",
     "error": str, "path": backup db path, "at": time}"""
    result = {"ok": False, "mode": "error", "added": 0, "updated": 0, "removed": 0,
              "error": "", "path": "", "at": now_iso()}
    try:
        dst = backup_file(backup_folder)
        result["path"] = dst
        if not os.path.isdir(backup_folder):
            raise OSError(f"folder not found: {backup_folder}")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        main_ok = _valid_db(main_path)
        backup_ok = os.path.exists(dst) and _valid_db(dst)
        if main_ok and backup_ok and _count_sessions(main_path) == 0 and _count_sessions(dst) > 0:
            # main copy is empty (new PC / reinstall): bring the data back instead of wiping it
            added, updated, removed = _mirror_rows(dst, main_path, plain_file=False)
            result.update(ok=True, mode="restored", added=added, updated=updated, removed=removed)
            return result
        if not main_ok:
            raise sqlite3.DatabaseError("main database is not readable")
        if not backup_ok:
            if os.path.exists(dst):
                damaged = dst + ".damaged"
                os.replace(dst, damaged)  # keep it, just in case
            _full_copy(main_path, dst)
            result.update(ok=True, mode="copy", added=_count_sessions(dst))
            return result
        added, updated, removed = _mirror_rows(main_path, dst)
        result.update(ok=True, mode="rows", added=added, updated=updated, removed=removed)
    except Exception as e:  # disk full, Drive offline, permissions...
        result.update(ok=False, mode="error", error=f"{type(e).__name__}: {e}")
    return result
