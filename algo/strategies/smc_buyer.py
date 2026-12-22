"""Your SMC playbook as a tradable strategy: buys ATM options on playbook signals.

Entry   : every `signal` from smc_engine (6-step pipeline, all go/no-go gates).
Option  : ATM CE for longs, ATM PE for shorts (optionally a debit spread).
Exits   : spot stop = playbook stop; target = 2R on spot (exit rule 1);
          after the target: breakeven + trail behind confirmed 5M swings (rule 2/3);
          fib setups also exit if the 15M grid flips past 0.786 (hard invalidation).
"""
from __future__ import annotations

from datetime import time

from smc_engine.config import SMCConfig
from smc_engine.playbook import SMCEngine

from .base import Context, ExitPlan, ExitTrade, LegSpec, Strategy, TradeIntent, UpdateStop


class SMCBuyer(Strategy):
    name = "smc_buyer"
    category = "long_premium"

    def __init__(self, smc_cfg: SMCConfig | None = None, target_r: float = 2.0,
                 time_exit: time = time(15, 0), use_debit_spread: bool = False, spread_width_steps: int = 4):
        self.engine = SMCEngine(smc_cfg or SMCConfig())
        self.target_r = target_r
        self.time_exit = time_exit
        self.use_debit_spread = use_debit_spread
        self.spread_width_steps = spread_width_steps
        self.last_events: list = []

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        self.last_events = self.engine.on_minute(ctx.bar)
        out = []
        for e in self.last_events:
            if e.kind != "signal":
                continue
            d, m = e.direction, e.meta
            right = "CE" if d == 1 else "PE"
            legs = [LegSpec(right, 0, +1)]
            cat = "long_premium"
            if self.use_debit_spread:
                legs.append(LegSpec(right, self.spread_width_steps, -1))
                cat = "debit_spread"
            plan = ExitPlan("spot", spot_stop=m["stop"], spot_target=m["entry"] + d * self.target_r * m["risk"],
                            trail=True, time_exit=self.time_exit)
            g = self.engine.fib
            out.append(TradeIntent(self.name, cat, d, legs, plan, ctx.now, ctx.bar.close, m["setup"],
                                   dict(setup=m["setup"], smc_entry=m["entry"], smc_risk=m["risk"],
                                        grid_id=g.grid_id, rr_obstacle=m["rr"], obstacle=m["obstacle_kind"])))
        return out

    def manage(self, trade, ctx: Context) -> list:
        d = trade.direction
        if trade.intent.meta.get("setup") == "fib_pullback":
            g = self.engine.fib
            if g.grid_id != trade.intent.meta["grid_id"] and g.direction == -d:
                return [ExitTrade(trade.id, "fib_0.786_invalidation", urgent=True)]
        if trade.trailing:
            swings = self.engine.swings[5].lows if d == 1 else self.engine.swings[5].highs
            if swings:
                lvl = swings[-1].price - d * self.engine.cfg.stop_buffer_points
                if (lvl - trade.stop) * d > 0 and (ctx.bar.close - lvl) * d > 0:
                    return [UpdateStop(trade.id, lvl, "trail_5m_swing")]
        return []
