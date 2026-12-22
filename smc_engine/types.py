"""Core data types.

Every bar carries `end`: the moment it is complete and may be used. Every
event carries `available_at`: the moment the engine could have known about it.
Nothing downstream is allowed to use information from before `available_at`
is reached -- that single rule is what keeps the backtest honest.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(slots=True)
class Bar:
    tf: int                 # timeframe in minutes
    start: datetime
    end: datetime           # bar is complete and usable from this instant
    open: float
    high: float
    low: float
    close: float
    session: date
    seq: int = 0            # running index within its timeframe stream

    @property
    def is_bull(self) -> bool:
        return self.close > self.open

    @property
    def is_bear(self) -> bool:
        return self.close < self.open

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def body_high(self) -> float:
        return max(self.open, self.close)

    @property
    def body_low(self) -> float:
        return min(self.open, self.close)


@dataclass(slots=True)
class Event:
    """A thing the engine noticed.

    name       full label used in the event study, e.g. 'sweep_PDL_15m'
    kind       generic type, e.g. 'sweep'
    direction  +1 = the playbook would lean long, -1 = short, 0 = neutral
    price      the key level / price of the event
    """
    name: str
    kind: str
    tf: int
    direction: int
    available_at: datetime
    price: float
    meta: dict = field(default_factory=dict)

    def key(self) -> tuple:
        """Identity used by the look-ahead (prefix-invariance) test."""
        return (self.name, self.available_at, self.direction, round(self.price, 4))
