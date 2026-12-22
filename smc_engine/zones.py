"""Fair value gaps, order blocks and breaker blocks.

FVG (bullish)   : candle 3's low is above candle 1's high. Zone = [c1.high, c3.low].
                  Known only once candle 3 has closed.
FVG retest      : first later bar that trades back into the gap AND closes on the
                  correct side of it (a touch that closes through is an invalidation,
                  not a retest).
Order block     : after a structure break whose leg contains a displacement candle
                  (body >= k x ATR in the break direction), the last opposite-colour
                  candle at or just before the leg's origin.
Breaker block   : an order block that price closed through. It flips polarity:
                  a failed bullish OB becomes resistance, and its first retest from
                  the other side is a 'breaker_retest' event.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from itertools import count

from .config import SMCConfig
from .types import Bar, Event

_ids = count(1)


@dataclass(slots=True)
class FVG:
    id: int
    tf: int
    direction: int
    top: float
    bottom: float
    created_at: datetime
    created_seq: int
    touched: bool = False


class FVGTracker:
    def __init__(self, tf: int, cfg: SMCConfig, emit_events: bool = True):
        self.tf = tf
        self.cfg = cfg
        self.emit_events = emit_events
        self.active: list[FVG] = []
        self._last3: deque[Bar] = deque(maxlen=3)

    def update(self, bar: Bar, atr: float) -> list[Event]:
        cfg, tf = self.cfg, self.tf
        out: list[Event] = []
        keep: list[FVG] = []
        for g in self.active:
            if bar.seq - g.created_seq > cfg.fvg_max_age_bars:
                continue
            if g.direction == 1:
                if bar.close < g.bottom:
                    continue  # closed through: invalid
                if not g.touched and bar.low <= g.top:
                    g.touched = True
                    out.append(Event(f"fvg_retest_{tf}m", "fvg_retest", tf, 1, bar.end, g.top,
                                     dict(top=g.top, bottom=g.bottom, fvg_id=g.id)))
            else:
                if bar.close > g.top:
                    continue
                if not g.touched and bar.high >= g.bottom:
                    g.touched = True
                    out.append(Event(f"fvg_retest_{tf}m", "fvg_retest", tf, -1, bar.end, g.bottom,
                                     dict(top=g.top, bottom=g.bottom, fvg_id=g.id)))
            keep.append(g)
        self.active = keep

        self._last3.append(bar)
        if len(self._last3) == 3:
            b1, _, b3 = self._last3
            min_size = max(cfg.fvg_min_points, cfg.fvg_min_atr * atr)
            if b3.low - b1.high >= min_size:
                g = FVG(next(_ids), tf, 1, b3.low, b1.high, bar.end, bar.seq)
                self.active.append(g)
                out.append(Event(f"fvg_created_{tf}m", "fvg_created", tf, 1, bar.end, g.top,
                                 dict(top=g.top, bottom=g.bottom, fvg_id=g.id)))
            elif b1.low - b3.high >= min_size:
                g = FVG(next(_ids), tf, -1, b1.low, b3.high, bar.end, bar.seq)
                self.active.append(g)
                out.append(Event(f"fvg_created_{tf}m", "fvg_created", tf, -1, bar.end, g.bottom,
                                 dict(top=g.top, bottom=g.bottom, fvg_id=g.id)))
        return out if self.emit_events else []


def find_fvg(b1: Bar, b3: Bar, direction: int, min_size: float) -> tuple[float, float] | None:
    """Stateless helper for the 1M trigger. Returns (top, bottom) or None."""
    if direction == 1 and b3.low - b1.high >= min_size:
        return b3.low, b1.high
    if direction == -1 and b1.low - b3.high >= min_size:
        return b1.low, b3.high
    return None


@dataclass(slots=True)
class OrderBlock:
    id: int
    tf: int
    direction: int          # current polarity (+1 support, -1 resistance)
    top: float
    bottom: float
    created_at: datetime
    created_seq: int
    source_time: datetime   # start of the candle that forms the block
    tapped: bool = False
    is_breaker: bool = False
    breaker_retested: bool = False


class OrderBlockTracker:
    def __init__(self, tf: int, cfg: SMCConfig):
        self.tf = tf
        self.cfg = cfg
        self.active: list[OrderBlock] = []

    def on_break(self, ev: Event, bars, atr: float) -> list[Event]:
        cfg, d = self.cfg, ev.direction
        o_seq, b_seq = ev.meta["origin_seq"], ev.meta["break_seq"]
        leg = [b for b in bars if o_seq <= b.seq <= b_seq]
        disp = any(b.body >= cfg.ob_displacement_atr * atr and (b.is_bull if d == 1 else b.is_bear)
                   for b in leg)
        if not disp:
            return []
        cands = [b for b in bars if o_seq - cfg.ob_lookback_bars < b.seq <= o_seq]
        src = next((b for b in reversed(cands) if (b.is_bear if d == 1 else b.is_bull)), None)
        if src is None:
            return []
        top, bot = (src.body_high, src.body_low) if cfg.ob_use_body else (src.high, src.low)
        ob = OrderBlock(next(_ids), self.tf, d, top, bot, ev.available_at, b_seq, src.start)
        self.active.append(ob)
        return [Event(f"ob_created_{self.tf}m", "ob_created", self.tf, d, ev.available_at,
                      top if d == 1 else bot, dict(top=top, bottom=bot, ob_id=ob.id))]

    def update(self, bar: Bar) -> list[Event]:
        tf, out, keep = self.tf, [], []
        for ob in self.active:
            if ob.created_seq >= bar.seq:
                keep.append(ob)
                continue
            if bar.seq - ob.created_seq > self.cfg.ob_max_age_bars:
                continue
            d = ob.direction
            if not ob.is_breaker:
                if (d == 1 and bar.close < ob.bottom) or (d == -1 and bar.close > ob.top):
                    ob.is_breaker, ob.direction = True, -d
                    out.append(Event(f"breaker_created_{tf}m", "breaker_created", tf, -d, bar.end,
                                     ob.bottom if d == 1 else ob.top,
                                     dict(top=ob.top, bottom=ob.bottom, ob_id=ob.id)))
                elif not ob.tapped and ((d == 1 and bar.low <= ob.top) or (d == -1 and bar.high >= ob.bottom)):
                    ob.tapped = True
                    out.append(Event(f"ob_tap_{tf}m", "ob_tap", tf, d, bar.end,
                                     ob.top if d == 1 else ob.bottom,
                                     dict(top=ob.top, bottom=ob.bottom, ob_id=ob.id)))
                keep.append(ob)
            else:
                if (d == -1 and bar.close > ob.top) or (d == 1 and bar.close < ob.bottom):
                    continue  # breaker failed too
                if not ob.breaker_retested and ((d == -1 and bar.high >= ob.bottom) or (d == 1 and bar.low <= ob.top)):
                    ob.breaker_retested = True
                    out.append(Event(f"breaker_retest_{tf}m", "breaker_retest", tf, d, bar.end,
                                     ob.bottom if d == -1 else ob.top,
                                     dict(top=ob.top, bottom=ob.bottom, ob_id=ob.id)))
                keep.append(ob)
        self.active = keep
        return out

    def intact(self, direction: int) -> list[OrderBlock]:
        """Blocks of this polarity that price has not closed through (first tap allowed)."""
        return [o for o in self.active if not o.is_breaker and o.direction == direction]
