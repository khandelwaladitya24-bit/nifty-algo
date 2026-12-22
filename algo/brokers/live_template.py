"""Template for a real broker adapter. Fill this in for YOUR broker; nothing else changes.

LIVE TRADING IS DISABLED IN RULEBOOK v1 (accounts.live.enabled = false): LiveRunner refuses
any broker other than the PaperBroker. Paper trading on live data needs only the MARKET-DATA
half of this adapter (quotes and spot ticks into the QuoteCache / recorder), never order calls.

Checklist before the first rupee (SEBI retail-algo framework, in force since 1 Apr 2026):
  [ ] API key registered with a STATIC IP (home ISP add-on or a cloud VM); orders from
      any other IP are rejected
  [ ] stay under 10 orders/second (AlgoConfig.max_orders_per_sec = 8 already does)
  [ ] use the broker's own algo/order tag field if it has one
  [ ] product = intraday (MIS) so the broker's own square-off is a last line of defence
  [ ] load lot size and freeze quantity from the broker's instrument master every morning

Mapping notes (example: Zerodha Kite Connect, python `kiteconnect`):
  place   -> kite.place_order(variety="regular", exchange="NFO", tradingsymbol=sym,
                              transaction_type="BUY"/"SELL", quantity=qty, product="MIS",
                              order_type="LIMIT", price=limit, tag="nifty-algo")
  modify  -> kite.modify_order(variety="regular", order_id=..., price=limit)
  cancel  -> kite.cancel_order(variety="regular", order_id=...)
  fills   -> KiteTicker on_order_update callback (status COMPLETE / partial fill qty)
  quotes  -> KiteTicker in "full" mode: depth[buy][0] / depth[sell][0] -> Quote(bid, ask)
  symbol  -> look up the tradingsymbol for (expiry, strike, right) in kite.instruments("NFO")
Other brokers (Dhan, Upstox, Fyers, Angel One) have the same four operations under different names.
"""
from __future__ import annotations

from ..instruments import OptionContract
from ..market import Quote
from ..quotes import QuoteCache
from .base import BrokerAdapter


class LiveBrokerTemplate(BrokerAdapter):
    name = "live-template"
    supports_spot_exit = False          # live stops are sent as urgent marketable limits

    def __init__(self, api, quote_cache: QuoteCache):
        super().__init__()
        self.api = api                  # your broker SDK client
        self.cache = quote_cache
        self._broker_ids: dict[int, str] = {}   # our order id -> broker order id

    def symbol_for(self, c: OptionContract) -> str:
        raise NotImplementedError("map (expiry, strike, right) to the broker's tradingsymbol")

    def latest_quote(self, contract: OptionContract) -> Quote | None:
        return self.cache.quote(contract)

    def place(self, order) -> None:
        raise NotImplementedError("send a LIMIT order; store broker id in self._broker_ids[order.id]")

    def modify(self, order_id: int, limit: float) -> None:
        raise NotImplementedError

    def cancel(self, order_id: int) -> None:
        raise NotImplementedError

    def positions(self) -> dict:
        raise NotImplementedError("return {OptionContract: signed qty} for today's NFO positions")

    def on_order_update(self, broker_order_id: str, filled_qty_delta: int, price: float, ts) -> None:
        """Call this from the broker's order-update stream for every new fill."""
        ours = next(k for k, v in self._broker_ids.items() if v == broker_order_id)
        self._on_fill(ours, filled_qty_delta, price, ts)
