"""Opening-range breakout buyer for trend days.

Long : 1-min close above the 09:15-09:30 high + buffer and above the average price.
Short: mirror. One trade per direction per day, 09:30-11:30, skipped on 'chop'.
Stop : opening-range midpoint (skip if that is < 10 or > 45 points away).
Exit : 2R on spot, then breakeven + trail at the average price; time exit 14:30
       (long options bleed theta in the afternoon).
"""
from __future__ import annotations

from datetime import time

from .base import Context, ExitPlan, LegSpec, Strategy, TradeIntent, UpdateStop


class ORBBuyer(Strategy):
    name = "orb_buyer"
    category = "long_premium"

    def __init__(self, entry_start: time = time(9, 30), entry_end: time = time(11, 30), buffer: float = 5.0,
                 min_stop: float = 10.0, max_stop: float = 45.0, target_r: float = 2.0,
                 time_exit: time = time(14, 30), skip_regimes: tuple = ("chop",),
                 use_debit_spread: bool = False, spread_width_steps: int = 4):
        self.entry_start, self.entry_end, self.buffer = entry_start, entry_end, buffer
        self.min_stop, self.max_stop, self.target_r = min_stop, max_stop, target_r
        self.time_exit, self.skip_regimes = time_exit, skip_regimes
        self.use_debit_spread, self.spread_width_steps = use_debit_spread, spread_width_steps
        self.done: set[int] = set()

    def on_session_start(self, session) -> None:
        self.done = set()

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        s, t = ctx.state, ctx.now.time()
        if not s.or_done or not (self.entry_start <= t < self.entry_end) or ctx.regime in self.skip_regimes:
            return []
        c, mid = ctx.bar.close, (s.or_high + s.or_low) / 2
        out = []
        for d in (1, -1):
            if d in self.done:
                continue
            fired = (c > s.or_high + self.buffer and c > s.avg_price) if d == 1 else \
                    (c < s.or_low - self.buffer and c < s.avg_price)
            if not fired:
                continue
            self.done.add(d)                      # one shot per direction, taken or not
            risk = (c - mid) * d
            if not (self.min_stop <= risk <= self.max_stop):
                continue
            right = "CE" if d == 1 else "PE"
            legs, cat = [LegSpec(right, 0, +1)], "long_premium"
            if self.use_debit_spread:
                legs.append(LegSpec(right, self.spread_width_steps, -1))
                cat = "debit_spread"
            plan = ExitPlan("spot", spot_stop=mid, spot_target=c + d * self.target_r * risk, trail=True,
                            time_exit=self.time_exit)
            out.append(TradeIntent(self.name, cat, d, legs, plan, ctx.now, c, "or_breakout",
                                   dict(or_high=s.or_high, or_low=s.or_low, regime=ctx.regime)))
        return out

    def manage(self, trade, ctx: Context) -> list:
        if not trade.trailing:
            return []
        d, lvl = trade.direction, ctx.state.avg_price
        if (lvl - trade.stop) * d > 0 and (ctx.bar.close - lvl) * d > 0:
            return [UpdateStop(trade.id, lvl, "trail_avg_price")]
        return []
