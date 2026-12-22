"""Loading 1-minute data and building higher-timeframe bars without look-ahead.

Timestamps convention: a 1-minute bar stamped 09:15 covers 09:15:00-09:15:59
and is usable at 09:16 (its `end`). If your vendor stamps bars by their END
time (first bar of the day = 09:16), pass timestamp_is_end=True.
"""
from __future__ import annotations

from collections import deque
from datetime import date, datetime, time, timedelta
from typing import Iterator

import pandas as pd

from .types import Bar

ONE_MIN = timedelta(minutes=1)


def load_minute_csv(path: str, timestamp_is_end: bool = False,
                    session_start: time = time(9, 15),
                    session_end: time = time(15, 30)) -> pd.DataFrame:
    """Read a 1-minute OHLC CSV into a clean frame with columns ts, open, high, low, close.

    Accepts a 'datetime' / 'timestamp' / 'date' column, or separate 'date' + 'time'.
    """
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    if "date" in df.columns and "time" in df.columns:
        ts = pd.to_datetime(df["date"].astype(str) + " " + df["time"].astype(str))
    else:
        col = next((c for c in ("datetime", "timestamp", "date", "ts") if c in df.columns), None)
        if col is None:
            raise ValueError(f"no datetime column found in {list(df.columns)}")
        ts = pd.to_datetime(df[col])
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    if timestamp_is_end:
        ts = ts - pd.Timedelta(minutes=1)
    out = pd.DataFrame({"ts": ts})
    for c in ("open", "high", "low", "close"):
        out[c] = pd.to_numeric(df[c], errors="coerce")
    out = out.dropna().sort_values("ts").drop_duplicates("ts", keep="last")
    t = out["ts"].dt.time
    out = out[(t >= session_start) & (t < session_end)].reset_index(drop=True)
    # repair occasional vendor glitches where high/low don't bracket open/close
    out["high"] = out[["open", "high", "low", "close"]].max(axis=1)
    out["low"] = out[["open", "high", "low", "close"]].min(axis=1)
    return out


def iter_minute_bars(df: pd.DataFrame) -> Iterator[Bar]:
    ts = df["ts"].dt.to_pydatetime()
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    for i in range(len(df)):
        t = ts[i]
        yield Bar(1, t, t + ONE_MIN, o[i], h[i], l[i], c[i], t.date(), i)


class BarAggregator:
    """Builds session-anchored bars (09:15, 09:30, ...) from 1-minute bars.

    A higher-timeframe bar is emitted the moment its last minute completes,
    with `end` = that moment. If minutes are missing, the unfinished bar is
    emitted when the next bucket starts, stamped with the time we learn of it.
    """

    def __init__(self, tf: int, session_start: time, session_end: time):
        self.tf = tf
        self.session_start = session_start
        self.session_end = session_end
        self._key = None
        self._cur: dict | None = None
        self._bucket_end: datetime | None = None
        self._seq = 0

    def _bucket(self, t: datetime) -> tuple[date, int, datetime, datetime]:
        s0 = datetime.combine(t.date(), self.session_start)
        idx = int((t - s0).total_seconds() // 60) // self.tf
        bstart = s0 + timedelta(minutes=idx * self.tf)
        bend = min(bstart + timedelta(minutes=self.tf), datetime.combine(t.date(), self.session_end))
        return t.date(), idx, bstart, bend

    def _finish(self, available: datetime) -> Bar:
        c = self._cur
        bar = Bar(self.tf, c["start"], available, c["open"], c["high"], c["low"], c["close"],
                  c["session"], self._seq)
        self._seq += 1
        self._cur = None
        self._key = None
        return bar

    def flush(self, available: datetime) -> list[Bar]:
        """Finish a bar left open when its session ended early (its last minutes are missing)."""
        return [self._finish(available)] if self._cur is not None else []

    def update(self, b1: Bar) -> list[Bar]:
        out: list[Bar] = []
        d, idx, bstart, bend = self._bucket(b1.start)
        key = (d, idx)
        if self._cur is not None and key != self._key:
            out.append(self._finish(b1.end))
        if self._cur is None:
            self._key = key
            self._bucket_end = bend
            self._cur = dict(start=bstart, open=b1.open, high=b1.high, low=b1.low,
                             close=b1.close, session=d)
        else:
            c = self._cur
            c["high"] = max(c["high"], b1.high)
            c["low"] = min(c["low"], b1.low)
            c["close"] = b1.close
        if b1.end >= self._bucket_end:
            out.append(self._finish(b1.end))
        return out


class ATR:
    """Wilder ATR on completed bars. Returns a usable value from the first bar (simple mean until warm).

    TR_t   = max(H_t - L_t, |H_t - C_{t-1}|, |L_t - C_{t-1}|)
    ATR_t  = mean(TR_1..TR_t)                       for t <= period
           = (ATR_{t-1} x (period - 1) + TR_t) / period   after that (Wilder smoothing)
    exclude_gap=True: the first bar of each session uses H - L only, so the
    overnight gap does not inflate an intraday ATR. The smoothed value itself
    carries over from the previous session (it is not reset).
    The value after bar t includes bar t, so it is known at bar t's close.
    """

    def __init__(self, period: int = 14, exclude_gap: bool = False):
        self.period = period
        self.exclude_gap = exclude_gap
        self.value: float | None = None
        self._prev_close: float | None = None
        self._prev_session = None
        self._n = 0
        self._sum = 0.0

    def update(self, bar: Bar) -> float:
        new_session = bar.session != self._prev_session
        self._prev_session = bar.session
        if self._prev_close is None or (self.exclude_gap and new_session):
            tr = bar.high - bar.low
        else:
            tr = max(bar.high - bar.low, abs(bar.high - self._prev_close), abs(bar.low - self._prev_close))
        self._prev_close = bar.close
        self._n += 1
        if self._n <= self.period:
            self._sum += tr
            self.value = self._sum / self._n
        else:
            self.value = (self.value * (self.period - 1) + tr) / self.period
        return self.value


class SMA:
    def __init__(self, period: int):
        self.period = period
        self._q: deque[float] = deque()
        self._sum = 0.0
        self.value: float | None = None

    def update(self, x: float) -> float | None:
        self._q.append(x)
        self._sum += x
        if len(self._q) > self.period:
            self._sum -= self._q.popleft()
        self.value = self._sum / self.period if len(self._q) == self.period else None
        return self.value
