"""Swing points and market structure (BOS / CHOCH).

Definitions
-----------
Swing high : a bar whose high is >= the `n` highs before it and > the `n` highs
             after it. Confirmed only when those `n` later bars have closed.
BOS        : a bar CLOSES beyond the most recent confirmed swing in the
             direction of the current trend (continuation).
CHOCH      : the first such close against the current trend (character change).
Origin     : for a bullish break, the lowest low between the broken swing high
             and the breaking bar -- i.e. where the impulse that broke structure
             started. This is the Fib grid's 1.0 and the order-block anchor.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime

from .types import Bar, Event


@dataclass(slots=True)
class Swing:
    kind: str            # 'high' or 'low'
    price: float
    tf: int
    bar_start: datetime  # when the pivot bar began
    bar_seq: int
    confirmed_at: datetime


class SwingDetector:
    def __init__(self, tf: int, n: int, keep: int = 500):
        self.tf = tf
        self.n = n
        self._win: deque[Bar] = deque(maxlen=2 * n + 1)
        self.highs: deque[Swing] = deque(maxlen=keep)
        self.lows: deque[Swing] = deque(maxlen=keep)

    def update(self, bar: Bar) -> list[Swing]:
        self._win.append(bar)
        n = self.n
        if len(self._win) < 2 * n + 1:
            return []
        w = list(self._win)
        mid, left, right = w[n], w[:n], w[n + 1:]
        out = []
        if mid.high >= max(b.high for b in left) and mid.high > max(b.high for b in right):
            s = Swing("high", mid.high, self.tf, mid.start, mid.seq, bar.end)
            self.highs.append(s)
            out.append(s)
        if mid.low <= min(b.low for b in left) and mid.low < min(b.low for b in right):
            s = Swing("low", mid.low, self.tf, mid.start, mid.seq, bar.end)
            self.lows.append(s)
            out.append(s)
        return out


class StructureTracker:
    def __init__(self, tf: int, history: int = 3000):
        self.tf = tf
        self.trend = 0
        self.last_high: Swing | None = None
        self.last_low: Swing | None = None
        self.bars: deque[Bar] = deque(maxlen=history)

    def on_swing(self, sw: Swing) -> None:
        if sw.kind == "high":
            self.last_high = sw
        else:
            self.last_low = sw

    def update(self, bar: Bar) -> list[Event]:
        self.bars.append(bar)
        out: list[Event] = []
        sh, sl = self.last_high, self.last_low
        if sh is not None and bar.close > sh.price:
            leg = [b for b in self.bars if b.seq >= sh.bar_seq]
            ob = min(leg, key=lambda b: b.low)
            kind = "choch" if self.trend == -1 else "bos"
            self.trend = 1
            self.last_high = None
            out.append(Event(f"{kind}_{self.tf}m", kind, self.tf, 1, bar.end, sh.price, dict(
                origin=ob.low, origin_time=ob.start, origin_seq=ob.seq,
                break_seq=bar.seq, swing_time=sh.bar_start)))
        elif sl is not None and bar.close < sl.price:
            leg = [b for b in self.bars if b.seq >= sl.bar_seq]
            ob = max(leg, key=lambda b: b.high)
            kind = "choch" if self.trend == 1 else "bos"
            self.trend = -1
            self.last_low = None
            out.append(Event(f"{kind}_{self.tf}m", kind, self.tf, -1, bar.end, sl.price, dict(
                origin=ob.high, origin_time=ob.start, origin_seq=ob.seq,
                break_seq=bar.seq, swing_time=sl.bar_start)))
        return out
