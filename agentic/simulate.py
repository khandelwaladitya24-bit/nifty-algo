"""Relive one recent session on a fast virtual clock. PAPER MONEY ONLY.

    python -m agentic.simulate                          # the last finished session, as fast as possible
    python -m agentic.simulate 2026-12-24 --minutes 3   # the whole day in about 3 minutes

The real desk runs, but its clock and prices come from `Tape`, which hands out only candles that had
closed at the virtual time. The rest of the day is not passed to the agent. Models learn from earlier
days only. The desk's own accounts are not touched: the simulation keeps its books in its own folder.
"""
from __future__ import annotations

import argparse
import os
import time as _time
from datetime import date, datetime, timedelta

import pandas as pd

from .audit import verify
from .desk import CLOSE, OPEN, Desk
from .options import OPTIONS_ACCOUNT
from .trader import fetch_recent
from .views import fetch_overnight
from .world import charts, fetch_history, snapshot_at

SIDE = {(False, 1): "long", (False, -1): "short", (True, 1): "holds a call", (True, -1): "holds a put"}


class Tape:
    def __init__(self, bars: pd.DataFrame, day: date):
        self._bars, self.day = bars[bars.ts.dt.date <= day].reset_index(drop=True), day

    def before(self) -> pd.DataFrame:
        return self._bars[self._bars.ts.dt.date < self.day]

    def at(self, now: datetime) -> pd.DataFrame:
        """Candles closed by `now` (a candle is stamped with its start)."""
        return self._bars[self._bars.ts + pd.Timedelta(minutes=1) <= now]


def simulate(day: date | None = None, minutes: float = 0.0, home: str | None = None) -> Desk:
    bars = fetch_recent()
    size = bars.groupby(bars.ts.dt.date).size()
    done = [d for d, n in size.items() if n >= 300 and datetime.combine(d, CLOSE) < bars.ts.iloc[-1] + timedelta(minutes=5)]
    day = day or done[-1]
    if day not in done:
        raise SystemExit(f"no complete session for {day}; available: {done[0]} to {done[-1]}")
    tape, prev = Tape(bars, day), done[done.index(day) - 1]
    overnight, table, world = fetch_overnight(), fetch_history(), charts()
    desk = Desk(home or os.path.join("research", "simulations", f"{day}_{datetime.now():%H%M%S}"), kill="")
    desk.state["last_done"] = str(prev)
    desk.learn_nights(table[table.index < day], tape.before())
    print(f"Simulating {day:%A %d %B %Y}. Paper money, all accounts start flat. Virtual clock:\n")
    now, end = datetime.combine(day, OPEN) - timedelta(minutes=15), datetime.combine(day, CLOSE)
    pause = minutes * 60 / 390
    while now <= end:
        t0 = _time.monotonic()
        if now.minute % 10 == 0:
            desk.look_around(now, prev, day, snapshot_at(world, now, prev), [], table)
        seen = tape.at(now)
        if (seen.ts.dt.date == day).any():
            assert seen.ts.iloc[-1] + timedelta(minutes=1) <= now
            desk.trade(day, seen, overnight, now, final=now == end)
            if now.minute % 30 == 0 and now < end:
                pos = "; ".join(f"{n}: " + (f"{SIDE[n == OPTIONS_ACCOUNT, r['open']['direction']]} Rs {r['open']['mark']:+,.0f}" if r["open"] else "no trade")
                                + (f", closed Rs {sum(t['net_pnl'] for t in r['trades']):+,.0f}" if r["trades"] else "") for n, r in desk.last.items())
                print(f"{now:%d %b %H:%M}  -----  NIFTY {seen.close.iloc[-1]:,.1f}  |  {pos}", flush=True)
        now += timedelta(minutes=1)
        _time.sleep(max(0.0, pause - (_time.monotonic() - t0)))
    desk.audit.close()
    today = tape.at(end)
    today = today[today.ts.dt.date == day]
    o, c = today.open.iloc[0], today.close.iloc[-1]
    print(f"\nWhat the day turned out to be: open {o:,.1f}, high {today.high.max():,.1f} at {today.ts[today.high.idxmax()]:%H:%M}, "
          f"low {today.low.min():,.1f} at {today.ts[today.low.idxmin()]:%H:%M}, close {c:,.1f} ({c - o:+,.1f} from the open)")
    for n, a in desk.state["accounts"].items():
        print(f"{n}: {len(a['trades'])} closed trades, Rs {sum(t['net_pnl'] for t in a['trades']):+,.0f}"
              + (f"; one trade still open overnight, worth Rs {desk.last[n]['open']['mark']:+,.0f} at the close" if a["carried"] else ""))
    print(f"record of every decision: {desk.audit.path} (seal intact: {verify(desk.audit.path)[0]})")
    return desk


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agentic.simulate")
    ap.add_argument("day", nargs="?", type=date.fromisoformat)
    ap.add_argument("--minutes", type=float, default=0.0, help="how long the whole day should take; 0 = as fast as possible")
    a = ap.parse_args(argv)
    simulate(a.day, a.minutes)


if __name__ == "__main__":
    main()
