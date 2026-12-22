"""Market data types and the intraday state the strategies read.

NIFTY spot has no volume, so a true VWAP is impossible on the index. `avg_price`
is a session time-weighted average of typical price -- a VWAP proxy. If your
data carries futures volume, swap in a real VWAP.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime

from smc_engine.types import Bar

from .instruments import OptionContract


@dataclass(slots=True)
class Quote:
    contract: OptionContract
    bid: float
    ask: float
    ts: datetime

    @property
    def mid(self) -> float:
        return 0.5 * (self.bid + self.ask)

    @property
    def spread(self) -> float:
        return self.ask - self.bid


class MarketState:
    """Rolling intraday picture of NIFTY spot, updated every 1-minute bar."""

    def __init__(self, or_minutes: int = 15, history_days: int = 20):
        self.or_minutes = or_minutes
        self.session: date | None = None
        self.bars: list[Bar] = []
        self.closes: deque[float] = deque(maxlen=400)
        self._or_widths: deque[float] = deque(maxlen=history_days)
        self.prev_high = self.prev_low = self.prev_close = None
        self.vix: float | None = None
        self._reset_day()

    def _reset_day(self) -> None:
        self.bars = []
        self.open = self.high = self.low = None
        self.or_high = self.or_low = None
        self.or_done = False
        self._tp_sum = 0.0

    def update(self, b: Bar, vix: float | None = None) -> None:
        if b.session != self.session:
            if self.session is not None and self.bars:
                self.prev_high, self.prev_low, self.prev_close = self.high, self.low, self.bars[-1].close
                if self.or_done:
                    self._or_widths.append(self.or_high - self.or_low)
            self.session = b.session
            self._reset_day()
            self.open = b.open
        self.bars.append(b)
        self.closes.append(b.close)
        self.high = b.high if self.high is None else max(self.high, b.high)
        self.low = b.low if self.low is None else min(self.low, b.low)
        self._tp_sum += (b.high + b.low + b.close) / 3
        if vix is not None:
            self.vix = vix
        if len(self.bars) <= self.or_minutes:
            self.or_high = b.high if self.or_high is None else max(self.or_high, b.high)
            self.or_low = b.low if self.or_low is None else min(self.or_low, b.low)
            self.or_done = len(self.bars) == self.or_minutes

    # -- derived features -----------------------------------------------------
    @property
    def last(self) -> Bar:
        return self.bars[-1]

    @property
    def avg_price(self) -> float:
        return self._tp_sum / len(self.bars)

    @property
    def or_width(self) -> float | None:
        return None if self.or_high is None else self.or_high - self.or_low

    @property
    def median_or_width(self) -> float | None:
        if len(self._or_widths) < 5:
            return None
        s = sorted(self._or_widths)
        return s[len(s) // 2]

    def efficiency_ratio(self, n: int = 30) -> float | None:
        """|net move| / sum of |moves| over n bars: ~1 = clean trend, ~0 = chop."""
        if len(self.bars) <= n:
            return None
        c = [b.close for b in self.bars[-(n + 1):]]
        path = sum(abs(c[i + 1] - c[i]) for i in range(n))
        return 0.0 if path == 0 else abs(c[-1] - c[0]) / path
