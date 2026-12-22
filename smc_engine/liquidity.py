"""Liquidity pools and what price does at them.

Levels
------
PDH / PDL : previous session high / low (known before 9:15).
EQH / EQL : two separate confirmed 15M swing highs (lows) within
            `eq_tolerance_points`, with no higher high (lower low) in between.
            The level sits at the more extreme of the two -- that is where the
            stops are.
RN        : round numbers (e.g. every 100 points) -- the levels Osler (2003)
            found stop orders clustering just beyond.

Each level has a side: +1 if it sat ABOVE price when registered (buy-stops /
resistance), -1 if BELOW (sell-stops / support).

What price does there, judged on a closed bar of a given timeframe
--------------------------------------------------------------------
sweep    : the wick pokes beyond the level by >= sweep_min_penetration and the
           bar CLOSES back on the original side. The playbook trades this as a
           reversal, so a sweep of a level above is a -1 (short) event.
breakout : the bar CLOSES beyond the level. The playbook trades this as a
           continuation (after a retest), so breaking a level above is +1.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import count

from .config import SMCConfig
from .structure import Swing
from .types import Bar, Event

_ids = count(1)


@dataclass(slots=True)
class Level:
    id: int
    kind: str
    price: float
    side: int
    created_at: datetime
    session_idx: int
    swept_tfs: set = field(default_factory=set)
    broken_tfs: set = field(default_factory=set)
    far: float | None = None             # FVG only: a close beyond this edge ends it (v3)


CARRIED = ("EQH", "EQL", "SWH", "SWL", "SR", "FVG")     # kinds that live for several sessions


class LiquidityMap:
    def __init__(self, cfg: SMCConfig):
        self.cfg = cfg
        self.levels: list[Level] = []
        self.session: date | None = None
        self.session_idx = -1
        self._hi = self._lo = None          # running high/low of the current session
        self._n = 0                         # 1M bars seen in the current session
        self._regular: tuple[float, float] | None = None   # high/low of the last regular session
        self._swing_highs: deque[tuple[Swing, int]] = deque(maxlen=200)
        self._swing_lows: deque[tuple[Swing, int]] = deque(maxlen=200)

    # -- session handling ------------------------------------------------
    def on_minute(self, b: Bar) -> None:
        if b.session != self.session:
            self._new_session(b)
        self._n += 1
        self._hi = b.high if self._hi is None else max(self._hi, b.high)
        self._lo = b.low if self._lo is None else min(self._lo, b.low)

    def _new_session(self, first: Bar) -> None:
        cfg = self.cfg
        if self._hi is not None and self._n >= cfg.min_regular_session_bars:
            self._regular = (self._hi, self._lo)   # a special (short) session never replaces it
        prev_hi, prev_lo = self._regular if self._regular else (None, None)
        self.session, self.session_idx = first.session, self.session_idx + 1
        self._hi = self._lo = None
        self._n = 0
        # keep only multi-session EQ levels that are still young enough
        life = lambda lv: cfg.eq_lookback_sessions if lv.kind in ("EQH", "EQL") else cfg.level_life_sessions
        self.levels = [lv for lv in self.levels if lv.kind in CARRIED and self.session_idx - lv.session_idx <= life(lv)]
        ref, t0 = first.open, first.start
        if prev_hi is not None:
            for kind, px in (("PDH", prev_hi), ("PDL", prev_lo)):
                self._add(kind, px, 1 if px > ref else -1, t0)
        step = cfg.round_number_step
        if step > 0:
            k = math.ceil((ref - cfg.round_number_span) / step)
            while k * step <= ref + cfg.round_number_span:
                px = k * step
                if abs(px - ref) >= 1:
                    self._add("RN", px, 1 if px > ref else -1, t0)
                k += 1

    def _add(self, kind: str, price: float, side: int, t: datetime) -> Level:
        lv = Level(next(_ids), kind, price, side, t, self.session_idx)
        self.levels.append(lv)
        return lv

    # -- equal highs / lows from confirmed 15M swings ----------------------
    def on_swing(self, sw: Swing, bars, last_close: float, now: datetime) -> list[Event]:
        cfg = self.cfg
        store = self._swing_highs if sw.kind == "high" else self._swing_lows
        out: list[Event] = []
        for prev, sidx in reversed(store):
            if self.session_idx - sidx > cfg.eq_lookback_sessions:
                break
            if sw.bar_seq - prev.bar_seq < cfg.eq_min_separation_bars:
                continue
            if abs(sw.price - prev.price) > cfg.eq_tolerance_points + cfg.price_tolerance:
                continue
            between = [b for b in bars if prev.bar_seq < b.seq < sw.bar_seq]
            if sw.kind == "high":
                px = max(sw.price, prev.price)
                if between and max(b.high for b in between) > px:
                    continue
                kind, side = "EQH", 1
                if px <= last_close:
                    break
            else:
                px = min(sw.price, prev.price)
                if between and min(b.low for b in between) < px:
                    continue
                kind, side = "EQL", -1
                if px >= last_close:
                    break
            dup = any(lv.kind == kind and abs(lv.price - px) <= cfg.eq_tolerance_points + cfg.price_tolerance
                      and sw.tf not in lv.broken_tfs for lv in self.levels)
            if not dup:
                self._add(kind, px, side, now)
                out.append(Event(f"level_{kind}", "level", sw.tf, 0, now, px, dict(kind=kind)))
            break
        store.append((sw, self.session_idx))
        return out

    # -- rulebook v3: clear swings, three-touch levels, fair value gaps -----
    def on_level_swing(self, sw: Swing, now: datetime) -> None:
        """A confirmed swing of a timeframe in swing_level_tfs is a level by itself."""
        self._add("SWH" if sw.kind == "high" else "SWL", sw.price, 1 if sw.kind == "high" else -1, now)

    def on_touch(self, sw: Swing, last_close: float, now: datetime) -> None:
        """Support / resistance: sr_touches or more 15M swings, highs or lows, within eq_tolerance_points of the new one."""
        cfg = self.cfg
        tol = cfg.eq_tolerance_points + cfg.price_tolerance
        near = [sw]
        for prev, sidx in sorted([*self._swing_highs, *self._swing_lows], key=lambda x: -x[0].bar_seq):
            if prev is sw or self.session_idx - sidx > cfg.level_life_sessions:
                continue
            if near[-1].bar_seq - prev.bar_seq >= cfg.eq_min_separation_bars and abs(prev.price - sw.price) <= tol:
                near.append(prev)
        if len(near) < cfg.sr_touches:
            return
        hi, lo = max(s.price for s in near), min(s.price for s in near)
        if last_close < lo:
            px, side = hi, 1
        elif last_close > hi:
            px, side = lo, -1
        else:
            return
        if not any(lv.kind == "SR" and lv.side == side and abs(lv.price - px) <= tol and 15 not in lv.broken_tfs for lv in self.levels):
            self._add("SR", px, side, now)

    def on_gap(self, direction: int, top: float, bottom: float, now: datetime) -> None:
        """A bullish gap is support: its top is the level and its bottom the far edge. Bearish: the mirror image."""
        lv = self._add("FVG", top if direction == 1 else bottom, -direction, now)
        lv.far = bottom if direction == 1 else top

    def active(self, kinds=None) -> list[Level]:
        return [lv for lv in self.levels if kinds is None or lv.kind in kinds]


class SweepDetector:
    """Judges sweeps / breakouts of the current levels on one timeframe."""

    def __init__(self, tf: int, liq: LiquidityMap, cfg: SMCConfig, kinds=None):
        self.tf, self.liq, self.cfg, self.kinds = tf, liq, cfg, kinds

    def update(self, bar: Bar) -> list[Event]:
        tf, pen, out = self.tf, self.cfg.sweep_min_penetration - self.cfg.price_tolerance, []
        for lv in self.liq.active(self.kinds):
            if lv.created_at >= bar.end or tf in lv.broken_tfs:
                continue
            L = lv.price
            if lv.side == 1 and bar.high >= L + pen:
                if bar.close < L and tf not in lv.swept_tfs:
                    lv.swept_tfs.add(tf)
                    out.append(self._ev("sweep", lv, -1, bar))
                elif bar.close > (L if lv.far is None else lv.far):
                    lv.broken_tfs.add(tf)
                    out.append(self._ev("breakout", lv, 1, bar))
            elif lv.side == -1 and bar.low <= L - pen:
                if bar.close > L and tf not in lv.swept_tfs:
                    lv.swept_tfs.add(tf)
                    out.append(self._ev("sweep", lv, 1, bar))
                elif bar.close < (L if lv.far is None else lv.far):
                    lv.broken_tfs.add(tf)
                    out.append(self._ev("breakout", lv, -1, bar))
        return out

    def _ev(self, kind: str, lv: Level, d: int, bar: Bar) -> Event:
        return Event(f"{kind}_{lv.kind}_{self.tf}m", kind, self.tf, d, bar.end, lv.price,
                     dict(level_kind=lv.kind, level_id=lv.id,
                          wick=bar.low if d == 1 else bar.high, bar_open=bar.open,
                          bar_close=bar.close, is_bull=bar.is_bull, is_bear=bar.is_bear))
