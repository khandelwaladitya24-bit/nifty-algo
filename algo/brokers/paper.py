"""Paper broker: fills limit orders against simulated, historical or live-streamed quotes.

Fill models (AlgoConfig.fill_model) -- none of them generous:
  decision  : an order fills when sent, at the far side of the current quote (ask for buys,
              bid for sells). Models the rulebook's chase finishing at a marketable limit
              within seconds. Default for the rulebook.
  next_open : the order waits one minute and fills at the far side of the NEXT minute's
              opening quote (latency stress).
  minute_conservative : for 1-MINUTE historical option data, where the rulebook's 2-second
              chase and 15-second timeout cannot be simulated. The entry decided at a minute's
              close fills in the NEXT minute at the ask built from max(decision-minute close,
              next-minute open) -- the worse of the two for a buyer. If the contract did not
              trade in that minute the entry is missed. The engine has already cancelled it if
              spot opened beyond 0.5R or through the stop.
  touch     : a resting limit fills only if a later minute's best ask (bid) traded through it.
Stops/targets in replay fill at the price for the spot level that triggered them:
  simulated quotes -> the model price at that spot level, minus `stop_slippage_ticks`;
  historical quotes -> conservative: a stop sells at the minute's LOW bid, a target at its close.
Stress knobs: extra_fill_ticks (worse price on every fill), missed_fill_prob (entries rejected).
"""
from __future__ import annotations

import random
from collections import defaultdict

from ..quotes import QuoteSource, SimQuoteSource
from .base import BrokerAdapter


class PaperBroker(BrokerAdapter):
    name = "paper"
    supports_spot_exit = True

    def __init__(self, quotes: QuoteSource, tick: float = 0.05, fill_model: str = "touch",
                 extra_fill_ticks: int = 0, missed_fill_prob: float = 0.0, seed: int = 0):
        super().__init__()
        self.quotes = quotes
        self.tick = tick
        self.fill_model = fill_model
        self.extra = extra_fill_ticks * tick
        self.missed_fill_prob = missed_fill_prob
        self.rng = random.Random(seed)
        self.resting: dict[int, object] = {}
        self.pos: dict = defaultdict(int)
        self._on_reject = None

    def set_reject_handler(self, fn) -> None:
        self._on_reject = fn

    # -- interface ---------------------------------------------------------
    def latest_quote(self, contract):
        return self.quotes.quote(contract)

    def place(self, order) -> None:
        if order.purpose == "entry" and self.missed_fill_prob and self.rng.random() < self.missed_fill_prob:
            self._reject(order, "missed_fill")
            return
        self.resting[order.id] = order
        if self.fill_model == "decision":
            q = self.quotes.quote(order.contract)
            if q is None:
                self._reject(order, "no_quote")
            else:
                self._fill(order, q.ask if order.side > 0 else q.bid)
        elif self.fill_model in ("next_open", "minute_conservative") and order.purpose == "entry":
            q = self.quotes.quote(order.contract)
            order.decision_mid = q.mid if q is not None else None
            return                       # waits for the next minute
        else:
            self._try_now(order)

    def modify(self, order_id: int, limit: float) -> None:
        o = self.resting.get(order_id)
        if o is not None:
            o.limit = limit
            if self.fill_model == "touch" or o.purpose != "entry":
                self._try_now(o)

    def cancel(self, order_id: int) -> None:
        self.resting.pop(order_id, None)

    def can_price_spot_exit(self) -> bool:
        """Live / recorded quotes have no modelled price at a spot level: the exit is a normal marketable limit."""
        return isinstance(self.quotes, SimQuoteSource) or hasattr(self.quotes, "trigger_price")

    def positions(self) -> dict:
        return {c: q for c, q in self.pos.items() if q}

    # -- matching ----------------------------------------------------------------
    def _try_now(self, o) -> None:
        q = self.quotes.quote(o.contract)
        if q is None:
            return
        if o.side > 0 and o.limit >= q.ask:
            self._fill(o, q.ask)
        elif o.side < 0 and o.limit <= q.bid:
            self._fill(o, q.bid)

    def on_bar(self, bar) -> None:
        if not hasattr(self.quotes, "bar_extremes"):
            return
        for o in list(self.resting.values()):
            ext = self.quotes.bar_extremes(o.contract, bar)
            if ext is None:
                if self.fill_model == "minute_conservative" and o.purpose == "entry":
                    self._reject(o, "no_print_next_minute")
                continue
            if self.fill_model == "minute_conservative" and o.purpose == "entry":
                q0, dm = ext["open"], getattr(o, "decision_mid", None)
                shift = 0.0 if dm is None else (max(0.0, dm - q0.mid) if o.side > 0 else min(0.0, dm - q0.mid))
                px = (q0.ask if o.side > 0 else q0.bid) + shift
                self._fill(o, round(round(px / self.tick) * self.tick, 2))
            elif self.fill_model == "next_open" and o.purpose == "entry":
                self._fill(o, ext["open"].ask if o.side > 0 else ext["open"].bid)
            elif o.side > 0:
                if ext["open"].ask <= o.limit:
                    self._fill(o, ext["open"].ask)
                elif ext["min_ask"] <= o.limit:
                    self._fill(o, o.limit)
            else:
                if ext["open"].bid >= o.limit:
                    self._fill(o, ext["open"].bid)
                elif ext["max_bid"] >= o.limit:
                    self._fill(o, o.limit)

    def on_quote(self, quote) -> None:
        """Paper trading on LIVE quotes: call this from the market-data stream."""
        for o in list(self.resting.values()):
            if o.contract == quote.contract:
                self._try_now(o)

    def fill_at_spot(self, order, spot_level: float, slippage_ticks: int) -> None:
        slip = slippage_ticks * self.tick
        if isinstance(self.quotes, SimQuoteSource):
            q = self.quotes.quote_at(order.contract, spot_level, self.now)
            px = q.ask + slip if order.side > 0 else max(self.tick, q.bid - slip)
        else:
            kind = "stop" if "stop" in (order.reason or "") else "target"
            px = self.quotes.trigger_price(order.contract, order.side, kind) if hasattr(
                self.quotes, "trigger_price") else None
            if px is None:
                self.resting[order.id] = order
                self._reject(order, "no_quote_for_exit")
                return
            px = px + slip if order.side > 0 else max(self.tick, px - slip)
        self.resting[order.id] = order
        self._fill(order, round(px, 2))

    def _reject(self, o, reason: str) -> None:
        self.resting.pop(o.id, None)
        if self._on_reject:
            self._on_reject(o.id, reason)

    def _fill(self, o, price: float) -> None:
        self.resting.pop(o.id, None)
        price = price + self.extra if o.side > 0 else max(self.tick, price - self.extra)
        self.pos[o.contract] += o.side * o.qty
        self._on_fill(o.id, o.qty, round(price, 2), self.now)
