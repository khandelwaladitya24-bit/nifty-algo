"""Exit management for open trades -- runs every minute after fills are booked.

Spot-basis trades (directional buyers):
  stop hit            -> exit everything (urgent)                 [stop wins if both hit in one minute]
  target hit, >=2 lots-> book `partial_frac` of lots, stop -> breakeven, start trailing
  target hit, 1 lot   -> cfg.single_lot_exit: 'exit_at_target' (default) or 'breakeven_and_trail'
Premium-basis trades (spreads / sellers):
  P&L per unit >= take_profit_frac x entry premium -> exit
  P&L per unit <= -stop_loss_frac x entry premium  -> exit (urgent)
Any trade:
  time_exit reached, strategy ExitTrade / UpdateStop actions, kill switch, square-off.
"""
from __future__ import annotations

from .strategies.base import ExitTrade, UpdateStop


class PositionManager:
    def __init__(self, engine):
        self.e = engine

    def on_bar(self, ctx) -> None:
        e = self.e
        bar = ctx.bar
        for t in list(e.portfolio.open_trades()):
            if t.status != "open" or e.oms.busy(t.id):
                continue
            strat = e.strategies_by_name.get(t.strategy)
            if strat is not None:
                for a in strat.manage(t, ctx):
                    if isinstance(a, UpdateStop):
                        t.stop = a.new_stop
                    elif isinstance(a, ExitTrade):
                        e.close_trade(t, a.reason, urgent=a.urgent)
                if t.status != "open":
                    continue
            plan = t.intent.exit
            if e.cfg.touch_before_time_stop and plan.basis == "spot":
                self._spot_exits(t, bar)
                if t.status != "open":
                    continue
            if plan.time_exit and ctx.now.time() >= plan.time_exit:
                e.close_trade(t, "time_exit", urgent=True)
                continue
            if plan.basis == "spot":
                self._spot_exits(t, bar)
            else:
                self._premium_exits(t)

    def _spot_exits(self, t, bar) -> None:
        e, d, tol = self.e, t.direction, self.e.cfg.smc.price_tolerance
        stop_hit = t.stop is not None and ((bar.low <= t.stop + tol) if d == 1 else (bar.high >= t.stop - tol))
        tgt_hit = (t.target is not None and not t.partial_done and
                   ((bar.high >= t.target - tol) if d == 1 else (bar.low <= t.target + tol)))
        if stop_hit:
            level = t.stop - d * e.cfg.stop_slip_points          # stress: stops trigger worse
            e.close_trade(t, "stop" if not t.trailing else "trailing_stop", urgent=True, spot_level=level)
            return
        if not tgt_hit:
            return
        plan = t.intent.exit
        if t.lots_open >= 2:
            book = max(1, int(t.lots_open * plan.partial_frac))
            e.close_trade(t, "target_partial", urgent=True, spot_level=t.target, lots=book)
            t.partial_done, t.trailing, t.stop = True, True, t.entry_spot
        elif e.cfg.single_lot_exit == "exit_at_target":
            e.close_trade(t, "target", urgent=True, spot_level=t.target)
        else:
            t.partial_done, t.trailing, t.stop = True, True, t.entry_spot

    def _premium_exits(self, t) -> None:
        e, plan = self.e, t.intent.exit
        cur = t.net_value(e.quote)
        if cur is None:
            return
        entry = t.entry_net()
        prem = abs(entry)
        pnl_unit = cur - entry
        if plan.stop_loss_frac and pnl_unit <= -plan.stop_loss_frac * prem:
            e.close_trade(t, "premium_stop", urgent=True)
        elif plan.take_profit_frac and pnl_unit >= plan.take_profit_frac * prem:
            e.close_trade(t, "premium_target", urgent=False)
