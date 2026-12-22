"""Single-swing Fibonacci grid with the playbook's three re-anchoring rules.

Runs on closed 15M bars. Notation (bullish grid; bearish is the mirror):
  1.0 = origin (low where the structure-breaking impulse began)
  0.0 = extreme (highest high of that impulse)
  level(r) = extreme + r * (origin - extreme)
  depth(x) = how far price x has retraced, as a fraction of the swing

States
  TRACKING : impulse still running -- 0.0 follows new highs ("keep 0.0 dynamic").
  LOCKED   : an opposing 15M candle closed -- 0.0 is frozen, pullback underway.

Transitions while LOCKED
  rule 3  15M close beyond 0.786          -> delete grid, flip direction:
                                             new 1.0 = old 0.0, new 0.0 = pullback extreme
  rule 1  pullback stayed shallow (<0.5)
          and price trades past 0.0       -> keep 1.0, slide 0.0 forward (TRACKING)
  rule 2  pullback reached >= 0.5 and a
          15M body CLOSES past 0.0        -> new campaign: 1.0 moves to the pullback's
                                             pivot, 0.0 tracks the new extreme
  (deep pullback + wick past 0.0 without a close = a sweep of 0.0; grid unchanged)

Simplifications vs the PDF (documented, testable later):
  * The PDF locks 0.0 after an opposing 15M close AND a 5M CHOCH. Here the lock
    happens on the opposing 15M close alone.
  * The PDF does not say what to do with pullbacks between 0.382 and 0.5; they
    are treated as shallow (rule 1).
  * The grid starts at the first 15M structure break and is only ever replaced
    by rule 3, exactly as the PDF describes.
"""
from __future__ import annotations

from datetime import datetime

from .config import SMCConfig
from .types import Bar, Event

NONE, TRACKING, LOCKED = "none", "tracking", "locked"


