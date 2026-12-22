"""What a strategy is allowed to say.

A strategy never touches the broker. It looks at the market context and
returns TradeIntents ("I want this structure, with this exit plan"). The risk
guard decides whether and how big; the OMS decides how to execute.
"""
from __future__ import annotations

from abc import ABC
from dataclasses import dataclass, field
from datetime import date, datetime, time


@dataclass
class LegSpec:
    right: str          # 'CE' / 'PE'
    offset: int         # strike steps out of the money (0 = ATM, negative = ITM)
    side: int           # +1 buy, -1 sell
    ratio: int = 1


@dataclass
class ExitPlan:
    basis: str                              # 'spot' (stops/targets on NIFTY) or 'premium' (on the structure's value)
    spot_stop: float | None = None
    spot_target: float | None = None
    partial_frac: float = 0.5               # fraction of lots booked at the target (needs >= 2 lots)
    trail: bool = False                     # strategy may trail the stop via manage()
    take_profit_frac: float | None = None   # premium basis: fraction of entry premium
    stop_loss_frac: float | None = None
    time_exit: time | None = None


@dataclass
class TradeIntent:
    strategy: str
    category: str                           # long_premium | debit_spread | credit_spread
    direction: int                          # +1 bullish, -1 bearish, 0 neutral
    legs: list[LegSpec]
    exit: ExitPlan
    created_at: datetime
    spot: float
    reason: str
    meta: dict = field(default_factory=dict)


@dataclass
class UpdateStop:
    trade_id: int
    new_stop: float
    reason: str


@dataclass
class ExitTrade:
    trade_id: int
    reason: str
    urgent: bool = False


@dataclass
class Context:
    now: datetime
    bar: object                 # 1-minute spot Bar
    state: object               # MarketState
    regime: str
    features: dict
    dte: int                    # trading days to the nearest weekly expiry (0 = expiry day)
    session: date


class Strategy(ABC):
    name: str = "base"
    category: str = "long_premium"

    def on_session_start(self, session: date) -> None:
        """Reset per-day state."""

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        return []

    def manage(self, trade, ctx: Context) -> list:
        """Return UpdateStop / ExitTrade actions for this strategy's open trades."""
        return []
