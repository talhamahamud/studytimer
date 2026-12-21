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
SCHEMA_VERSION = "2"   # 2: tags + session_tags

COLUMNS = {
    "sessions": ("id", "kind", "day", "started_at", "ended_at", "seconds", "planned"),
    "meta": ("key", "value"),
    "tags": ("id", "name", "color", "position", "created_at"),
    "session_tags": ("id", "session_id", "tag_id"),   # id = "<session_id>:<tag_id>"
}
CORE_TABLES = ("sessions", "meta")  # a database from before tags (schema 1) is still valid

# calm colours that sit on the dark night background; new tags take the next unused one
TAG_COLORS = ["#6ee7b7", "#7dd3fc", "#c4b5fd", "#f9a8d4", "#fcd38d", "#fdba8c",
              "#bef264", "#5eead4", "#fca5a5", "#cbd5e1"]
# the user's own examples, added once; fixed ids so a restore from the backup can't duplicate them
DEFAULT_TAGS = [("tag-quran", "Quran"), ("tag-deep-work", "Deep Work"),
                ("tag-research-paper", "Research Paper"), ("tag-study", "Study"), ("tag-book", "Book")]
TAG_MAX_LEN = 24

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
CREATE TABLE IF NOT EXISTS tags (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    color      TEXT NOT NULL,
    position   INTEGER NOT NULL DEFAULT 0,   -- order in the tag picker
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_tags (    -- a session can have several tags
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tag_id     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS session_tags_session ON session_tags(session_id);
CREATE INDEX IF NOT EXISTS session_tags_tag ON session_tags(tag_id);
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


def clean_tag_name(name):
    """Trimmed, single-spaced, at most TAG_MAX_LEN characters ('' if nothing is left)."""
    return " ".join(str(name or "").split())[:TAG_MAX_LEN].strip()


def _init_schema(con):
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    con.execute("UPDATE meta SET value = ? WHERE key = 'schema_version' AND CAST(value AS INTEGER) < ?",
                (SCHEMA_VERSION, int(SCHEMA_VERSION)))
    con.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('created_at', ?)", (now_iso(),))
    if con.execute("SELECT 1 FROM meta WHERE key = 'tags_seeded'").fetchone() is None:
        for i, (tid, name) in enumerate(DEFAULT_TAGS):
            con.execute("INSERT OR IGNORE INTO tags(id, name, color, position, created_at) VALUES (?, ?, ?, ?, ?)",
                        (tid, name, TAG_COLORS[i % len(TAG_COLORS)], i, now_iso()))
        con.execute("INSERT INTO meta(key, value) VALUES ('tags_seeded', ?)", (now_iso(),))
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

    def save_session(self, sid, kind, day, started_at, ended_at, seconds, planned=None, tags=None):
        """Insert or update a session. tags: list of tag ids to set on it (None = leave as is)."""
        with self.con:
            self.con.execute(
                "INSERT INTO sessions(id, kind, day, started_at, ended_at, seconds, planned) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "ended_at = excluded.ended_at, seconds = excluded.seconds, planned = excluded.planned",
                (sid, kind, day, started_at, ended_at, round(float(seconds), 3), planned))
            if tags is not None:
                self._set_session_tags(sid, tags)

    # -- tags
    def tags(self):
        """All tags in picker order: [{"id", "name", "color", "position", "created_at"}]."""
        q = f"SELECT {', '.join(COLUMNS['tags'])} FROM tags ORDER BY position, created_at, name"
        return [dict(zip(COLUMNS["tags"], r)) for r in self.con.execute(q)]

    def tag(self, tid):
        return next((t for t in self.tags() if t["id"] == tid), None)

    def find_tag(self, name):
        name = clean_tag_name(name).casefold()
        return next((t for t in self.tags() if t["name"].casefold() == name), None)

    def add_tag(self, name, color=None):
        """Create a tag and return it; an existing tag with the same name (any case) is
        returned instead of making a duplicate. Returns None for an empty name."""
        name = clean_tag_name(name)
        if not name:
            return None
        existing = self.find_tag(name)
        if existing:
            return existing
        tags = self.tags()
        if color is None:
            used = [t["color"] for t in tags]
            color = min(TAG_COLORS, key=lambda c: (used.count(c), TAG_COLORS.index(c)))
        pos = max((t["position"] for t in tags), default=-1) + 1
        tid = "tag-" + new_id()
        with self.con:
            self.con.execute("INSERT INTO tags(id, name, color, position, created_at) VALUES (?, ?, ?, ?, ?)",
                             (tid, name, color, pos, now_iso()))
        return self.tag(tid)

    def rename_tag(self, tid, name):
        """Returns True if renamed (False for an empty name or one another tag already has)."""
        name = clean_tag_name(name)
        other = self.find_tag(name) if name else None
        if not name or (other and other["id"] != tid):
            return False
        with self.con:
            self.con.execute("UPDATE tags SET name = ? WHERE id = ?", (name, tid))
        return True

    def set_tag_color(self, tid, color):
        with self.con:
            self.con.execute("UPDATE tags SET color = ? WHERE id = ?", (color, tid))

    def move_tag(self, tid, step):
        """Move a tag up (-1) or down (+1) in the picker."""
        ids = [t["id"] for t in self.tags()]
        if tid not in ids:
            return
        i = ids.index(tid)
        j = min(max(i + step, 0), len(ids) - 1)
        ids.insert(j, ids.pop(i))
        with self.con:
            self.con.executemany("UPDATE tags SET position = ? WHERE id = ?", list(enumerate(ids)))

    def delete_tag(self, tid):
        """Remove a tag; its sessions stay (and count as untagged if it was their only tag)."""
        with self.con:
            self.con.execute("DELETE FROM session_tags WHERE tag_id = ?", (tid,))
            self.con.execute("DELETE FROM tags WHERE id = ?", (tid,))

    def tag_seconds(self, tid):
        row = self.con.execute("SELECT SUM(s.seconds) FROM sessions s JOIN session_tags st "
                               "ON st.session_id = s.id WHERE st.tag_id = ?", (tid,)).fetchone()
        return row[0] or 0.0

    def _set_session_tags(self, sid, tags):
        keep = list(dict.fromkeys(tags))  # no duplicates, order kept
        self.con.execute("DELETE FROM session_tags WHERE session_id = ?", (sid,))
        self.con.executemany("INSERT OR IGNORE INTO session_tags(id, session_id, tag_id) VALUES (?, ?, ?)",
                             [(f"{sid}:{t}", sid, t) for t in keep])

    def set_session_tags(self, sid, tags):
        with self.con:
            self._set_session_tags(sid, tags)

    def session_tags(self, sid):
        return [r[0] for r in self.con.execute(
            "SELECT st.tag_id FROM session_tags st JOIN tags t ON t.id = st.tag_id "
            "WHERE st.session_id = ? ORDER BY t.position", (sid,))]

    def tag_day_totals(self):
        """{tag_id: {day: seconds}} for every tag that has time, plus None: {day: seconds}
        for sessions with no (existing) tag. A session with several tags counts for each."""
        out = {}
        for tid, day, secs in self.con.execute(
                "SELECT st.tag_id, s.day, SUM(s.seconds) FROM sessions s "
                "JOIN session_tags st ON st.session_id = s.id JOIN tags t ON t.id = st.tag_id "
                "GROUP BY st.tag_id, s.day"):
            out.setdefault(tid, {})[day] = secs
        for day, secs in self.con.execute(
                "SELECT s.day, SUM(s.seconds) FROM sessions s WHERE NOT EXISTS ("
                "SELECT 1 FROM session_tags st JOIN tags t ON t.id = st.tag_id WHERE st.session_id = s.id) "
                "GROUP BY s.day"):
            out.setdefault(None, {})[day] = secs
        return out

    def multi_tagged_seconds(self):
        """Seconds of sessions with 2+ tags (they count toward each, so tag totals overlap)."""
        row = self.con.execute(
            "SELECT SUM(seconds) FROM sessions WHERE id IN (SELECT st.session_id FROM session_tags st "
            "JOIN tags t ON t.id = st.tag_id GROUP BY st.session_id HAVING COUNT(*) > 1)").fetchone()
        return row[0] or 0.0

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
                if not have and table not in CORE_TABLES:
                    continue  # made before this table existed: fine, it is added on sync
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


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _mirror_rows(src_path, dst_path, plain_file=True, keep_extra=False):
    """Make dst's rows identical to src's. Returns (added, updated, removed).
    plain_file: keep dst as one plain file (for the backup); False when dst is the main db.
    keep_extra: don't delete rows that only dst has (used when restoring into the main db)."""
    src = _connect(src_path)
    dst = _connect(dst_path)
    added = updated = removed = 0
    try:
        if plain_file:
            dst.execute("PRAGMA journal_mode = DELETE")
        dst.executescript(SCHEMA)  # an older backup gets the newer tables
        src_tables = _tables(src)
        with dst:
            for table, cols in COLUMNS.items():
                if table not in src_tables:
                    continue  # src is older than this table: nothing to copy, nothing to delete
                key = cols[0]
                sel = f"SELECT {', '.join(cols)} FROM {table}"
                want = {r[0]: r for r in src.execute(sel)}
                have = {r[0]: r for r in dst.execute(sel)}
                put = [r for k, r in want.items() if have.get(k) != r]
                gone = [] if keep_extra else [(k,) for k in have if k not in want]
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
            added, updated, removed = _mirror_rows(dst, main_path, plain_file=False, keep_extra=True)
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
