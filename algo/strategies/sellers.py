"""Defined-risk premium sellers (paper / research until capital allows).

IronFlySeller       quiet range days near expiry: sell ATM CE+PE, buy wings.
TrendCreditSpread   trend days: bull put spread (up) / bear call spread (down),
                    short strike one step OTM, i.e. selling on the side the
                    market is moving away from.

Both are blocked by the 'live_buy_only' profile. With ~Rs 35k they would not
fit anyway: a 1-lot NIFTY spread blocked roughly Rs 31k in 2026 examples, and
short options carry an extra 2% ELM on expiry day.
"""
from __future__ import annotations

from datetime import time

from .base import Context, ExitPlan, LegSpec, Strategy, TradeIntent


class IronFlySeller(Strategy):
    name = "iron_fly"
    category = "credit_spread"

    def __init__(self, entry_start: time = time(10, 0), entry_end: time = time(13, 0),
                 regimes: tuple = ("range",), max_dte: int = 1, wing_steps: int = 4,
                 take_profit_frac: float = 0.35, stop_loss_frac: float = 0.5, time_exit: time = time(15, 0)):
        self.entry_start, self.entry_end, self.regimes, self.max_dte = entry_start, entry_end, regimes, max_dte
        self.wing_steps, self.tp, self.sl, self.time_exit = wing_steps, take_profit_frac, stop_loss_frac, time_exit
        self.done = False

    def on_session_start(self, session) -> None:
        self.done = False

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        t = ctx.now.time()
        if self.done or not (self.entry_start <= t < self.entry_end) or ctx.regime not in self.regimes \
                or ctx.dte > self.max_dte:
            return []
        self.done = True
        w = self.wing_steps
        legs = [LegSpec("CE", w, +1), LegSpec("PE", w, +1), LegSpec("CE", 0, -1), LegSpec("PE", 0, -1)]
        plan = ExitPlan("premium", take_profit_frac=self.tp, stop_loss_frac=self.sl, time_exit=self.time_exit)
        return [TradeIntent(self.name, self.category, 0, legs, plan, ctx.now, ctx.bar.close, "range_day",
                            dict(regime=ctx.regime, dte=ctx.dte))]


class TrendCreditSpread(Strategy):
    name = "trend_credit_spread"
    category = "credit_spread"

    def __init__(self, entry_start: time = time(10, 0), entry_end: time = time(13, 30), short_offset: int = 1,
                 width_steps: int = 4, take_profit_frac: float = 0.5, stop_loss_frac: float = 1.0,
                 time_exit: time = time(15, 0), max_dte: int = 4):
        self.entry_start, self.entry_end = entry_start, entry_end
        self.short_offset, self.width = short_offset, width_steps
        self.tp, self.sl, self.time_exit, self.max_dte = take_profit_frac, stop_loss_frac, time_exit, max_dte
        self.done = False

    def on_session_start(self, session) -> None:
        self.done = False

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        t = ctx.now.time()
        if self.done or not (self.entry_start <= t < self.entry_end) or ctx.dte > self.max_dte:
            return []
        if ctx.regime not in ("trend_up", "trend_down"):
            return []
        self.done = True
        d = 1 if ctx.regime == "trend_up" else -1
        right = "PE" if d == 1 else "CE"
        legs = [LegSpec(right, self.short_offset + self.width, +1), LegSpec(right, self.short_offset, -1)]
        plan = ExitPlan("premium", take_profit_frac=self.tp, stop_loss_frac=self.sl, time_exit=self.time_exit)
        return [TradeIntent(self.name, self.category, d, legs, plan, ctx.now, ctx.bar.close, ctx.regime,
                            dict(regime=ctx.regime, dte=ctx.dte))]
