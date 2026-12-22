"""Data-quality report for 1-minute NIFTY spot data (run before any research)."""
from __future__ import annotations

from datetime import time

import pandas as pd


def quality_report(raw: pd.DataFrame, clean: pd.DataFrame, session_start: time = time(9, 15),
                   session_end: time = time(15, 30)) -> dict:
    """raw = the file as read (for duplicate counts); clean = after load_minute_csv."""
    full = int((pd.Timestamp.combine(pd.Timestamp("2000-01-01"), session_end) -
                pd.Timestamp.combine(pd.Timestamp("2000-01-01"), session_start)).total_seconds() // 60)
    per = clean.groupby(clean.ts.dt.date)
    counts = per.size()
    gaps = per.ts.apply(lambda s: s.diff().dt.total_seconds().div(60).max())
    first = per.ts.min().dt.time
    last = per.ts.max().dt.time
    short = counts[counts < full]
    rep = dict(
        sessions=int(len(counts)), first_day=str(counts.index.min()), last_day=str(counts.index.max()),
        expected_minutes_per_session=full, sessions_complete=int((counts == full).sum()),
        sessions_short=int(len(short)), worst_session_minutes=int(counts.min()),
        duplicate_rows_in_file=int(len(raw) - len(raw.drop_duplicates())) if raw is not None else None,
        max_gap_minutes=float(gaps.max()), sessions_with_gap_over_2min=int((gaps > 2).sum()),
        late_starts=int((first > session_start).sum()), early_ends=int((last < time(15, 29)).sum()),
    )
    rep["short_sessions"] = {str(d): int(n) for d, n in short.items()}
    have = set(counts.index)
    wk = pd.bdate_range(counts.index.min(), counts.index.max()).date
    rep["weekdays_without_data"] = [str(d) for d in wk if d not in have]
    rep["n_weekdays_without_data"] = len(rep["weekdays_without_data"])
    return rep


def write_quality_report(rep: dict, path: str) -> None:
    lines = ["# Data quality report\n", "| check | value |", "|---|---|"]
    for k, v in rep.items():
        if k not in ("short_sessions", "weekdays_without_data"):
            lines.append(f"| {k} | {v} |")
    lines.append("\n## Short sessions (half days, outages, missing data)\n")
    lines += [f"- {d}: {n} minutes" for d, n in list(rep["short_sessions"].items())[:200]] or ["- none"]
    lines.append("\n## Weekdays with no data\n")
    lines.append("Exchange holidays or gaps in your file. Check each against the NSE holiday circular; copy the "
                 "real holidays into config/nse_holidays.csv and find the missing data for the rest.\n")
    lines += [f"- {d}" for d in rep.get("weekdays_without_data", [])[:400]] or ["- none"]
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
