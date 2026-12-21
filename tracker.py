"""Study tracker maths (no UI): LeetCode-style year heatmap of hours studied per day.

Colour levels split 8 hours into four quarters (2 h each); 8 h or more is the max colour:
    0: nothing   1: < 2h   2: 2-4h   3: 4-6h   4: 6-8h   5: 8h or more (max)
"""
import datetime as dt

MAX_HOURS = 8           # 8 h or more = the max colour
STEP_HOURS = MAX_HOURS / 4
ACTIVE_SECONDS = 60     # a day counts as "active" from 1 minute of study
LEVEL_LABELS = ["no study", "under 2h", "2-4h", "4-6h", "6-8h", "8h or more"]


def level(seconds):
    if seconds < ACTIVE_SECONDS:
        return 0
    hours = seconds / 3600
    if hours >= MAX_HOURS:
        return 5
    return 1 + int(hours // STEP_HOURS)  # 0-2h -> 1, 2-4h -> 2, 4-6h -> 3, 6-8h -> 4


def parse_day(key):
    try:
        return dt.date.fromisoformat(key)
    except (TypeError, ValueError):
        return None


def by_date(days):
    """{'YYYY-MM-DD': seconds} -> {date: seconds}, junk keys dropped."""
    out = {}
    for k, v in days.items():
        d = parse_day(k)
        if d and isinstance(v, (int, float)) and v > 0:
            out[d] = out.get(d, 0.0) + float(v)
    return out


def past_year_range(today):
    """Same span LeetCode shows: from this month last year up to today."""
    return dt.date(today.year - 1, today.month, 1), today


def year_range(year):
    return dt.date(year, 1, 1), dt.date(year, 12, 31)


def available_years(days, today):
    years = {d.year for d in by_date(days)} | {today.year}
    return sorted(years, reverse=True)


def row_of(day):
    """Grid row: Sunday at the top (0) ... Saturday at the bottom (6), like LeetCode."""
    return (day.weekday() + 1) % 7


def layout(start, end):
    """Columns of the heatmap, grouped by month (a new column starts every Sunday and at
    every new month, so months are separated like on LeetCode).
    Returns [(year, month, [column, ...]), ...]; a column is a list of dates (top to bottom)."""
    months = []
    d = start
    while d <= end:
        if not months or (d.year, d.month) != months[-1][:2]:
            months.append((d.year, d.month, [[d]]))
        elif row_of(d) == 0:
            months[-1][2].append([d])
        else:
            months[-1][2][-1].append(d)
        d += dt.timedelta(days=1)
    return months


def _streaks(active_dates):
    """Longest run of consecutive dates in a sorted list."""
    best = run = 0
    prev = None
    for d in active_dates:
        run = run + 1 if prev and (d - prev).days == 1 else 1
        best = max(best, run)
        prev = d
    return best


def current_streak(days, today):
    """Consecutive active days ending today (or yesterday, if today has no study yet)."""
    data = by_date(days)
    active = lambda d: data.get(d, 0) >= ACTIVE_SECONDS
    d = today if active(today) else today - dt.timedelta(days=1)
    n = 0
    while active(d):
        n += 1
        d -= dt.timedelta(days=1)
    return n


def summary(days, start, end, today):
    """Numbers for the header of the tracker, for the dates start..end."""
    data = by_date(days)
    in_range = {d: s for d, s in data.items() if start <= d <= end}
    active = sorted(d for d, s in in_range.items() if s >= ACTIVE_SECONDS)
    total = sum(in_range.values())
    best = max(in_range.items(), key=lambda kv: kv[1]) if in_range else None
    return {
        "total_seconds": total,
        "active_days": len(active),
        "max_streak": _streaks(active),
        "current_streak": current_streak(days, today),
        "best_day": best,                                  # (date, seconds) or None
        "average_seconds": total / len(active) if active else 0.0,
    }


def fmt_hm(seconds):
    m = int(max(0, seconds) // 60)
    h, m = divmod(m, 60)
    if h and m:
        return f"{h}h {m:02d}m"
    return f"{h}h" if h else f"{m}m"


# ----------------------------------------------------------------------------- tags
UNTAGGED = "Untagged"


def range_seconds(days, start, end):
    """Total seconds of {'YYYY-MM-DD': seconds} between start and end (inclusive)."""
    return sum(s for d, s in by_date(days).items() if start <= d <= end)


def tag_breakdown(tag_days, tags, start, end, today, total=None):
    """Time per tag for start..end, biggest first, for the tracker's "By tag" bars.

    tag_days: {tag_id: {day: seconds}} with None for untagged time (db.Store.tag_day_totals)
    tags:     [{"id", "name", "color", ...}] (deleted tags in tag_days are ignored)
    total:    all study time in the range (for the share); defaults to tagged + untagged.
    Returns [{"id", "name", "color", "seconds", "last7", "share"}]; untagged comes last.
    A session with several tags counts in full for each, so shares can add up to over 100%."""
    week = (today - dt.timedelta(days=6), today)
    rows = []
    for t in tags:
        days = tag_days.get(t["id"], {})
        secs = range_seconds(days, start, end)
        if secs >= ACTIVE_SECONDS:
            rows.append(dict(id=t["id"], name=t["name"], color=t["color"], seconds=secs,
                             last7=range_seconds(days, *week)))
    rows.sort(key=lambda r: -r["seconds"])
    untagged = tag_days.get(None, {})
    secs = range_seconds(untagged, start, end)
    if secs >= ACTIVE_SECONDS:
        rows.append(dict(id=None, name=UNTAGGED, color=None, seconds=secs,
                         last7=range_seconds(untagged, *week)))
    if total is None:
        total = sum(r["seconds"] for r in rows)
    for r in rows:
        r["share"] = r["seconds"] / total if total > 0 else 0.0
    return rows
