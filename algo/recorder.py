"""Record live quotes, and replay them at sub-minute resolution.

Historical 1-minute option candles cannot test the rulebook's order logic (reprice
every 2 s, give up after 15 s). Recorded quotes can. Run the recorder alongside
paper trading from day one; after a few weeks the same orders can be replayed
second by second through exactly the code that runs live.

  QuoteRecorder      appends every spot tick and option quote to daily CSV files
                     (record/spot_YYYY-MM-DD.csv, record/quotes_YYYY-MM-DD.csv)
  RecordedQuotes     a QuoteSource over those files: the latest quote at or before `now`
  replay_recorded()  drives the engine the way LiveRunner does -- ticks -> minute bars,
                     a 1-second timer for the OMS, paper fills against the recorded quotes
"""
from __future__ import annotations

import csv
import glob
import os
from bisect import bisect_right
from datetime import date, datetime, timedelta

import pandas as pd

from .instruments import OptionContract
from .market import Quote
from .quotes import QuoteSource

QUOTE_COLS = ["ts", "expiry", "strike", "right", "bid", "ask", "bid_qty", "ask_qty"]


class QuoteRecorder:
    def __init__(self, out_dir: str = "record", flush_every: int = 200):
        self.dir = out_dir
        os.makedirs(out_dir, exist_ok=True)
        self.flush_every = flush_every
        self._files: dict[tuple[str, date], tuple] = {}
        self._n = 0

    def _writer(self, kind: str, d: date, header: list[str]):
        key = (kind, d)
        if key not in self._files:
            path = os.path.join(self.dir, f"{kind}_{d.isoformat()}.csv")
            new = not os.path.exists(path)
            fh = open(path, "a", newline="")
            w = csv.writer(fh)
            if new:
                w.writerow(header)
            self._files[key] = (fh, w)
        return self._files[key][1]

    def on_spot(self, ts: datetime, px: float) -> None:
        self._writer("spot", ts.date(), ["ts", "price"]).writerow([ts.isoformat(), px])
        self._tick()

    def on_quote(self, q: Quote, bid_qty: int | None = None, ask_qty: int | None = None) -> None:
        c = q.contract
        self._writer("quotes", q.ts.date(), QUOTE_COLS).writerow(
            [q.ts.isoformat(), c.expiry.isoformat(), c.strike, c.right, q.bid, q.ask, bid_qty, ask_qty])
        self._tick()

    def _tick(self) -> None:
        self._n += 1
        if self._n % self.flush_every == 0:
            self.flush()

    def flush(self) -> None:
        for fh, _ in self._files.values():
            fh.flush()

    def close(self) -> None:
        for fh, _ in self._files.values():
            fh.close()
        self._files.clear()


def load_recorded(dir_: str, day: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    sp = pd.read_csv(os.path.join(dir_, f"spot_{day.isoformat()}.csv"), parse_dates=["ts"])
    qf = pd.read_csv(os.path.join(dir_, f"quotes_{day.isoformat()}.csv"), parse_dates=["ts"])
    return sp.sort_values("ts"), qf.sort_values("ts")


def recorded_days(dir_: str) -> list[date]:
    return sorted(date.fromisoformat(os.path.basename(p)[6:16]) for p in glob.glob(os.path.join(dir_, "spot_*.csv")))


class RecordedQuotes(QuoteSource):
    """Latest recorded quote per contract at or before `now`; older than max_age_sec = missing."""

    def __init__(self, quotes: pd.DataFrame, underlying: str = "NIFTY", max_age_sec: float = 15.0):
        self.max_age = max_age_sec
        self.now: datetime | None = None
        self._ts: dict[OptionContract, list[datetime]] = {}
        self._q: dict[OptionContract, list[tuple[float, float]]] = {}
        for (e, k, r), g in quotes.groupby(["expiry", "strike", "right"]):
            c = OptionContract(pd.to_datetime(e).date(), int(k), str(r), underlying)
            self._ts[c] = list(g.ts.dt.to_pydatetime())
            self._q[c] = list(zip(g.bid.astype(float), g.ask.astype(float)))

    def set_time(self, now: datetime) -> None:
        self.now = now

    def update(self, bar, vix=None) -> None:
        self.now = bar.end

    def quote(self, contract: OptionContract) -> Quote | None:
        ts = self._ts.get(contract)
        if not ts or self.now is None:
            return None
        i = bisect_right(ts, self.now) - 1
        if i < 0 or (self.now - ts[i]).total_seconds() > self.max_age:
            return None
        b, a = self._q[contract][i]
        return Quote(contract, b, a, ts[i])

    def listing(self, day: date) -> dict:
        out: dict = {}
        for c in self._ts:
            out.setdefault(c.expiry, set()).add(c.strike)
        return {e: sorted(k) for e, k in out.items() if e >= day}

    def contract_listing(self):
        from .contracts import TradedContracts
        return TradedContracts(self.listing, "contracts in the recorded quotes")


def replay_recorded(engine, spot_ticks: pd.DataFrame, quotes: RecordedQuotes, step_sec: float = 1.0) -> None:
    """Second-by-second replay through the live code path (OMS time-based: 2 s reprices, 15 s timeout).
    The engine's broker must be a PaperBroker over `quotes` with fill_model='touch'."""
    from .live import MinuteBarBuilder
    e = engine
    e.oms.time_based = True
    builder = MinuteBarBuilder(e.cfg.session_start, e.cfg.session_end)
    ticks = list(zip(spot_ticks.ts.dt.to_pydatetime(), spot_ticks.price.astype(float)))
    if not ticks:
        return
    t, end = ticks[0][0].replace(microsecond=0), ticks[-1][0] + timedelta(minutes=1)
    i, wall0 = 0, ticks[0][0]
    while t <= end:
        while i < len(ticks) and ticks[i][0] <= t:
            ts, px = ticks[i]
            quotes.set_time(ts)
            e.check_pending_entries(px)
            bar = builder.on_tick(ts, px)
            if bar:
                e.on_spot_bar(bar)
            i += 1
        quotes.set_time(t)
        bar = builder.close_if_due(t)
        if bar:
            e.on_spot_bar(bar)
        for o in list(getattr(e.broker, "resting", {}).values()):
            q = quotes.quote(o.contract)
            if q is not None:
                e.broker.on_quote(q)
        e.on_timer(t, (t - wall0).total_seconds())
        t += timedelta(seconds=step_sec)
    e.flatten_all("end_of_data")
    e.bus.dispatch()
