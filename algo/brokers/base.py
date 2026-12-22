"""The only interface the engine uses to reach a broker.

Swap PaperBroker for a live adapter and nothing else in the engine changes.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Callable

from ..instruments import OptionContract
from ..market import Quote

FillHandler = Callable[[int, int, float, datetime], None]   # (order_id, qty, price, ts)


class BrokerAdapter(ABC):
    name = "base"
    supports_spot_exit = False      # can fill an exit at a modelled price for a spot level (simulation only)

    def __init__(self):
        self._on_fill: FillHandler | None = None
        self.now: datetime | None = None

    def set_fill_handler(self, fn: FillHandler) -> None:
        self._on_fill = fn

    @abstractmethod
    def place(self, order) -> None:
        """order has: id, contract, side (+1 buy / -1 sell), qty, limit. Always a LIMIT order."""

    @abstractmethod
    def modify(self, order_id: int, limit: float) -> None: ...

    @abstractmethod
    def cancel(self, order_id: int) -> None: ...

    @abstractmethod
    def latest_quote(self, contract: OptionContract) -> Quote | None: ...

    def positions(self) -> dict:
        """{contract: signed qty} as the broker sees it -- used for reconciliation."""
        return {}

    def can_price_spot_exit(self) -> bool:
        return self.supports_spot_exit

    def on_bar(self, bar) -> None:
        """Simulation hook: match resting orders against this spot minute."""

    def fill_at_spot(self, order, spot_level: float, slippage_ticks: int) -> None:
        raise NotImplementedError
