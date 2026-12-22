"""Typed events and a small in-process event bus.

Design: the trading core (strategies -> risk -> OMS -> broker -> portfolio) runs
deterministically inside one minute-step, so a replay and a live session take
exactly the same decisions. Every decision is also published here as a typed
event; the journal, notifier and reports subscribe to the bus instead of being
wired into the core. Async lives only at the I/O edge (live feed / broker).
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable


@dataclass
class MarketEvent:
    ts: datetime
    spot: float
    regime: str
    features: dict = field(default_factory=dict)


@dataclass
class SignalEvent:
    ts: datetime
    strategy: str
    category: str
    direction: int
    reason: str
    meta: dict = field(default_factory=dict)


@dataclass
class RiskEvent:
    ts: datetime
    kind: str            # intent_rejected | kill_switch | square_off | entry_failed | stale_data | reconcile
    detail: str
    strategy: str | None = None
    severity: str = "info"   # info | warn | critical


@dataclass
class OrderEvent:
    ts: datetime
    order_id: int
    contract: str
    side: int
    qty: int
    limit: float | None
    status: str
    purpose: str
    trade_id: int


@dataclass
class FillEvent:
    ts: datetime
    order_id: int
    trade_id: int
    contract: Any
    side: int
    qty: int
    price: float
    cost: float
    purpose: str
    mid_at_submit: float | None = None


@dataclass
class TradeEvent:
    ts: datetime
    kind: str            # opened | closed
    trade_id: int
    strategy: str
    detail: dict = field(default_factory=dict)


class EventBus:
    def __init__(self):
        self._subs: dict[type, list[Callable]] = defaultdict(list)
        self._q: deque = deque()
        self.history_counts: dict[str, int] = defaultdict(int)

    def subscribe(self, etype: type, handler: Callable) -> None:
        self._subs[etype].append(handler)

    def publish(self, ev) -> None:
        self._q.append(ev)
        self.history_counts[type(ev).__name__] += 1

    def dispatch(self) -> None:
        while self._q:
            ev = self._q.popleft()
            for h in self._subs.get(type(ev), ()):
                h(ev)
