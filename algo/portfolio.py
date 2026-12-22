"""Trades, legs and P&L."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import count

from .instruments import OptionContract
from .strategies.base import TradeIntent

_ids = count(1)


@dataclass
class LegState:
    contract: OptionContract
    side: int                 # +1 long, -1 short
    qty: int                  # planned units for the full position
    ratio: int = 1
    entry_qty: int = 0
    entry_value: float = 0.0
    exit_qty: int = 0
    exit_value: float = 0.0

    @property
    def entry_avg(self) -> float:
        return self.entry_value / self.entry_qty if self.entry_qty else 0.0

    @property
    def exit_avg(self) -> float:
        return self.exit_value / self.exit_qty if self.exit_qty else 0.0

    @property
    def open_qty(self) -> int:
        return self.entry_qty - self.exit_qty

    def realized(self) -> float:
        return self.side * (self.exit_value - self.entry_avg * self.exit_qty)


@dataclass
class Trade:
    id: int
    strategy: str
    category: str
    direction: int
    intent: TradeIntent
    lots: int
    lot_size: int
    legs: list[LegState]
    created_at: datetime
    planned_risk: float                      # rupees lost if the plan's stop is hit (estimate)
    status: str = "pending_entry"            # pending_entry -> open -> (pending_exit) -> closed | entry_failed
    opened_at: datetime | None = None
    closed_at: datetime | None = None
    entry_spot: float | None = None
    stop: float | None = None
    target: float | None = None
    trailing: bool = False
    partial_done: bool = False
    costs: float = 0.0
    exit_reason: str | None = None
    lots_open: int = 0
    slippage: float = 0.0                    # rupees paid vs mid at order submission
    session: date | None = None
    entry_spot_ref: float | None = None      # signal's spot reference (close of the retest bar)
    max_loss: float = 0.0                    # rupees lost if the premium went to ~0 (+ costs)

    @property
    def is_open(self) -> bool:
        return self.status in ("open", "pending_exit")

    @property
    def is_active(self) -> bool:
        return self.status in ("pending_entry", "open", "pending_exit")

    def entry_net(self) -> float:
        """Structure price per unit at entry: + debit, - credit."""
        return sum(l.side * l.ratio * l.entry_avg for l in self.legs)

    def net_value(self, quote_fn) -> float | None:
        v = 0.0
        for l in self.legs:
            q = quote_fn(l.contract)
            if q is None:
                return None
            v += l.side * l.ratio * q.mid
        return v

    def realized_gross(self) -> float:
        return sum(l.realized() for l in self.legs)

    def unrealized(self, quote_fn) -> float:
        u = 0.0
        for l in self.legs:
            if l.open_qty:
                q = quote_fn(l.contract)
                if q is not None:
                    u += l.side * (q.mid - l.entry_avg) * l.open_qty
        return u

    def liquidation_pnl(self, quote_fn) -> float | None:
        """Net P&L if every open leg were closed now at the far side (bid for longs, ask for shorts)."""
        v = self.net_pnl()
        for l in self.legs:
            if l.open_qty:
                q = quote_fn(l.contract)
                if q is None:
                    return None
                px = q.bid if l.side > 0 else q.ask
                v += l.side * (px - l.entry_avg) * l.open_qty
        return v

    def flat(self) -> bool:
        return all(l.open_qty == 0 for l in self.legs) and any(l.entry_qty for l in self.legs)

    def net_pnl(self) -> float:
        return self.realized_gross() - self.costs


class Portfolio:
    def __init__(self):
        self.trades: dict[int, Trade] = {}

    def new_trade(self, intent: TradeIntent, lots: int, lot_size: int, legs: list[LegState],
                  planned_risk: float, now: datetime) -> Trade:
        t = Trade(next(_ids), intent.strategy, intent.category, intent.direction, intent, lots, lot_size,
                  legs, now, planned_risk, session=now.date())
        self.trades[t.id] = t
        return t

    def apply_fill(self, trade_id: int, leg_idx: int, purpose: str, qty: int, price: float, cost: float) -> Trade:
        t = self.trades[trade_id]
        leg = t.legs[leg_idx]
        if purpose == "entry":
            leg.entry_qty += qty
            leg.entry_value += qty * price
        else:
            leg.exit_qty += qty
            leg.exit_value += qty * price
        t.costs += cost
        return t

    def active(self) -> list[Trade]:
        return [t for t in self.trades.values() if t.is_active]

    def open_trades(self) -> list[Trade]:
        return [t for t in self.trades.values() if t.is_open]

    def closed(self) -> list[Trade]:
        return [t for t in self.trades.values() if t.status == "closed"]

    def day_pnl(self, session: date, quote_fn) -> float:
        pnl = 0.0
        for t in self.trades.values():
            if t.session == session:
                pnl += t.net_pnl() + (t.unrealized(quote_fn) if t.is_open else 0.0)
        return pnl

    def realized_total(self) -> float:
        return sum(t.net_pnl() for t in self.trades.values() if t.status in ("closed", "entry_failed"))
