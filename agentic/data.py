"""Bars for any instrument, split into sessions, plus causal per-day history features.

`Market` holds every session as numpy arrays (bar START times, IST) and a daily table.
Daily features on row D use only sessions before D (shifted), except today's open,
which is known from the first bar. Strategies must not read today's high/low/close
from the daily table; the prefix-invariance tests check that.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd


def t_(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def data_path(p: str) -> str:
    """Find a data file: here, under $AGENTIC_DATA_ROOT, or in the older project next to v2/."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for root in ("", os.environ.get("AGENTIC_DATA_ROOT", ""), here, os.path.join(here, "..", "..", "nifty-algo")):
        q = os.path.join(root, p) if root else p
        if os.path.exists(q):
            return q
    raise FileNotFoundError(f"{p}: set AGENTIC_DATA_ROOT to the folder that holds data/")


@dataclass
class Instrument:
    raw: dict
    path: str

    @classmethod
    def load(cls, path: str) -> "Instrument":
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        if raw.get("account", {}).get("real_money"):
            raise RuntimeError("this project is paper only: account.real_money must be false")
        return cls(raw, path)

    @property
    def name(self) -> str:
        return self.raw["name"]

    @property
    def session_open(self) -> time:
        return t_(self.raw["session"]["open"])

    @property
    def square_off(self) -> time:
        return t_(self.raw["session"]["square_off"])

    @property
    def last_new_entry(self) -> time:
        return t_(self.raw["session"]["last_new_entry"])

    @property
    def vehicle(self) -> dict:
        return self.raw["vehicle"]

    @property
    def account(self) -> dict:
        return self.raw["account"]


def load_bars(inst: Instrument, path: str | None = None) -> pd.DataFrame:
    """Normalised 1-minute bars: ts (naive IST, bar start), open, high, low, close, volume."""
    src = inst.raw["signal_series"]
    p = data_path(path or src["path"])
    df = pd.read_parquet(p) if p.endswith(".parquet") else pd.read_csv(p)
    ts_col = next(c for c in ("timestamp", "ts", "datetime") if c in df.columns)
    ts = pd.to_datetime(df[ts_col])
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    out = pd.DataFrame({"ts": ts, "open": df["open"].astype(float), "high": df["high"].astype(float),
                        "low": df["low"].astype(float), "close": df["close"].astype(float),
                        "volume": df["volume"].astype(float) if "volume" in df else 0.0})
    return out.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)


@dataclass
class Session:
    day: date
    ts: list            # python datetimes, bar starts
    minute: np.ndarray  # minutes since session open
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray

    def __len__(self):
        return len(self.c)

    def idx_at(self, minute: int) -> int | None:
        """Index of the bar that starts `minute` minutes after the open, if present."""
        k = int(np.searchsorted(self.minute, minute))
        return k if k < len(self.minute) and self.minute[k] == minute else None

    def last_idx_before(self, minute: int) -> int:
        """Index of the last bar starting before `minute` (-1 if none)."""
        return int(np.searchsorted(self.minute, minute)) - 1


