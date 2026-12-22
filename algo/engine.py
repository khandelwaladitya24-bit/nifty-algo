"""The trading engine: one deterministic step per 1-minute NIFTY spot bar.

Per minute:
  0. pending entry? cancel it if spot already ran 0.5R or touched the stop (rulebook)
  1. new session?   force-close leftovers, reset risk counters, reset strategies
  2. quotes         update option quotes (simulated or live cache)
  3. fills          broker matches resting orders against this minute
  4. state/regime   opening range, average price, efficiency ratio -> regime label
  5. exits          PositionManager: stops, targets, trailing, time exits, strategy exits
  6. OMS            reprice / chase working orders
  7. strategies     every strategy sees every bar -> TradeIntents -> RiskGuard -> OMS
  8. risk monitor   daily loss kill switch, emergency loss rule, square-off
  9. events         dispatch to journal / notifier

Replay calls on_spot_bar() from a data file. The live runner calls the same
method when its tick-built minute closes, and calls oms.step() every second in
between so limit chasing happens in seconds rather than minutes.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime

import pandas as pd

from smc_engine.bars import iter_minute_bars

from .brokers.base import BrokerAdapter
from .config import AlgoConfig
from .costs import CostModel
from .events import EventBus, RiskEvent, SignalEvent, TradeEvent
from .contracts import ContractMaster
from .instruments import OptionContract, atm_strike, strike_for, trade_expiry, trading_days_to_expiry, weekly_expiry
from .journal import Journal
from .market import MarketState
from .oms import Basket, OrderManager
from .portfolio import LegState, Portfolio, Trade
from .reference import expiry_weekday_on, lot_size_rule
from .positions import PositionManager
from .quotes import QuoteSource
from .regime import RegimeClassifier
from .risk import RiskGuard
from .strategies.base import Context, Strategy, TradeIntent


class TradingEngine:
    def __init__(self, cfg: AlgoConfig, strategies: list[Strategy], broker: BrokerAdapter,
                 quotes: QuoteSource, journal_path: str = ":memory:", contracts: ContractMaster | None = None):
        self.cfg = cfg
        self.contracts = contracts
        self.costs = CostModel(cfg.brokerage_per_order, scale=cfg.cost_scale)
        self.bus = EventBus()
        self.portfolio = Portfolio()
        self.broker, self.quotes = broker, quotes
        self.oms = OrderManager(cfg, broker, self.costs, self.portfolio, self.bus)
        self.oms.on_basket_done = self._basket_done
        self.oms.on_basket_failed = self._basket_failed
        self.risk = RiskGuard(cfg, self.costs)
        self.state = MarketState()
        self.regime = RegimeClassifier()
        self.strategies = strategies
        self.strategies_by_name = {s.name: s for s in strategies}
        self.positions = PositionManager(self)
        self.journal = Journal(self.bus, journal_path)
        self.session: date | None = None
        self.now: datetime | None = None
        self.spot: float | None = None
        self.rejections: Counter = Counter()
        self.intent_count: Counter = Counter()
        self.daily: list[dict] = []
        self.regime_minutes: Counter = Counter()
        self.missed: Counter = Counter()
        self.emergencies: list[dict] = []
        self.fill_spot: float | None = None      # spot at which fills in the current phase happen

    def quote(self, contract: OptionContract):
        return self.broker.latest_quote(contract)

    # ======================================================================
    def on_spot_bar(self, bar, vix: float | None = None) -> None:
        if bar.session != self.session:
            self._new_session(bar)
        self.now, self.spot = bar.end, bar.close
        self.broker.now = self.oms.now = bar.end
        self.quotes.update(bar, vix)
        self.check_pending_entries(bar.open, bar)
        self.fill_spot = bar.open                 # resting / next-minute fills happen at this minute's open
        self.broker.on_bar(bar)
        self.fill_spot = bar.close
        self.state.update(bar, vix)
        regime, feats = self.regime.classify(self.state)
        self.regime_minutes[regime] += 1
        c = self.cfg
        near = self.nearest_expiry(bar.session)
        dte = trading_days_to_expiry(bar.session, near, c.holidays) if near else None
        ctx = Context(bar.end, bar, self.state, regime, feats, dte, bar.session)

        self.process_exit_retries()
        self.positions.on_bar(ctx)
        self.check_emergency()
        self.oms.step(bar.end)
        for s in self.strategies:
            for intent in s.on_bar(ctx):
                self._handle_intent(intent, ctx)
        reason = self.risk.monitor(bar.end, self.portfolio.day_pnl(bar.session, self.quote))
        if reason:
            self.flatten_all(reason)
        self.bus.dispatch()

    def run_replay(self, df: pd.DataFrame, vix: pd.Series | None = None) -> None:
        vix_map = dict(zip(df["ts"].dt.to_pydatetime(), vix)) if vix is not None else None
        for b in iter_minute_bars(df):
            self.on_spot_bar(b, vix_map.get(b.start) if vix_map else None)
        self.flatten_all("end_of_data")
        self.bus.dispatch()
        self._close_day()
        self.journal.commit()


    # -- contracts: the dated contract master decides expiry, strike and lot -------------
    def expiry_weekday(self, d: date) -> int:
        return expiry_weekday_on(d) if self.cfg.dated_reference else self.cfg.expiry_weekday

    def nearest_expiry(self, d: date) -> date | None:
        if self.contracts is not None:
            return self.contracts.nearest_expiry(d)
        if self.cfg.require_contract_master:
            return None
        return weekly_expiry(d, self.expiry_weekday(d), self.cfg.holidays)

    def lot_size(self, expiry: date, today: date | None = None) -> int:
        today = today or self.session or expiry
        if self.contracts is not None:
            return self.contracts.lot_size(today, expiry)[0]
        return lot_size_rule(today, expiry) if self.cfg.dated_reference else self.cfg.lot_size

    # -- rulebook: an entry not yet filled is abandoned if the trade is already gone ----------
    def check_pending_entries(self, spot: float, bar=None) -> None:
        """Stop and target are FIXED spot levels set at the signal (reference = close of the retest
        bar; v2: of the 5M setup bar). Before the option fills, cancel if spot has run
        `cancel_if_spot_beyond_r` x R in the trade's favour (the remaining reward:risk is gone) or has
        touched the stop. Replays on candles call this with the OPEN of the next 1M bar only."""
        k, tol = self.cfg.cancel_if_spot_beyond_r, self.cfg.smc.price_tolerance
        for t in list(self.portfolio.trades.values()):
            if t.status != "pending_entry" or any(l.entry_qty for l in t.legs):
                continue
            plan = t.intent.exit
            if plan.spot_stop is None:
                continue
            ref = t.entry_spot_ref or t.intent.spot
            r = abs(ref - plan.spot_stop)
            why = None
            if self.cfg.cancel_if_stop_touched and (spot - plan.spot_stop) * t.direction <= tol:
                why = "stop_touched_before_fill"
            elif k is not None and r > 0 and (spot - ref) * t.direction >= k * r - tol:
                why = f"spot_beyond_{k:g}R"
            if why:
                self.oms.cancel_trade(t.id)
                t.status, t.exit_reason, t.closed_at = "cancelled", f"missed:{why}", self.now
                self.missed[why] += 1

    # -- emergency: the option is losing far more than the plan allowed -------------------
    def check_emergency(self) -> None:
        m = self.cfg.emergency_loss_mult
        if not m:
            return
        for t in self.portfolio.open_trades():
            if t.status != "open" or t.planned_risk <= 0:
                continue
            pnl = t.liquidation_pnl(self.quote)
            if pnl is not None and pnl < -m * t.planned_risk:
                self.emergencies.append(dict(ts=self.now, trade=t.id, pnl=round(pnl), planned=round(t.planned_risk)))
                self.risk.halted = f"emergency_loss(trade {t.id}: {pnl:.0f} < -{m:g} x {t.planned_risk:.0f})"
                self.bus.publish(RiskEvent(self.now, "kill_switch", self.risk.halted, t.strategy, severity="critical"))
                self.flatten_all("emergency_loss")
                return

    # ======================================================================
    def _new_session(self, bar) -> None:
        if self.session is not None:
            if self.portfolio.active():
                self.flatten_all("forced_end_of_day")
                self.bus.dispatch()
            self._close_day()
        self.session = bar.session
        self.risk.new_day(bar.session)
        for s in self.strategies:
            s.on_session_start(bar.session)

    def _close_day(self) -> None:
        if self.session is None or (self.daily and self.daily[-1]["session"] == self.session):
            return
        pnl = sum(t.net_pnl() for t in self.portfolio.trades.values() if t.session == self.session)
        n = sum(1 for t in self.portfolio.trades.values() if t.session == self.session and t.opened_at)
        self.daily.append(dict(session=self.session, pnl=pnl, trades=n))

    # ======================================================================
    def _resolve(self, intent: TradeIntent, spot: float, today: date) -> list | None:
        c = self.cfg
        buyer = intent.category in ("long_premium", "debit_spread")
        if self.contracts is not None:
            exp = self.contracts.trade_expiry(today, buyer and c.buyers_avoid_expiry_day)
            atm = self.contracts.atm_strike(today, exp, spot) if exp else None
            if exp is None or atm is None:
                return None
        elif c.require_contract_master:
            return None
        else:
            exp = trade_expiry(today, buyer, c.buyers_avoid_expiry_day, self.expiry_weekday(today), c.holidays,
                               weekday_on=self.expiry_weekday)
            atm = atm_strike(spot, c.strike_step)
        out = []
        for ls in intent.legs:
            con = OptionContract(exp, strike_for(atm, ls.right, ls.offset, c.strike_step), ls.right, c.underlying)
            out.append((ls, con, self.quote(con)))
        return out

    def _handle_intent(self, intent: TradeIntent, ctx: Context) -> None:
        self.intent_count[intent.strategy] += 1
        self.bus.publish(SignalEvent(ctx.now, intent.strategy, intent.category, intent.direction, intent.reason,
                                     dict(intent.meta)))
        resolved = self._resolve(intent, ctx.bar.close, ctx.session)
        if resolved is None:
            self.rejections[(intent.strategy, "no_listed_contract")] += 1
            self.bus.publish(RiskEvent(ctx.now, "intent_rejected", "no_listed_contract (contract master)",
                                       intent.strategy))
            return
        lot = self.lot_size(resolved[0][1].expiry, ctx.session) if resolved else self.cfg.lot_size
        dec = self.risk.check(intent, resolved, self.portfolio, ctx.now, ctx.bar.close, lot,
                              day_pnl=self.portfolio.day_pnl(ctx.session, self.quote))
        if not dec.ok:
            self.rejections[(intent.strategy, dec.reason.split(":")[0])] += 1
            self.bus.publish(RiskEvent(ctx.now, "intent_rejected", f"{dec.reason} {dec.info}", intent.strategy))
            return
        self.bus.publish(RiskEvent(ctx.now, "intent_accepted", json.dumps(dict(
            lots=dec.lots, lot_size=lot, sizing=dec.info,
            quotes={str(c): dict(bid=q.bid, ask=q.ask, ts=str(q.ts)) for _, c, q in resolved}), default=str),
            intent.strategy))
        legs = [LegState(con, ls.side, ls.ratio * dec.lots * lot, ls.ratio) for ls, con, _ in resolved]
        intent.meta["_capital_used"] = dec.capital_lot * dec.lots
        intent.meta["_sizing"] = dec.info
        t = self.portfolio.new_trade(intent, dec.lots, lot, legs, dec.est_loss_lot * dec.lots, ctx.now)
        t.lots_open = dec.lots
        t.max_loss = dec.max_loss_lot * dec.lots
        t.entry_spot_ref = intent.meta.get("spot_ref", ctx.bar.close)
        self.risk.record_entry(intent.strategy)
        self.oms.submit(t, "entry", {i: leg.qty for i, leg in enumerate(legs)})

    # ======================================================================
    def close_trade(self, t: Trade, reason: str, urgent: bool = True, spot_level: float | None = None,
                    lots: int | None = None) -> None:
        if self.oms.busy(t.id) or not t.is_open:
            return
        lot = t.lot_size
        if lots is None or lots >= t.lots_open:
            qty = {i: l.open_qty for i, l in enumerate(t.legs) if l.open_qty > 0}
            t.lots_open = 0
        else:
            qty = {i: min(l.open_qty, l.ratio * lots * lot) for i, l in enumerate(t.legs) if l.open_qty > 0}
            t.lots_open -= lots
        if t.lots_open == 0:
            t.exit_reason = reason
        else:
            t.intent.meta.setdefault("_partials", []).append(reason)
        t.status = "pending_exit"
        if spot_level is not None and self.broker.supports_spot_exit and self.broker.can_price_spot_exit():
            self.oms.exit_at_spot(t, qty, spot_level, reason)
        else:
            self.oms.submit(t, "exit", qty, urgent=urgent, reason=reason)

    def flatten_all(self, reason: str) -> None:
        sev = "critical" if reason == "kill_switch" else "info"
        if reason == "kill_switch":
            self.bus.publish(RiskEvent(self.now, "kill_switch", str(self.risk.halted), severity=sev))
        for t in list(self.portfolio.active()):
            self.oms.cancel_trade(t.id)
            if t.status == "pending_entry":
                if any(l.entry_qty for l in t.legs):
                    t.status = "open"
                    self.close_trade(t, reason, urgent=True)
                else:
                    t.status, t.exit_reason, t.closed_at = "cancelled", reason, self.now
            else:
                t.status = "open"
                self.close_trade(t, reason, urgent=True)
        if reason not in ("kill_switch",):
            self.bus.publish(RiskEvent(self.now, reason, "flatten all", severity=sev))

    # ======================================================================
    def _basket_done(self, b: Basket) -> None:
        t = self.portfolio.trades[b.trade_id]
        if b.purpose == "entry":
            if t.status != "pending_entry":
                return
            t.status, t.opened_at = "open", self.now
            t.entry_spot = self.fill_spot if self.fill_spot is not None else self.spot
            plan = t.intent.exit
            t.stop, t.target = plan.spot_stop, plan.spot_target
            self.bus.publish(TradeEvent(self.now, "opened", t.id, t.strategy, dict(
                lots=t.lots, legs=[f"{'+' if l.side > 0 else '-'}{l.contract}@{l.entry_avg:.2f}" for l in t.legs],
                spot=self.spot, stop=t.stop, target=t.target, reason=t.intent.reason)))
            return
        if t.flat():
            t.status, t.closed_at = "closed", self.now
            t.intent.meta["_exit_failures"] = 0
            self.bus.publish(TradeEvent(self.now, "closed", t.id, t.strategy, dict(
                net_pnl=round(t.net_pnl(), 2), costs=round(t.costs, 2), reason=t.exit_reason)))
        else:
            t.status = "open"

    def _basket_failed(self, b: Basket) -> None:
        t = self.portfolio.trades[b.trade_id]
        self.bus.publish(RiskEvent(self.now, "entry_failed" if b.purpose == "entry" else "exit_failed",
                                   f"trade {t.id}: {b.reason}", t.strategy, severity="warn"))
        if b.purpose == "entry":
            if any(l.entry_qty for l in t.legs):
                t.status = "open"
                t.lots_open = t.lots
                self.close_trade(t, "entry_failed_unwind", urgent=True)
            else:
                why = "missed:" + (b.reason.split(":")[0] if b.reason else "entry_failed")
                t.status, t.exit_reason, t.closed_at = "cancelled", why, self.now
                self.missed[why.split(":", 1)[1]] += 1
        else:
            n = t.intent.meta.get("_exit_failures", 0) + 1
            t.intent.meta["_exit_failures"] = n
            if n >= self.cfg.exit_max_failures and not self.risk.halted:
                self.risk.halted = f"exit_failed_{n}_times"
                self.bus.publish(RiskEvent(self.now, "kill_switch", f"trade {t.id}: exit failed {n} times",
                                           t.strategy, severity="critical"))
            t.status = "open"
            t.intent.meta["_retry_exit"] = (t.exit_reason or "exit") + "_retry"   # resent on the next step

    def process_exit_retries(self) -> None:
        for t in list(self.portfolio.open_trades()):
            why = t.intent.meta.pop("_retry_exit", None)
            if why and t.status == "open" and not self.oms.busy(t.id):
                self.close_trade(t, why, urgent=True)

    def on_timer(self, now: datetime, wall: float) -> None:
        """Live: called every second between minute bars."""
        self.now = now
        self.oms.step(now, wall)
        self.process_exit_retries()
        self.bus.dispatch()
