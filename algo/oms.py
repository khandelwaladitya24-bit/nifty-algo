"""Order management: multi-leg baskets, hedge-first legging, limit chasing, freeze slicing.

Entry legging : all BUY legs first, then SELL legs. A short leg is never placed
                before its hedge -- that keeps margin low (brokers charge full
                naked margin for a short placed first) and you are never left
                naked if the second order fails.
Exit legging  : buy back shorts first, then sell longs (same reason in reverse).
Pricing       : start at mid (passive side of the tick), then move a fraction of
                the spread toward the far side on each step, capped; after
                `chase_steps` go to a marketable limit (far side + a few ticks).
                Never a raw market order.
Urgent orders : stops, kill switch and square-off start marketable.
Slicing       : quantities above the exchange freeze limit are split.
Rate limit    : a token bucket keeps broker calls under the retail 10 orders/sec.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
from typing import Callable

from .config import AlgoConfig
from .costs import CostModel
from .events import EventBus, FillEvent, OrderEvent
from .portfolio import Portfolio, Trade

_oid = count(1)


@dataclass
class Order:
    id: int
    trade_id: int
    leg_idx: int
    contract: object
    side: int
    qty: int
    purpose: str
    urgent: bool
    limit: float = 0.0
    status: str = "new"            # new | working | filled | cancelled
    filled: int = 0
    avg: float = 0.0
    chase_n: int = 0
    marketable_steps: int = 0
    mid_at_submit: float | None = None
    created_at: datetime | None = None
    client_id: str = ""             # unique, deterministic id sent to the broker (idempotency / dedupe)
    reason: str = ""
    last_reprice: float = -1e18
    decision_mid: float | None = None   # minute_conservative fills: the option mid when the order was sent


@dataclass
class Basket:
    trade_id: int
    purpose: str
    steps: list
    urgent: bool
    reason: str = ""
    idx: int = 0
    orders: list = field(default_factory=list)
    done: bool = False
    failed: bool = False
    started_wall: float = 0.0


class RateLimiter:
    def __init__(self, per_sec: float):
        self.per_sec = per_sec
        self.calls: deque[float] = deque()

    def allow(self, t: float) -> bool:
        while self.calls and t - self.calls[0] >= 1.0:
            self.calls.popleft()
        if len(self.calls) < self.per_sec:
            self.calls.append(t)
            return True
        return False


class OrderManager:
    def __init__(self, cfg: AlgoConfig, broker, costs: CostModel, portfolio: Portfolio, bus: EventBus):
        self.cfg, self.broker, self.costs, self.pf, self.bus = cfg, broker, costs, portfolio, bus
        broker.set_fill_handler(self._on_fill)
        if hasattr(broker, "set_reject_handler"):
            broker.set_reject_handler(self._on_reject)
        self.time_based = False     # live: reprice/timeout on wall-clock seconds, set by LiveRunner
        self._placed: set[str] = set()
        self.orders: dict[int, Order] = {}
        self.baskets: list[Basket] = []
        self.now: datetime | None = None
        self.limiter = RateLimiter(cfg.max_orders_per_sec)
        self.on_basket_done: Callable[[Basket], None] = lambda b: None
        self.on_basket_failed: Callable[[Basket], None] = lambda b: None
        self._wall = 0.0            # monotonic seconds for the rate limiter (sim advances it)

    # -- pricing helpers --------------------------------------------------------
    def _tick_down(self, x): return math.floor(x / self.cfg.tick + 1e-9) * self.cfg.tick
    def _tick_up(self, x): return math.ceil(x / self.cfg.tick - 1e-9) * self.cfg.tick

    def _marketable(self, o: Order, q) -> float:
        buf = self.cfg.marketable_buffer_ticks * self.cfg.tick
        return round(q.ask + buf, 2) if o.side > 0 else round(max(self.cfg.tick, q.bid - buf), 2)

    def _passive(self, o: Order, q) -> float:
        px = self._tick_down(q.mid) if o.side > 0 else self._tick_up(q.mid)
        return round(min(max(px, q.bid), q.ask), 2)

    def _chased(self, o: Order, q) -> float:
        c = self.cfg
        step = max(c.tick, self._tick_up(c.chase_frac * q.spread))
        cap = max(q.spread / 2, c.max_concession_frac * q.mid)
        if o.side > 0:
            return round(min(self._tick_down(q.mid) + o.chase_n * step, self._tick_up(q.mid + cap)), 2)
        return round(max(self._tick_up(q.mid) - o.chase_n * step, self._tick_down(q.mid - cap), c.tick), 2)

    # -- submission -------------------------------------------------------------
    def submit(self, trade: Trade, purpose: str, leg_qty: dict[int, int], urgent: bool = False,
               reason: str = "") -> Basket:
        legs = trade.legs
        if purpose == "entry":
            first = [(i, +1, q) for i, q in leg_qty.items() if legs[i].side > 0 and q > 0]
            second = [(i, -1, q) for i, q in leg_qty.items() if legs[i].side < 0 and q > 0]
        else:                                   # close shorts (buy) before longs (sell)
            first = [(i, +1, q) for i, q in leg_qty.items() if legs[i].side < 0 and q > 0]
            second = [(i, -1, q) for i, q in leg_qty.items() if legs[i].side > 0 and q > 0]
        b = Basket(trade.id, purpose, [s for s in (first, second) if s], urgent, reason, started_wall=self._wall)
        self.baskets.append(b)
        self._start_step(b)
        return b

    def _slices(self, qty: int) -> list[int]:
        lot, freeze = self.cfg.lot_size, self.cfg.freeze_qty
        cap = max(lot, (freeze // lot) * lot)
        out = []
        while qty > 0:
            out.append(min(qty, cap))
            qty -= out[-1]
        return out

    def _start_step(self, b: Basket) -> None:
        if b.idx >= len(b.steps):
            b.done = True
            self.on_basket_done(b)
            return
        trade = self.pf.trades[b.trade_id]
        batch: list[Order] = []
        for leg_idx, side, qty in b.steps[b.idx]:
            for q in self._slices(qty):
                o = Order(next(_oid), b.trade_id, leg_idx, trade.legs[leg_idx].contract, side, q,
                          b.purpose, b.urgent, created_at=self.now, reason=b.reason)
                o.client_id = self._client_id(o)
                quote = self.broker.latest_quote(o.contract)
                if quote is None:
                    self._fail(b, f"no quote for {o.contract}")
                    return
                o.mid_at_submit = quote.mid
                o.limit = self._marketable(o, quote) if o.urgent else self._passive(o, quote)
                batch.append(o)
        # register the whole step BEFORE placing: an instant fill must not look like a finished step
        for o in batch:
            self.orders[o.id] = o
            b.orders.append(o)
            o.status = "working"
        for o in batch:
            if b.failed:
                break
            self._event(o)
            if self.limiter.allow(self._wall):
                self._place(o)
            else:                       # throttled: placed on the next step()
                o.status = "queued"

    def _client_id(self, o: Order) -> str:
        d = self.now.strftime("%y%m%d") if self.now else "000000"
        return f"NA{d}T{o.trade_id}L{o.leg_idx}O{o.id}"

    def _place(self, o: Order) -> None:
        """The only path to broker.place: an order id is never sent twice."""
        if o.client_id in self._placed:
            return
        self._placed.add(o.client_id)
        o.last_reprice = self._wall
        self.broker.place(o)

    def exit_at_spot(self, trade: Trade, leg_qty: dict[int, int], spot_level: float, reason: str) -> Basket:
        """Simulation: fill a stop/target exit at the modelled price for that spot level, shorts first."""
        b = Basket(trade.id, "exit", [], True, reason)
        self.baskets.append(b)
        order_legs = sorted(leg_qty.items(), key=lambda kv: trade.legs[kv[0]].side)   # shorts (-1) first
        for i, q in order_legs:
            if q <= 0:
                continue
            o = Order(next(_oid), trade.id, i, trade.legs[i].contract, -trade.legs[i].side, q, "exit", True,
                      created_at=self.now, reason=reason)
            o.client_id = self._client_id(o)
            quote = self.broker.latest_quote(o.contract)
            o.mid_at_submit = quote.mid if quote else None
            self.orders[o.id] = o
            b.orders.append(o)
            o.status = "working"
            self._placed.add(o.client_id)
            self.broker.fill_at_spot(o, spot_level, self.cfg.stop_slippage_ticks)
            if b.failed:
                return b
        if not b.done:
            b.done = True
            self.on_basket_done(b)
        return b

    # -- per-step maintenance -----------------------------------------------------
    def step(self, now: datetime, wall: float | None = None) -> None:
        """Replay: one chase step per call. Live (time_based): only calls carrying a wall clock count,
        reprices happen every `reprice_interval_sec`, unfilled entries die after `entry_timeout_sec`."""
        self.now = now
        if self.time_based:
            if wall is None:
                return
            self._wall = wall
        else:
            self._wall = wall if wall is not None else self._wall + 1.0
        for b in list(self.baskets):
            if b.done or b.failed:
                continue
            if self.time_based and b.purpose == "entry" and self._wall - b.started_wall >= self.cfg.entry_timeout_sec:
                self._fail(b, "entry_timeout")
                continue
            for o in [o for o in b.orders if o.status == "queued"]:
                if self.limiter.allow(self._wall):
                    o.status = "working"
                    self._place(o)
            for o in [o for o in b.orders if o.status == "working"]:
                if self.time_based and self._wall - o.last_reprice < self.cfg.reprice_interval_sec:
                    continue
                q = self.broker.latest_quote(o.contract)
                if q is None:
                    continue
                o.last_reprice = self._wall
                if o.urgent or o.chase_n >= self.cfg.chase_steps:
                    new = self._marketable(o, q)
                    o.marketable_steps += 1
                    entry_timed = self.time_based and o.purpose == "entry"   # live entries: the 15 s timeout rules
                    if o.marketable_steps > 3 and not entry_timed:
                        self.broker.cancel(o.id)
                        o.status = "cancelled"
                        self._event(o)
                        self._fail(b, f"unfilled after marketable retries: {o.contract}")
                        break
                else:
                    o.chase_n += 1
                    new = self._chased(o, q)
                if new != o.limit and self.limiter.allow(self._wall):
                    o.limit = new
                    self.broker.modify(o.id, new)
        self.baskets = [b for b in self.baskets if not (b.done or b.failed)]

    def _fail(self, b: Basket, why: str) -> None:
        if b.failed:
            return
        b.failed = True
        for o in b.orders:
            if o.status == "working":
                self.broker.cancel(o.id)
                o.status = "cancelled"
        b.reason = why
        self.on_basket_failed(b)

    def cancel_trade(self, trade_id: int) -> None:
        for b in self.baskets:
            if b.trade_id == trade_id and not (b.done or b.failed):
                for o in b.orders:
                    if o.status == "working":
                        self.broker.cancel(o.id)
                        o.status = "cancelled"
                b.failed = True
        self.baskets = [b for b in self.baskets if not (b.done or b.failed)]

    def busy(self, trade_id: int) -> bool:
        return any(b.trade_id == trade_id and not (b.done or b.failed) for b in self.baskets)

    # -- fills ----------------------------------------------------------------------
    def _on_fill(self, order_id: int, qty: int, price: float, ts) -> None:
        o = self.orders[order_id]
        first = o.filled == 0
        o.avg = (o.avg * o.filled + price * qty) / (o.filled + qty)
        o.filled += qty
        cost = self.costs.fill_cost(o.side, price, qty, new_orders=1 if first else 0,
                                    on=(ts or self.now).date() if (ts or self.now) else None)
        trade = self.pf.apply_fill(o.trade_id, o.leg_idx, o.purpose, qty, price, cost)
        if o.mid_at_submit is not None:
            trade.slippage += o.side * (price - o.mid_at_submit) * qty
        self.bus.publish(FillEvent(ts or self.now, o.id, o.trade_id, o.contract, o.side, qty, price, cost,
                                   o.purpose, o.mid_at_submit))
        if o.filled >= o.qty:
            o.status = "filled"
            self._event(o)
            for b in self.baskets:
                if o in b.orders and not (b.done or b.failed):
                    step_orders = [x for x in b.orders if x.leg_idx in {s[0] for s in b.steps[b.idx]}] \
                        if b.steps else b.orders
                    if b.steps and all(x.status == "filled" for x in step_orders):
                        b.idx += 1
                        self._start_step(b)
                    break

    def _on_reject(self, order_id: int, reason: str) -> None:
        o = self.orders.get(order_id)
        if o is None or o.status != "working":
            return
        o.status = "cancelled"
        self._event(o)
        for b in self.baskets:
            if o in b.orders and not (b.done or b.failed):
                self._fail(b, reason)
                break

    def _event(self, o: Order) -> None:
        self.bus.publish(OrderEvent(self.now, o.id, str(o.contract), o.side, o.qty, o.limit, o.status,
                                    o.purpose, o.trade_id))
