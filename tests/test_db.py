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
        self.assertEqual(rows(self.backup), rows(self.main))
        self.assertEqual(rows(self.backup, "meta"), rows(self.main, "meta"))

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
        self.assertEqual(self.store.get_meta("schema_version"), "1")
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


if __name__ == "__main__":
    unittest.main()
