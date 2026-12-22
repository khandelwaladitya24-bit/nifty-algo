"""Historical option prices for the stage-2 backtest.

Input: 1-minute option candles (most retail vendors and the Hugging Face dataset).
Columns, case-insensitive, any of these names:
    time    : ts | timestamp | datetime            (bar START, IST; tz-aware is converted)
    expiry  : expiry | expiry_date
    strike  : strike | strike_price
    right   : right | option_type | type           (CE / PE, or CALL / PUT, or C / P)
    prices  : open, high, low, close   (+ optional volume, oi / open_interest)
Files: one CSV/parquet, or a directory of them (searched recursively).
Parquet needs `pip install pyarrow`.

Candles carry trades, not quotes, so bid/ask is MODELLED around the candle:
    mid = close, half-spread = spread_mult x max(min_spread, rel_spread x mid) / 2
Calibrate rel_spread/min_spread from your own recorded live quotes (dataset D3)
before the research report, and keep the spread stress tests.

GRANULARITY: candles are 1-minute snapshots, so the rulebook's 2-second repricing and
15-second timeout cannot be replayed from them. `granularity_sec` reports what the
data is; the research runner then uses the conservative minute fill model and says
so on every report. Sub-minute testing needs recorded quotes (recorder.py).

EXPIRIES: the day's expiries are the ones present in the data (one file per expiry,
or the expiry column), never a weekday rule. `contract_listing()` exposes them to the
engine as a contract master ("traded contracts").

A quote is stamped at the end of the candle it came from. The risk guard refuses
entries on a quote older than `max_quote_age_sec`, so a strike that did not
trade in the decision minute is skipped (missing = no trade). Exits may use a
candle up to `exit_max_age_min` old, because an exit must happen.
"""
from __future__ import annotations

import glob
import math
import os
from datetime import datetime, timedelta

import pandas as pd

from .config import AlgoConfig
from .instruments import OptionContract
from .market import Quote
from .quotes import QuoteSource

_ALIASES = {
    "ts": ("ts", "timestamp", "datetime", "date_time", "time"),
    "expiry": ("expiry", "expiry_date", "expirydate"),
    "strike": ("strike", "strike_price", "strikeprice"),
    "right": ("right", "option_type", "type", "optiontype", "opt_type"),
}


_MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
                                        "OCT", "NOV", "DEC"], 1)}


def _expiry_from_name(name: str):
    import re
    from datetime import date as _d
    m = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", name)
    if m:
        try:
            return _d(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"(\d{2})([A-Za-z]{3})(\d{2})", name)
    if m and m.group(2).upper() in _MONTHS:
        return _d(2000 + int(m.group(3)), _MONTHS[m.group(2).upper()], int(m.group(1)))
    return None


def _read_any(path: str) -> pd.DataFrame:
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "**", "*.csv"), recursive=True) +
                       glob.glob(os.path.join(path, "**", "*.parquet"), recursive=True))
        if not files:
            raise FileNotFoundError(f"no csv/parquet files under {path}")
        return pd.concat([_read_any(f) for f in files], ignore_index=True)
    if path.endswith(".parquet"):
        return pd.read_parquet(path)
    return pd.read_csv(path)


def normalise_option_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [c.strip().lower() for c in df.columns]
    for std, names in _ALIASES.items():
        if std not in df.columns:
            hit = next((n for n in names if n in df.columns), None)
            if hit is None:
                raise ValueError(f"option data needs a '{std}' column; have {list(df.columns)}")
            df = df.rename(columns={hit: std})
    ts = pd.to_datetime(df["ts"])
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    r = df["right"].astype(str).str.upper().str.strip()
    r = r.replace({"CALL": "CE", "C": "CE", "PUT": "PE", "P": "PE"})
    out = pd.DataFrame({
        "ts": ts, "expiry": pd.to_datetime(df["expiry"]).dt.date, "strike": pd.to_numeric(df["strike"]).round().astype(int),
        "right": r, "open": pd.to_numeric(df["open"]), "high": pd.to_numeric(df["high"]),
        "low": pd.to_numeric(df["low"]), "close": pd.to_numeric(df["close"])})
    return out.dropna().drop_duplicates(["ts", "expiry", "strike", "right"], keep="last")


