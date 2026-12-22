"""Risk guard: the only component allowed to say yes to a trade.

Pre-trade (every intent):
  1. kill switch / halted day          6. quote checks: stale, spread, premium range
  2. event day, square-off done        7. PLANNED loss per lot (bought options with a spot stop:
  3. category / strategy allowed          full revaluation at the stop, option_risk.py) and
  4. entry cut-off time                   MAXIMUM loss per lot (premium paid + costs)
  5. open-trade and trades/day caps    8. lots = min(risk budget / planned loss,
                                                     premium-at-risk cap / maximum loss, max lots)
                                       9. the day's loss so far + this planned loss must stay inside
                                          the daily limit
Research account (size_every_signal): every signal trades 1 lot so the edge is measured on all of
them; whether the paper budget would have allowed it is recorded on the trade.
Running (every minute):
  * daily loss limit -> flatten everything and halt for the day (kill switch)
  * square-off time   -> flatten everything, no new entries
The engine adds the emergency rule (open loss far beyond plan) and live.py the feed/reconcile checks.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from .config import AlgoConfig
from .costs import CostModel
from .option_risk import option_risk
from .pricing import business_year_frac, greeks, implied_vol
from .strategies.base import TradeIntent


@dataclass
class Decision:
    ok: bool
    lots: int = 0
    reason: str = ""
    est_loss_lot: float = 0.0
    capital_lot: float = 0.0
    info: dict = field(default_factory=dict)
    max_loss_lot: float = 0.0


class RiskGuard:
    def __init__(self, cfg: AlgoConfig, costs: CostModel):
        self.cfg, self.p, self.costs = cfg, cfg.profile, costs
        self.session: date | None = None
        self.halted: str | None = None
        self.trades_today: Counter = Counter()
        self.squared_off = False
        self.permanent_halt: str | None = None     # manual kill: never resets
        self.daily_limit_breaches: set = set()     # research account: days the paper limit would have stopped

    def new_day(self, session: date) -> None:
        self.session, self.halted, self.squared_off = session, None, False
        self.trades_today = Counter()

    # -- pre-trade ------------------------------------------------------------
    def check(self, intent: TradeIntent, resolved: list, portfolio, now: datetime, spot: float,
              lot: int | None = None, day_pnl: float = 0.0) -> Decision:
        p, cfg = self.p, self.cfg
        if self.permanent_halt:
            return Decision(False, reason=f"halted:{self.permanent_halt}")
        if self.halted:
            return Decision(False, reason=f"halted:{self.halted}")
        if now.date() in cfg.no_trade_dates:
            return Decision(False, reason="event_day")
        if self.squared_off:
            return Decision(False, reason="after_square_off")
        if intent.category not in p.allowed_categories:
            return Decision(False, reason=f"category_blocked_by_profile:{intent.category}")
        if p.allowed_strategies is not None and intent.strategy not in p.allowed_strategies:
            return Decision(False, reason="strategy_blocked_by_profile")
        if now.time() >= cfg.no_new_entries_after:
            return Decision(False, reason="after_entry_cutoff")
        active = portfolio.active()
        if len(active) >= p.max_open_trades:
            return Decision(False, reason="max_open_trades")
        if cfg.skip_entry_in_exit_minute and any(t.status == "closed" and t.closed_at == now
                                                 for t in portfolio.trades.values()):
            return Decision(False, reason="exit_in_this_minute")
        if p.max_trades_per_day is not None and sum(self.trades_today.values()) >= p.max_trades_per_day:
            return Decision(False, reason="max_trades_per_day")
        if any(q is None for _, _, q in resolved):
            return Decision(False, reason="missing_quote")
        for ls, c, q in resolved:
            if cfg.max_quote_age_sec is not None and (now - q.ts).total_seconds() > cfg.max_quote_age_sec:
                return Decision(False, reason="stale_quote", info=dict(contract=str(c), quote_ts=str(q.ts)))
            if cfg.max_spread_abs is not None or cfg.max_spread_frac is not None:
                cap = max(cfg.max_spread_abs or 0.0, (cfg.max_spread_frac or 0.0) * q.mid)
                if q.spread > cap + 1e-9:
                    return Decision(False, reason="spread_too_wide", info=dict(contract=str(c), spread=q.spread))
            if ls.side > 0 and ((cfg.min_premium is not None and q.mid < cfg.min_premium) or
                                (cfg.max_premium is not None and q.mid > cfg.max_premium)):
                return Decision(False, reason="premium_out_of_range", info=dict(contract=str(c), mid=q.mid))

        lot = lot or cfg.lot_size
        capital = p.capital + portfolio.realized_total()
        in_use = sum(t.intent.meta.get("_capital_used", 0.0) for t in active)
        available = capital - in_use

        net = sum(ls.side * ls.ratio * (q.ask if ls.side > 0 else q.bid) for ls, _, q in resolved)
        cost_lot = sum(self.costs.round_trip(q.mid, q.mid, lot * ls.ratio, ls.side > 0, on=now.date())
                       for ls, _, q in resolved)
        half_spreads = sum(ls.ratio * q.spread / 2 for ls, _, q in resolved)
        info = dict(net_per_unit=round(net, 2), capital=round(capital), available=round(available))

        max_loss_lot = None
        if intent.category == "long_premium" and intent.exit.basis == "spot" and \
                intent.exit.spot_stop is not None and len(resolved) == 1:
            ls, c, q = resolved[0]
            o = option_risk(c, q, spot, intent.exit.spot_stop, now, lot * ls.ratio, cfg, self.costs,
                            intent.exit.time_exit)
            est_loss_lot, max_loss_lot = o.planned_loss, o.max_loss
            capital_lot, cap_frac = o.max_loss, p.max_premium_frac
            info.update(stop_dist=round(abs(spot - intent.exit.spot_stop), 1), planned_loss_lot=round(o.planned_loss),
                        max_loss_lot=round(o.max_loss), delta_only_estimate=round(o.delta_only_estimate),
                        exit_px_at_stop=round(o.exit_px_at_stop, 2), entry_px=round(o.entry_px, 2),
                        iv=round(o.iv, 4), delta=round(o.delta, 3), horizon_min=round(o.horizon_min))
        elif intent.category in ("long_premium", "debit_spread"):
            if net <= 0:
                return Decision(False, reason="not_a_debit", info=info)
            loss_unit = net
            if intent.exit.basis == "spot" and intent.exit.spot_stop is not None:
                dist = abs(spot - intent.exit.spot_stop)
                net_delta = sum(ls.side * ls.ratio * self._delta(c, q, spot, now) for ls, c, q in resolved)
                loss_unit = min(net, abs(net_delta) * dist + half_spreads)
                info.update(stop_dist=round(dist, 1), net_delta=round(net_delta, 3))
            elif intent.exit.stop_loss_frac:
                loss_unit = min(net, intent.exit.stop_loss_frac * net + half_spreads)
            est_loss_lot = loss_unit * lot + cost_lot          # per-unit amounts x quantity, + costs
            if intent.category == "long_premium":
                capital_lot, cap_frac = net * lot + cost_lot, p.max_premium_frac
                max_loss_lot = capital_lot
            else:
                capital_lot, cap_frac = cfg.spread_margin_per_lot, p.max_margin_frac
        else:  # credit_spread
            credit = -net
            if credit <= 0:
                return Decision(False, reason="not_a_credit", info=info)
            width = self._max_width(resolved)
            max_loss_unit = width - credit
            if max_loss_unit <= 0:
                return Decision(False, reason="bad_structure", info=info)
            sl = intent.exit.stop_loss_frac
            loss_unit = min(max_loss_unit, sl * credit + half_spreads) if sl else max_loss_unit
            est_loss_lot = loss_unit * lot + cost_lot
            shorts = sum(ls.ratio for ls, _, _ in resolved if ls.side < 0)
            elm = cfg.expiry_day_elm * spot * lot * shorts if any(c.expiry == now.date() for _, c, _ in resolved) else 0
            capital_lot, cap_frac = cfg.spread_margin_per_lot + elm, p.max_margin_frac
            info.update(credit=round(credit, 2), width=width, max_loss_lot=round(max_loss_unit * lot))

        cap_rs = min(capital * cap_frac, available)
        if intent.category == "long_premium" and p.max_premium_at_risk is not None:
            cap_rs = min(cap_rs, p.max_premium_at_risk)       # hard premium-at-risk limit (Rs)
        by_risk = math.floor(capital * p.risk_per_trade / est_loss_lot) if est_loss_lot > 0 else 0
        by_cap = math.floor(cap_rs / capital_lot) if capital_lot > 0 else 0
        lots = min(by_risk, by_cap, p.max_lots)
        daily_room = p.daily_loss_limit * p.capital + min(day_pnl, 0.0)
        by_day = lots >= 1 and est_loss_lot * lots <= daily_room + 1e-6
        by_count = p.paper_trades_per_day is None or sum(self.trades_today.values()) < p.paper_trades_per_day
        info.update(est_loss_lot=round(est_loss_lot), capital_lot=round(capital_lot),
                    by_risk=by_risk, by_capital=by_cap, risk_budget=round(capital * p.risk_per_trade),
                    premium_cap=round(cap_rs), daily_room=round(daily_room),
                    within_budget=bool(lots >= 1 and by_day and by_count))
        if cfg.size_every_signal:
            # research account: measure every signal at 1 lot; the paper budget is only recorded
            return Decision(True, 1, "ok", est_loss_lot, capital_lot, info, max_loss_lot or capital_lot)
        if lots < 1:
            why = "too_risky_for_budget" if by_risk < 1 else "premium_at_risk_cap"
            return Decision(False, reason=why, est_loss_lot=est_loss_lot, capital_lot=capital_lot, info=info)
        if not by_day:
            return Decision(False, reason="would_breach_daily_limit", est_loss_lot=est_loss_lot,
                            capital_lot=capital_lot, info=info)
        return Decision(True, lots, "ok", est_loss_lot, capital_lot, info, max_loss_lot or capital_lot)

    def _delta(self, c, q, spot: float, now: datetime) -> float:
        cfg = self.cfg
        T = business_year_frac(now, c.expiry, cfg.session_start, cfg.session_end, cfg.holidays,
                               cfg.sim_overnight_weight)
        F = spot * math.exp(cfg.risk_free * T)
        iv = implied_vol(q.mid, F, c.strike, T, cfg.risk_free, c.right) or cfg.sim_iv
        return greeks(F, c.strike, T, cfg.risk_free, iv, c.right)["delta"]

    @staticmethod
    def _max_width(resolved) -> float:
        w = 0.0
        for right in ("CE", "PE"):
            shorts = [c.strike for ls, c, _ in resolved if ls.side < 0 and c.right == right]
            longs = [c.strike for ls, c, _ in resolved if ls.side > 0 and c.right == right]
            for s in shorts:
                if longs:
                    w = max(w, min(abs(s - l) for l in longs))
        return w

    def record_entry(self, strategy: str) -> None:
        self.trades_today[strategy] += 1

    # -- running checks -----------------------------------------------------------
    def monitor(self, now: datetime, day_pnl: float) -> str | None:
        """Returns a flatten reason, or None."""
        if not self.squared_off and now.time() >= self.cfg.square_off:
            self.squared_off = True
            return "square_off"
        limit = self.p.daily_loss_limit * self.p.capital
        if self.cfg.size_every_signal:
            # research account: the daily limit is a paper rule; record the breach, never cut a trade short
            if day_pnl <= -limit and self.session not in self.daily_limit_breaches:
                self.daily_limit_breaches.add(self.session)
            return None
        if self.halted is None and day_pnl <= -limit:
            self.halted = f"daily_loss_limit({day_pnl:.0f} <= -{limit:.0f})"
            return "kill_switch"
        return None
