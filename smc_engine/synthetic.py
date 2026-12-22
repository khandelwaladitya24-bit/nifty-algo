"""Synthetic NIFTY-like 1-minute data: a driftless random walk.

Used for tests and for the pipeline demo. A random walk has NO edge by
construction, so it is the perfect lie detector: if any event shows a reliable
forward return on this data, the code is leaking future information.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd


def random_walk_minutes(n_sessions: int = 250, start_price: float = 25000.0,
                        daily_vol: float = 0.0065, overnight_vol: float = 0.004,
                        ticks_per_min: int = 6, seed: int = 7,
                        start_date: date = date(2025, 1, 6),
                        session_start: time = time(9, 15), minutes: int = 375) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days, d = [], start_date
    while len(days) < n_sessions:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)

    # U-shaped intraday volatility (busy open and close, quiet lunch), mean variance = 1
    x = np.linspace(-1, 1, minutes)
    mult = 1 + 1.2 * x ** 2
    mult = mult / np.sqrt(np.mean(mult ** 2))
    tick_sd = daily_vol / np.sqrt(minutes * ticks_per_min)
    sd = np.repeat(mult, ticks_per_min) * tick_sd                      # per tick, one session
    inc = rng.standard_normal((n_sessions, minutes * ticks_per_min)) * sd
    inc[:, 0] += rng.standard_normal(n_sessions) * overnight_vol
    path = start_price * np.exp(np.cumsum(inc.ravel())).reshape(n_sessions * minutes, ticks_per_min)

    prev_close = np.concatenate([[start_price], path[:-1, -1]])
    # each session opens with the overnight gap already applied to its first tick
    first = np.arange(n_sessions) * minutes
    prev_close[first] = path[first, 0]
    o = prev_close
    h = np.maximum(o, path.max(axis=1))
    lo = np.minimum(o, path.min(axis=1))
    c = path[:, -1]

    stamps = [datetime.combine(dd, session_start) + timedelta(minutes=m) for dd in days for m in range(minutes)]
    return pd.DataFrame({"ts": pd.to_datetime(stamps), "open": o.round(2), "high": h.round(2),
                         "low": lo.round(2), "close": c.round(2)})
