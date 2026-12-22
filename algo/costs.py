"""Indian statutory and broker costs for NIFTY options, by trade date.

  brokerage   flat per EXECUTED order (Rs 20 at most discount brokers)
  STT         on the SELL side, % of premium -- 0.15% since 1 Apr 2026 (see reference.COST_TABLE)
  NSE txn     % of premium turnover, both sides (dated)
  SEBI fee    Rs 10 per crore of premium turnover
  stamp duty  0.003% of premium on the BUY side
  GST         18% on (brokerage + exchange txn + SEBI fee)

`dated=True` (default) uses the rates in force on the trade date; `dated=False`
uses today's rates for every date (only for quick experiments).
`scale` multiplies every statutory charge (stress test: costs +25%).
Not modelled: STT on exercise -- the engine always squares off before expiry.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .reference import cost_rates_on


@dataclass
class CostModel:
    brokerage_per_order: float = 20.0
    stt_sell: float = 0.0015
    txn: float = 0.0003553
    sebi: float = 10 / 1e7
    stamp_buy: float = 0.00003
    gst: float = 0.18
    dated: bool = True
    scale: float = 1.0

    def rates(self, on: date | None) -> tuple[float, float]:
        if self.dated and on is not None:
            return cost_rates_on(on)
        return self.stt_sell, self.txn

    def fill_cost(self, side: int, price: float, qty: int, new_orders: int = 1, on: date | None = None) -> float:
        """Cost of one fill. `new_orders` = executed orders this fill completes (0 for later partial fills)."""
        stt_rate, txn_rate = self.rates(on)
        k = self.scale
        turnover = price * qty
        brokerage = self.brokerage_per_order * new_orders
        txn = k * txn_rate * turnover
        sebi = k * self.sebi * turnover
        stt = k * stt_rate * turnover if side < 0 else 0.0
        stamp = k * self.stamp_buy * turnover if side > 0 else 0.0
        return brokerage + txn + sebi + stt + stamp + self.gst * (brokerage + txn + sebi)

    def round_trip(self, entry_price: float, exit_price: float, qty: int, long: bool = True,
                   on: date | None = None) -> float:
        s = 1 if long else -1
        return self.fill_cost(s, entry_price, qty, on=on) + self.fill_cost(-s, exit_price, qty, on=on)