class FibGrid:
    def __init__(self, cfg: SMCConfig, tf: int = 15):
        self.cfg = cfg
        self.tf = tf
        self.state = NONE
        self.direction = 0
        self.origin = self.extreme = 0.0
        self.origin_time: datetime | None = None
        self.extreme_time: datetime | None = None
        self.max_depth = 0.0
        self.pb_extreme = 0.0          # deepest point of the current pullback
        self.pb_time: datetime | None = None
        self.pullback_id = 0
        self.grid_id = 0
        self.locked_at: datetime | None = None   # when the current pullback became known

    # -- geometry ----------------------------------------------------------
    def level(self, r: float) -> float:
        return self.extreme + r * (self.origin - self.extreme)

    def depth(self, x: float) -> float:
        span = self.extreme - self.origin
        return 0.0 if span == 0 else (self.extreme - x) / span

    def levels(self) -> dict[float, float]:
        rs = (0.0, 0.236, 0.382, 0.5, 0.65, 0.786, 1.0)
        return {r: self.level(r) for r in rs}

    def zone_of(self, price: float) -> str:
        d = self.depth(price)
        lo_idm, hi_idm = self.cfg.fib_idm
        lo_def, hi_def = self.cfg.fib_defense
        inv = self.cfg.fib_invalidation
        if d < 0:
            return "beyond_0"
        if d < lo_idm:
            return "0-0.236"
        if d <= hi_idm:
            return "idm_0.236-0.382"
        if d < lo_def:
            return "0.382-0.5"
        if d <= hi_def:
            return "defense_0.5-0.65"
        if d <= inv:
            return "dead_0.65-0.786"
        return "beyond_0.786"

    def snapshot(self) -> dict:
        return dict(grid_id=self.grid_id, state=self.state, direction=self.direction,
                    origin=self.origin, extreme=self.extreme, max_depth=round(self.max_depth, 4),
                    pullback_id=self.pullback_id)

    # -- direction-aware helpers --------------------------------------------
    def _past_extreme(self, bar: Bar) -> bool:
        return bar.high > self.extreme if self.direction == 1 else bar.low < self.extreme

    def _close_past_extreme(self, bar: Bar) -> bool:
        return bar.close > self.extreme if self.direction == 1 else bar.close < self.extreme

    def _opposing(self, bar: Bar) -> bool:
        return bar.is_bear if self.direction == 1 else bar.is_bull

    def _pull(self, bar: Bar) -> float:
        return bar.low if self.direction == 1 else bar.high

    def _push(self, bar: Bar) -> float:
        return bar.high if self.direction == 1 else bar.low

    def _ev(self, name: str, bar: Bar, **meta) -> Event:
        return Event(f"fib_{name}_{self.tf}m", f"fib_{name}", self.tf, self.direction, bar.end,
                     self.extreme, {**self.snapshot(), **meta})

    # -- main update ----------------------------------------------------------
    def update(self, bar: Bar, breaks: list[Event], bars) -> list[Event]:
        out: list[Event] = []
        if self.state == NONE:
            if not breaks:
                return out
            ev = breaks[-1]
            self.direction = ev.direction
            self.origin, self.origin_time = ev.meta["origin"], ev.meta["origin_time"]
            leg = [b for b in bars if b.seq >= ev.meta["origin_seq"]]
            ext_bar = (max(leg, key=lambda b: b.high) if self.direction == 1
                       else min(leg, key=lambda b: b.low))
            self.extreme, self.extreme_time = self._push(ext_bar), ext_bar.start
            self.state, self.grid_id = TRACKING, self.grid_id + 1
            out.append(self._ev("new", bar))
            out += self._maybe_lock(bar)
            return out

        if self.state == TRACKING:
            if self._past_extreme(bar):
                self.extreme, self.extreme_time = self._push(bar), bar.start
            out += self._maybe_lock(bar)
            return out

        # LOCKED
        p = self._pull(bar)
        if (self.direction == 1 and p < self.pb_extreme) or (self.direction == -1 and p > self.pb_extreme):
            self.pb_extreme, self.pb_time = p, bar.start
        self.max_depth = max(self.max_depth, self.depth(p))
        inv = self.level(self.cfg.fib_invalidation)
        if (self.direction == 1 and bar.close < inv) or (self.direction == -1 and bar.close > inv):
            out += self._flip(bar)
        elif self._past_extreme(bar):
            if self.max_depth < self.cfg.fib_shallow_max_depth:          # rule 1
                self.extreme, self.extreme_time = self._push(bar), bar.start
                self.state = TRACKING
                out.append(self._ev("slide", bar))
                out += self._maybe_lock(bar)
            elif self._close_past_extreme(bar):                          # rule 2
                self.origin, self.origin_time = self.pb_extreme, self.pb_time
                self.extreme, self.extreme_time = self._push(bar), bar.start
                self.state = TRACKING
                out.append(self._ev("reanchor", bar))
                out += self._maybe_lock(bar)
            # else: deep pullback + wick past 0.0 only -> sweep of 0.0, keep grid
        return out

    def _maybe_lock(self, bar: Bar) -> list[Event]:
        if self.state != TRACKING or not self._opposing(bar):
            return []
        self.state = LOCKED
        self.pullback_id += 1
        self.locked_at = bar.end
        self.pb_extreme, self.pb_time = self._pull(bar), bar.start
        self.max_depth = max(0.0, self.depth(self.pb_extreme))
        out = [self._ev("lock", bar)]
        inv = self.level(self.cfg.fib_invalidation)
        if (self.direction == 1 and bar.close < inv) or (self.direction == -1 and bar.close > inv):
            out += self._flip(bar)
        return out

    def _flip(self, bar: Bar) -> list[Event]:
        old_ext, old_ext_t = self.extreme, self.extreme_time
        self.direction = -self.direction
        self.origin, self.origin_time = old_ext, old_ext_t
        self.extreme, self.extreme_time = self.pb_extreme, self.pb_time
        self.state, self.grid_id = TRACKING, self.grid_id + 1
        self.max_depth = 0.0
        return [self._ev("flip", bar)]
