import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db


def rows(path, table="sessions"):
    con = sqlite3.connect(path)
    try:
        cols = ", ".join(db.COLUMNS[table])
        return sorted(con.execute(f"SELECT {cols} FROM {table}"))
    finally:
        con.close()


class DBTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.main = os.path.join(self.tmp, "main", db.DB_NAME)
        self.drive = os.path.join(self.tmp, "My Drive")
        os.makedirs(self.drive)
        self.store = db.Store(self.main)
        self.backup = db.backup_file(self.drive)

    def tearDown(self):
        self.store.close()

    def add(self, sid, day="2026-12-20", secs=600, kind="timer"):
        self.store.save_session(sid, kind, day, f"{day}T10:00:00", f"{day}T10:10:00", secs, 1500)

    def assertMirrored(self):
        for table in db.COLUMNS:
            self.assertEqual(rows(self.backup, table), rows(self.main, table), table)

    # -- main store
    def test_store_sessions_and_totals(self):
        self.assertEqual(self.store.session_count(), 0)
        self.add("a", secs=600)
        self.add("b", secs=300, kind="stopwatch")
        self.add("c", day="2026-12-19", secs=60)
        self.store.save_session("a", "timer", "2026-12-20", "2026-12-20T10:00:00",
                                "2026-12-20T10:25:00", 1500, 1500)  # same id -> updated, not duplicated
        self.assertEqual(self.store.session_count(), 3)
        self.assertEqual(self.store.day_totals(), {"2026-12-20": 1800, "2026-12-19": 60})
        self.assertEqual([s["id"] for s in self.store.sessions("2026-12-20")], ["a", "b"])
        self.assertEqual(self.store.get_meta("schema_version"), "2")
        self.store.set_meta("x", 5)
        self.assertEqual(self.store.get_meta("x"), "5")

    def test_data_survives_reopen(self):
        self.add("a", secs=1234)
        self.store.close()
        self.store = db.Store(self.main)
        self.assertEqual(self.store.day_totals(), {"2026-12-20": 1234})

    def test_import_old_history(self):
        self.store.import_day_totals({"2026-12-18": 100, "2026-12-19": 0, "bad": "x"})
        self.store.import_day_totals({"2026-12-18": 100})  # importing twice changes nothing
        self.assertEqual(self.store.day_totals(), {"2026-12-18": 100})

    # -- backup
    def test_first_sync_creates_copy(self):
        self.add("a")
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "copy")
        self.assertTrue(os.path.exists(self.backup))
        self.assertMirrored()
        # the backup is a single plain file (no -wal / -shm / -journal next to it)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.backup))), [db.DB_NAME])

    def test_sync_fixes_every_kind_of_discrepancy(self):
        for sid in "abc":
            self.add(sid)
        db.sync_backup(self.main, self.drive)
        # backup drifts: a row changed, a row deleted, an extra row, meta changed
        con = sqlite3.connect(self.backup)
        con.execute("UPDATE sessions SET seconds = 1 WHERE id = 'a'")
        con.execute("DELETE FROM sessions WHERE id = 'b'")
        con.execute("INSERT INTO sessions VALUES ('zzz', 'timer', '2026-01-01', 'x', 'y', 99, NULL)")
        con.execute("UPDATE meta SET value = 'old' WHERE key = 'created_at'")
        con.commit()
        con.close()
        # and the main copy moves on too
        self.add("d", secs=42)
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "rows")
        self.assertEqual((r["added"], r["updated"], r["removed"]), (2, 1, 1))  # b,d added; a fixed; zzz removed
        self.assertMirrored()
        r = db.sync_backup(self.main, self.drive)  # nothing left to do
        self.assertEqual((r["added"], r["updated"], r["removed"]), (0, 0, 0))

    def test_damaged_backup_is_rebuilt(self):
        self.add("a")
        db.sync_backup(self.main, self.drive)
        with open(self.backup, "wb") as f:
            f.write(b"this is not a database" * 100)
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "copy")
        self.assertMirrored()
        self.assertTrue(os.path.exists(self.backup + ".damaged"))  # kept, not destroyed

    def test_empty_main_restores_from_backup(self):
        """New PC / reinstall: the empty main copy must not wipe the backup."""
        self.add("a", secs=600)
        self.add("b", day="2026-12-19", secs=300)
        db.sync_backup(self.main, self.drive)
        self.store.close()
        os.remove(self.main)
        for extra in ("-wal", "-shm"):
            if os.path.exists(self.main + extra):
                os.remove(self.main + extra)
        self.store = db.Store(self.main)  # fresh, empty
        self.assertEqual(self.store.session_count(), 0)
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "restored")
        self.assertEqual(self.store.day_totals(), {"2026-12-20": 600, "2026-12-19": 300})
        self.assertMirrored()

    def test_missing_folder_is_an_error_not_a_crash(self):
        self.add("a")
        r = db.sync_backup(self.main, os.path.join(self.tmp, "not here"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["mode"], "error")
        self.assertIn("folder not found", r["error"])

    def test_sync_while_app_is_writing(self):
        """The app keeps writing to the main copy while a backup runs (separate connections)."""
        self.add("a")
        db.sync_backup(self.main, self.drive)
        for i in range(50):
            self.add(f"s{i}", secs=i)
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertMirrored()


    # -- tags
    def test_default_tags_are_added_once(self):
        names = [t["name"] for t in self.store.tags()]
        self.assertEqual(names, ["Quran", "Deep Work", "Research Paper", "Study", "Book"])
        self.store.delete_tag("tag-book")
        self.store.close()
        self.store = db.Store(self.main)  # reopening doesn't bring a deleted default back
        self.assertNotIn("Book", [t["name"] for t in self.store.tags()])
        self.assertEqual(len({t["color"] for t in self.store.tags()}), 4)  # all different colours

    def test_add_rename_move_delete_tags(self):
        s = self.store
        t = s.add_tag("  Arabic   grammar ")
        self.assertEqual(t["name"], "Arabic grammar")
        self.assertEqual(s.add_tag("ARABIC grammar")["id"], t["id"])  # same name: no duplicate
        self.assertIsNone(s.add_tag("   "))
        self.assertEqual(len(s.add_tag("x" * 40)["name"]), db.TAG_MAX_LEN)
        self.assertNotIn(t["color"], [x["color"] for x in s.tags()[:5]])  # a colour not used yet
        self.assertTrue(s.rename_tag(t["id"], "Arabic"))
        self.assertFalse(s.rename_tag(t["id"], "quran"))   # taken by another tag
        self.assertFalse(s.rename_tag(t["id"], " "))
        self.assertTrue(s.rename_tag(t["id"], "arabic"))   # changing only the case is fine
        s.set_tag_color(t["id"], "#c4b5fd")
        self.assertEqual(s.tag(t["id"])["color"], "#c4b5fd")
        s.move_tag(t["id"], -1)
        self.assertEqual([x["name"] for x in s.tags()][4:7], ["arabic", "Book", "x" * db.TAG_MAX_LEN])
        s.move_tag("tag-quran", -1)  # already first: stays
        self.assertEqual(s.tags()[0]["id"], "tag-quran")
        self.add("a")
        s.set_session_tags("a", [t["id"], "tag-quran"])
        s.delete_tag(t["id"])
        self.assertEqual(s.session_tags("a"), ["tag-quran"])
        self.assertEqual(s.session_count(), 1)  # the session itself stays

    def test_session_tags_and_totals_per_tag(self):
        s = self.store
        s.save_session("a", "timer", "2026-12-20", "x", "y", 600, 1500, tags=["tag-quran"])
        s.save_session("b", "timer", "2026-12-20", "x", "y", 300, 1500, tags=["tag-quran", "tag-study"])
        s.save_session("c", "stopwatch", "2026-12-19", "x", "y", 120, None, tags=["tag-study", "tag-study"])
        s.save_session("d", "timer", "2026-12-19", "x", "y", 50, 1500)             # untagged
        s.save_session("a", "timer", "2026-12-20", "x", "z", 900, 1500)            # tags=None: kept
        self.assertEqual(s.session_tags("a"), ["tag-quran"])
        self.assertEqual(s.session_tags("b"), ["tag-quran", "tag-study"])
        self.assertEqual(s.session_tags("c"), ["tag-study"])                     # no duplicate
        self.assertEqual(s.tag_day_totals(), {
            "tag-quran": {"2026-12-20": 1200},
            "tag-study": {"2026-12-20": 300, "2026-12-19": 120},
            None: {"2026-12-19": 50}})
        self.assertEqual(s.tag_seconds("tag-study"), 420)
        self.assertEqual(s.multi_tagged_seconds(), 300)
        s.save_session("a", "timer", "2026-12-20", "x", "z", 900, 1500, tags=[])  # re-tag: none
        self.assertEqual(s.tag_day_totals()[None], {"2026-12-19": 50, "2026-12-20": 900})
        s.delete_tag("tag-study")  # c had only this tag: now untagged
        self.assertEqual(s.tag_day_totals()[None], {"2026-12-19": 170, "2026-12-20": 900})

    def test_sync_mirrors_tags(self):
        self.store.add_tag("Arabic")
        self.store.save_session("a", "timer", "2026-12-20", "x", "y", 600, 1500, tags=["tag-quran"])
        db.sync_backup(self.main, self.drive)
        self.assertMirrored()
        self.store.delete_tag("tag-book")
        self.store.rename_tag("tag-quran", "Quran recitation")
        self.store.set_session_tags("a", ["tag-quran", "tag-study"])
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertMirrored()

    def test_backup_from_before_tags_is_upgraded_not_damaged(self):
        self.add("a")
        os.makedirs(os.path.dirname(self.backup))
        con = sqlite3.connect(self.backup)  # a schema-1 backup, as the previous version made it
        con.executescript("""CREATE TABLE sessions (id TEXT PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL,
            started_at TEXT NOT NULL, ended_at TEXT NOT NULL, seconds REAL NOT NULL, planned REAL);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);""")
        con.execute("INSERT INTO sessions VALUES ('old', 'timer', '2026-01-01', 'x', 'y', 5, NULL)")
        con.commit()
        con.close()
        r = db.sync_backup(self.main, self.drive)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "rows")
        self.assertFalse(os.path.exists(self.backup + ".damaged"))
        self.assertMirrored()

    def test_restore_from_old_backup_keeps_tags(self):
        """Empty main copy (new PC) + a backup from before tags: the sessions come back and
        the main copy keeps its tags."""
        os.makedirs(os.path.dirname(self.backup))
        con = sqlite3.connect(self.backup)
        con.executescript("""CREATE TABLE sessions (id TEXT PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL,
            started_at TEXT NOT NULL, ended_at TEXT NOT NULL, seconds REAL NOT NULL, planned REAL);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);""")
        con.execute("INSERT INTO sessions VALUES ('old', 'timer', '2026-01-01', 'x', 'y', 500, NULL)")
        con.commit()
        con.close()
        r = db.sync_backup(self.main, self.drive)
        self.assertEqual(r["mode"], "restored", r)
        self.assertEqual(self.store.day_totals(), {"2026-01-01": 500})
        self.assertEqual(len(self.store.tags()), 5)
        r = db.sync_backup(self.main, self.drive)  # and from then on the backup follows the main copy
        self.assertEqual(r["mode"], "rows")
        self.assertMirrored()

    def test_restore_brings_back_tags(self):
        self.store.add_tag("Arabic")
        self.store.save_session("a", "timer", "2026-12-20", "x", "y", 600, 1500, tags=["tag-quran"])
        db.sync_backup(self.main, self.drive)
        self.store.close()
        for extra in ("", "-wal", "-shm"):
            if os.path.exists(self.main + extra):
                os.remove(self.main + extra)
        self.store = db.Store(self.main)
        r = db.sync_backup(self.main, self.drive)
        self.assertEqual(r["mode"], "restored")
        self.assertEqual(self.store.session_tags("a"), ["tag-quran"])
        self.assertEqual(len(self.store.tags()), 6)  # the defaults are not duplicated
        self.assertMirrored()


if __name__ == "__main__":
    unittest.main()