class HistoricalOptionQuotes(QuoteSource):
    """Loads one session at a time, so years of option candles never sit in memory at once.

    Two ways in:
      frame        : a DataFrame of candles (fine for months of data, tests, demos)
      from_path()  : a file, or a directory with ONE FILE PER EXPIRY whose name contains the
                     expiry date (2025-05-08, 20250508, 08MAY25 ...) -- only the expiries a
                     session can trade are read. Other directory layouts are read whole.
    """

    def __init__(self, cfg: AlgoConfig, frame: pd.DataFrame | None = None,
                 expiry_files: dict | None = None, exit_max_age_min: int = 5):
        self.cfg = cfg
        self.exit_max_age = exit_max_age_min
        self.minute: datetime | None = None
        self.now: datetime | None = None
        self._files = expiry_files or {}
        self._by_day: dict = {}
        self._exp_cache: dict = {}
        if frame is not None:
            f = normalise_option_frame(frame)
            self._by_day = {d: g for d, g in f.groupby(f.ts.dt.date)}
        self._day = None
        self._bars: dict[OptionContract, dict[datetime, tuple]] = {}
        self.granularity_sec: float | None = None

    @classmethod
    def from_path(cls, cfg: AlgoConfig, path: str, **kw) -> "HistoricalOptionQuotes":
        if os.path.isdir(path):
            files = sorted(glob.glob(os.path.join(path, "**", "*.csv"), recursive=True) +
                           glob.glob(os.path.join(path, "**", "*.parquet"), recursive=True))
            by_exp = {}
            for f in files:
                e = _expiry_from_name(os.path.basename(f))
                if e is None:
                    by_exp = None
                    break
                by_exp.setdefault(e, []).append(f)
            if by_exp:
                return cls(cfg, expiry_files=by_exp, **kw)
        return cls(cfg, _read_any(path), **kw)

    # -- loading ----------------------------------------------------------------------
    def _load_expiry(self, exp) -> pd.DataFrame | None:
        if exp in self._exp_cache:
            return self._exp_cache[exp]
        paths = self._files.get(exp)
        if not paths:
            return None
        f = normalise_option_frame(pd.concat([_read_any(p) for p in paths], ignore_index=True))
        if len(self._exp_cache) >= 3:
            self._exp_cache.pop(next(iter(self._exp_cache)))
        self._exp_cache[exp] = f
        return f

    def _load_day(self, day) -> None:
        self._day, self._bars = day, {}
        if self._files:
            listed = sorted(e for e in self._files if e >= day)[:2]     # the two nearest expiries on file
            parts = []
            for e in listed:
                f = self._load_expiry(e)
                if f is not None:
                    parts.append(f[f.ts.dt.date == day])
            g = pd.concat(parts) if parts else None
        else:
            g = self._by_day.get(day)
        if g is None or g.empty:
            return
        for (exp, k, right), h in g.groupby(["expiry", "strike", "right"]):
            c = OptionContract(exp, int(k), right, self.cfg.underlying)
            self._bars[c] = {t: (o, hi, lo, cl) for t, o, hi, lo, cl in
                             zip(h["ts"].dt.to_pydatetime(), h["open"], h["high"], h["low"], h["close"])}
        if self.granularity_sec is None:
            diffs = g.sort_values("ts").groupby(["expiry", "strike", "right"])["ts"].diff().dropna()
            if len(diffs):
                self.granularity_sec = float(diffs.dt.total_seconds().median())

    def contract_listing(self):
        """Contract master view: on each date, the expiries/strikes that traded in this data."""
        from .contracts import TradedContracts

        def provider(day):
            if day != self._day:
                self._load_day(day)
            out: dict = {}
            for c in self._bars:
                out.setdefault(c.expiry, set()).add(c.strike)
            return {e: sorted(k) for e, k in out.items()}
        return TradedContracts(provider, "traded contracts in the historical option data")

    def contracts(self) -> list[OptionContract]:
        return list(self._bars)

    # -- QuoteSource ------------------------------------------------------------
    def update(self, bar, vix=None) -> None:
        if bar.session != self._day:
            self._load_day(bar.session)
        self.minute, self.now = bar.start, bar.end

    def _find(self, c: OptionContract, max_age_min: int):
        series = self._bars.get(c)
        if series is None or self.minute is None:
            return None, None
        for k in range(max_age_min + 1):
            t = self.minute - timedelta(minutes=k)
            b = series.get(t)
            if b is not None:
                return b, t
        return None, None

    def _half(self, px: float) -> float:
        c = self.cfg
        return c.spread_mult * max(c.sim_min_spread, c.sim_rel_spread * px) / 2

    def _quote(self, c: OptionContract, px: float, ts: datetime) -> Quote:
        tick, half = self.cfg.tick, self._half(px)
        bid = max(tick, math.floor((px - half) / tick + 1e-9) * tick)
        ask = max(bid + tick, math.ceil((px + half) / tick - 1e-9) * tick)
        return Quote(c, round(bid, 2), round(ask, 2), ts)

    def quote(self, contract: OptionContract) -> Quote | None:
        b, t = self._find(contract, self.exit_max_age)
        if b is None:
            return None
        return self._quote(contract, b[3], t + timedelta(minutes=1))

    def bar_extremes(self, contract: OptionContract, bar) -> dict | None:
        b = self._bars.get(contract, {}).get(bar.start)
        if b is None:
            return None
        o, h, l, _ = b
        end = bar.end
        return dict(open=self._quote(contract, o, end), min_ask=self._quote(contract, l, end).ask,
                    max_bid=self._quote(contract, h, end).bid)

    def trigger_price(self, contract: OptionContract, side: int, kind: str) -> float | None:
        """Conservative exit price for a spot-triggered exit in this minute.
        Selling (closing a long): a stop gets the minute's LOW bid, a target its CLOSE bid."""
        b, t = self._find(contract, self.exit_max_age)
        if b is None:
            return None
        o, h, l, c = b
        if side < 0:
            px = l if kind == "stop" else c
            return self._quote(contract, px, t).bid
        px = h if kind == "stop" else c
        return self._quote(contract, px, t).ask
