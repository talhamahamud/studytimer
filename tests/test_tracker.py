import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tracker as tr

H = 3600
D = dt.date


class TestLevels(unittest.TestCase):
    def test_quarters_of_eight_hours(self):
        cases = [(0, 0), (30, 0), (60, 1), (1.99 * H, 1), (2 * H, 2), (3.9 * H, 2), (4 * H, 3),
                 (5.99 * H, 3), (6 * H, 4), (7.99 * H, 4), (8 * H, 5), (13 * H, 5)]
        for secs, want in cases:
            self.assertEqual(tr.level(secs), want, secs / H)


class TestLayout(unittest.TestCase):
    def test_rows_sunday_top(self):
        self.assertEqual(tr.row_of(D(2026, 12, 20)), 0)  # a Sunday
        self.assertEqual(tr.row_of(D(2026, 12, 26)), 6)  # a Saturday

    def test_months_are_split_and_every_day_appears_once(self):
        start, end = D(2026, 1, 1), D(2026, 12, 31)
        months = tr.layout(start, end)
        self.assertEqual([m for _y, m, _c in months], list(range(1, 13)))
        days = [d for _y, _m, cols in months for col in cols for d in col]
        self.assertEqual(len(days), 365)
        self.assertEqual(days, sorted(days))
        for y, m, cols in months:
            for col in cols:
                self.assertTrue(all(d.month == m for d in col))  # a column never mixes months
                rows = [tr.row_of(d) for d in col]
                self.assertEqual(rows, sorted(rows))  # top to bottom, no repeats
                self.assertEqual(len(set(rows)), len(rows))
        # Jan 2026 starts on a Thursday and has 5 columns
        self.assertEqual(tr.row_of(months[0][2][0][0]), 4)
        self.assertEqual(len(months[0][2]), 5)

    def test_past_year_range(self):
        start, end = tr.past_year_range(D(2026, 12, 20))
        self.assertEqual((start, end), (D(2025, 12, 1), D(2026, 12, 20)))
        self.assertEqual(len(tr.layout(start, end)), 13)  # Dec .. Dec, like LeetCode
        start, end = tr.past_year_range(D(2028, 2, 29))  # leap day still works
        self.assertEqual(start, D(2027, 2, 1))


class TestSummary(unittest.TestCase):
    def test_numbers(self):
        days = {"2026-12-14": 2 * H, "2026-12-15": 30, "2026-12-16": H, "2026-12-17": 9 * H,
                "2026-12-18": 1800, "2026-12-20": 600, "2025-01-01": 5 * H, "junk": 5}
        today = D(2026, 12, 20)
        s = tr.summary(days, *tr.past_year_range(today), today)
        self.assertEqual(s["active_days"], 5)       # 15th (30 s) does not count
        self.assertEqual(s["max_streak"], 3)        # 16th-18th
        self.assertEqual(s["current_streak"], 1)    # today only (19th empty)
        self.assertEqual(s["best_day"], (D(2026, 12, 17), 9 * H))
        self.assertAlmostEqual(s["total_seconds"], 2 * H + 30 + H + 9 * H + 1800 + 600)
        self.assertNotIn(D(2025, 1, 1), [s["best_day"][0]])  # outside the range
        y = tr.summary(days, *tr.year_range(2025), today)
        self.assertEqual(y["active_days"], 1)
        self.assertEqual(tr.summary({}, *tr.year_range(2026), today)["best_day"], None)

    def test_current_streak_counts_from_yesterday_when_today_is_empty(self):
        today = D(2026, 12, 20)
        days = {"2026-12-17": H, "2026-12-18": H, "2026-12-19": H}
        self.assertEqual(tr.current_streak(days, today), 3)
        days["2026-12-20"] = H
        self.assertEqual(tr.current_streak(days, today), 4)
        self.assertEqual(tr.current_streak({"2026-12-17": H}, today), 0)

    def test_years_and_format(self):
        self.assertEqual(tr.available_years({"2024-05-01": H, "2026-01-01": H}, D(2026, 12, 20)), [2026, 2024])
        self.assertEqual(tr.fmt_hm(0), "0m")
        self.assertEqual(tr.fmt_hm(45 * 60), "45m")
        self.assertEqual(tr.fmt_hm(2 * H), "2h")
        self.assertEqual(tr.fmt_hm(2 * H + 5 * 60), "2h 05m")


class TestTagBreakdown(unittest.TestCase):
    TAGS = [dict(id="q", name="Quran", color="#1"), dict(id="d", name="Deep Work", color="#2"),
            dict(id="b", name="Book", color="#3")]

    def test_sorted_with_untagged_last_and_shares(self):
        today = D(2026, 12, 20)
        tag_days = {"q": {"2026-12-20": 1 * H, "2026-12-01": 2 * H, "2025-01-01": 9 * H},
                    "d": {"2026-12-19": 4 * H},
                    "b": {"2026-12-18": 30},             # under a minute: not listed
                    "gone": {"2026-12-20": 5 * H},       # a deleted tag: ignored
                    None: {"2026-12-10": 1 * H}}
        start, end = tr.past_year_range(today)
        rows = tr.tag_breakdown(tag_days, self.TAGS, start, end, today, total=7 * H)
        self.assertEqual([r["name"] for r in rows], ["Deep Work", "Quran", tr.UNTAGGED])
        self.assertEqual([r["seconds"] for r in rows], [4 * H, 3 * H, 1 * H])
        self.assertEqual([r["last7"] for r in rows], [4 * H, 1 * H, 0])
        self.assertAlmostEqual(rows[0]["share"], 4 / 7)
        self.assertIsNone(rows[2]["id"])
        # a calendar year only counts that year
        rows = tr.tag_breakdown(tag_days, self.TAGS, *tr.year_range(2025), today)
        self.assertEqual([(r["name"], r["seconds"], r["share"]) for r in rows], [("Quran", 9 * H, 1.0)])

    def test_overlapping_tags_and_empty(self):
        today = D(2026, 12, 20)
        both = {"2026-12-20": 2 * H}
        rows = tr.tag_breakdown({"q": both, "d": both}, self.TAGS, *tr.past_year_range(today), today,
                                total=2 * H)
        self.assertEqual([r["share"] for r in rows], [1.0, 1.0])  # one session with 2 tags counts for both
        self.assertEqual(tr.tag_breakdown({}, self.TAGS, *tr.past_year_range(today), today), [])
        self.assertEqual(tr.range_seconds({"2026-12-20": 5, "bad": 3}, today, today), 5)


if __name__ == "__main__":
    unittest.main()