class Market:
    """All sessions of one instrument, with a causal daily table."""

    def __init__(self, bars: pd.DataFrame, inst: Instrument, min_bars: int | None = None):
        self.inst = inst
        so = inst.session_open
        close_t = t_(inst.raw["session"]["close"])
        b = bars[(bars.ts.dt.time >= so) & (bars.ts.dt.time < close_t)].copy()
        b["day"] = b.ts.dt.date
        need = min_bars if min_bars is not None else inst.raw["session"].get("min_bars_per_day", 0)
        counts = b.groupby("day").size()
        self.dropped_days = sorted(counts[counts < need].index)
        b = b[b.day.isin(counts[counts >= need].index)]
        self.sessions: list[Session] = []
        open_min = so.hour * 60 + so.minute
        for d, g in b.groupby("day", sort=True):
            m = (g.ts.dt.hour * 60 + g.ts.dt.minute).to_numpy() - open_min
            self.sessions.append(Session(d, list(g.ts.dt.to_pydatetime()), m.astype(int), g.open.to_numpy(),
                                         g.high.to_numpy(), g.low.to_numpy(), g.close.to_numpy()))
        self.days = [s.day for s in self.sessions]
        self.pos = {s.day: i for i, s in enumerate(self.sessions)}
        self.daily = self._daily()

    def _daily(self) -> pd.DataFrame:
        rows = [dict(day=s.day, open=s.o[0], high=s.h.max(), low=s.l.min(), close=s.c[-1]) for s in self.sessions]
        d = pd.DataFrame(rows).set_index("day")
        rng = d.high - d.low
        prev_close = d.close.shift(1)
        tr = pd.concat([rng, (d.high - prev_close).abs(), (d.low - prev_close).abs()], axis=1).max(axis=1)
        f = pd.DataFrame(index=d.index)
        f["open"] = d.open                                    # known at the first bar
        f["prev_close"] = prev_close
        f["prev_high"] = d.high.shift(1)
        f["prev_low"] = d.low.shift(1)
        f["atr14"] = tr.rolling(14).mean().shift(1)
        f["prev_range"] = rng.shift(1)
        f["prev_nr7"] = (rng == rng.rolling(7).min()).shift(1).fillna(False).astype(bool)
        f["prev_nr4"] = (rng == rng.rolling(4).min()).shift(1).fillna(False).astype(bool)
        inside = (d.high <= d.high.shift(1)) & (d.low >= d.low.shift(1))
        f["prev_inside"] = inside.shift(1).fillna(False).astype(bool)
        stretch = np.minimum(d.high - d.open, d.open - d.low)
        f["stretch10"] = stretch.rolling(10).mean().shift(1)
        ret = np.log(d.close / d.close.shift(1))
        rv20 = ret.rolling(20).std() * np.sqrt(250)
        f["rv20"] = rv20.shift(1)
        # tercile of yesterday's 20-day realised vol within the trailing 250 sessions (causal)
        f["rv_pct"] = f.rv20.rolling(250, min_periods=60).apply(
            lambda x: float(np.searchsorted(np.sort(x[:-1]), x[-1]) / max(len(x) - 1, 1)), raw=True)
        f["prev_or_width_med20"] = pd.Series([s.h[:15].max() - s.l[:15].min() for s in self.sessions],
                                             index=d.index).rolling(20).median().shift(1)
        return f

    def history_upto(self, i: int) -> list[Session]:
        return self.sessions[:i]


class OptionChain:
    """1-minute option candles, one parquet per expiry (Hugging Face layout), loaded lazily."""

    def __init__(self, root: str, cache_size: int = 3):
        import glob
        import os
        self.root = root
        self.files = {}
        for f in glob.glob(os.path.join(root, "*.parquet")):
            try:
                self.files[date.fromisoformat(os.path.basename(f)[:10])] = f
            except ValueError:
                continue
        self.expiries = sorted(self.files)
        self._cache: dict = {}
        self._order: list = []
        self.cache_size = cache_size

    def expiry_for(self, day: date, max_days: int, min_days: int = 1) -> date | None:
        """Nearest expiry at least `min_days` after `day` (on an expiry day, buyers use the next one: rulebook r2).
        None when that expiry is more than `max_days` away, which flags a gap in the option data."""
        import bisect
        k = bisect.bisect_left(self.expiries, day + timedelta(days=min_days))
        if k >= len(self.expiries):
            return None
        e = self.expiries[k]
        return e if (e - day).days <= max_days else None

    def _load(self, expiry: date) -> dict:
        if expiry in self._cache:
            return self._cache[expiry]
        df = pd.read_parquet(self.files[expiry], columns=["timestamp", "open", "high", "low", "close",
                                                           "trading_day", "strike", "option_type"])
        ts = pd.to_datetime(df.timestamp)
        if getattr(ts.dt, "tz", None) is not None:
            ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        df["ts"] = ts
        df["day"] = df.ts.dt.date
        by = {k: g.set_index("ts")[["open", "high", "low", "close"]].sort_index()
              for k, g in df.groupby(["day", "strike", "option_type"], sort=False)}
        self._cache[expiry] = by
        self._order.append(expiry)
        while len(self._order) > self.cache_size:
            self._cache.pop(self._order.pop(0), None)
        return by

    def contract_day(self, expiry: date, day: date, strike: int, right: str) -> pd.DataFrame | None:
        if expiry not in self.files:
            return None
        return self._load(expiry).get((day, strike, right))
