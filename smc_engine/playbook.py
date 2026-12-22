"""The six-step playbook as a causal, bar-by-bar engine.

Feed it 1-minute bars in time order (`on_minute`). It builds 5M / 15M / 1H bars,
runs every detector, and walks each setup through the playbook:

  1. pre-market map    PDH/PDL, EQH/EQL, round numbers, 15M OBs/FVGs, SMAs, Fib grid
  2. opening noise     entries are blocked before 9:30 (setups may still arm)
  3. location          A fib_pullback    : 15M grid locked, price in 0.5-0.65 (+ OB/FVG/SMA confluence)
                       B sweep_reclaim   : 5M wick through PDH/PDL/EQH/EQL, body closes back
                       C breakout_retest : 15M body close through a level, then a 5M retest that holds
  4. 5M confirmation   rejection / reclaim candle closing in the trade direction
  5. 1M trigger        1M close through the last micro swing (CHOCH) -> 1M FVG forms
                       within 3 bars -> limit entry on the FVG retest
  6. stop              2.5 pts beyond the 5M reaction wick
     + go/no-go gates  time window, stop size, R:R >= 2 to the first obstacle, cooldown

Every intermediate step is emitted as an Event so the event study can show
where setups die (the "funnel"). Interpretation choices that go beyond the
PDF are listed in README.md.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import count

import pandas as pd

from .bars import ATR, SMA, BarAggregator, iter_minute_bars
from .config import SMCConfig
from .fib import LOCKED, FibGrid
from .liquidity import LiquidityMap, SweepDetector
from .structure import StructureTracker, SwingDetector
from .types import Bar, Event
from .zones import FVGTracker, OrderBlockTracker, find_fvg

_tids = count(1)
CONTINUATION = ("fib_pullback", "breakout_retest")


@dataclass
class Trigger:
    id: int
    setup: str
    direction: int
    created_at: datetime
    expires_at: datetime
    wick: float
    stop: float
    fallback_level: float
    ref_close: float
    ctx: dict
    htf_trend: int
    phase: str = "choch"
    used_pivot_time: datetime | None = None
    used_fallback: bool = False
    choch_seq: int | None = None
    choch_time: datetime | None = None
    choch_level: float | None = None
    fvg: tuple[float, float] | None = None
    fvg_seq: int | None = None
    fvg_time: datetime | None = None


class SMCEngine:
    def __init__(self, cfg: SMCConfig | None = None):
        cfg = cfg or SMCConfig()
        self.cfg = cfg
        htf = tuple(sorted(cfg.higher_timeframes))
        assert {5, 15, 60} <= set(htf), "engine needs 5, 15 and 60 minute timeframes"
        self.aggs = {tf: BarAggregator(tf, cfg.session_start, cfg.session_end) for tf in htf}
        self.atr = {tf: ATR(cfg.atr_period, cfg.atr_exclude_overnight_gap) for tf in (1, *htf)}
        self.swings = {tf: SwingDetector(tf, cfg.swing_n.get(tf, 2)) for tf in (1, *htf)}
        self.structure = {tf: StructureTracker(tf, cfg.bar_history) for tf in htf}
        self.fvgs = {tf: FVGTracker(tf, cfg) for tf in (5, 15)}
        self.obs15 = OrderBlockTracker(15, cfg)
        self.sma15 = {p: SMA(p) for p in cfg.sma_periods}
        self.liq = LiquidityMap(cfg)
        self.sweeps15 = SweepDetector(15, self.liq, cfg)
        self.sweeps5 = SweepDetector(5, self.liq, cfg, kinds=cfg.setup_level_kinds)
        self.fib = FibGrid(cfg, 15)
        self.triggers: list[Trigger] = []
        self.retest_cands: list[dict] = []
        self.m1: deque[Bar] = deque(maxlen=3)
        self.session = None
        self._fib_flags: dict[tuple, set] = {}
        self._arms: Counter = Counter()
        self._last_signal: datetime | None = None
        self._seq15 = -1

    # ------------------------------------------------------------------
    def run(self, df: pd.DataFrame) -> list[Event]:
        out: list[Event] = []
        for b in iter_minute_bars(df):
            out += self.on_minute(b)
        return out

    def on_minute(self, b: Bar) -> list[Event]:
        out: list[Event] = []
        if b.session != self.session:
            if self.session is not None:
                if self.cfg.strict_incomplete_bars:    # yesterday's open bar never meets today's levels
                    for tf in sorted(self.aggs, reverse=True):
                        for hb in self.aggs[tf].flush(b.end):
                            out += self._on_htf_bar(hb)
                for t in self.triggers:
                    out.append(self._tev("trigger_cancelled", t, b.start, t.ref_close, reason="session_end"))
            self.session = b.session
            self.triggers, self.retest_cands = [], []
            self.m1.clear()
        self.liq.on_minute(b)

        atr1 = self.atr[1].update(b)
        self.swings[1].update(b)
        self.m1.append(b)
        out += self._update_triggers(b, atr1)

        done = {tf: agg.update(b) for tf, agg in self.aggs.items()}
        for tf in sorted(done, reverse=True):          # 60 -> 15 -> 5: 5M sees fresh 15M context
            for hb in done[tf]:
                out += self._on_htf_bar(hb)
        return out

    # ------------------------------------------------------------------
    def _on_htf_bar(self, bar: Bar) -> list[Event]:
        tf, cfg, out = bar.tf, self.cfg, []
        atr = self.atr[tf].update(bar)
        st = self.structure[tf]
        for sw in self.swings[tf].update(bar):
            st.on_swing(sw)
            if tf == 15:
                out += self.liq.on_swing(sw, st.bars, bar.close, bar.end)
                if cfg.sr_touches:
                    self.liq.on_touch(sw, bar.close, bar.end)
            if tf in cfg.swing_level_tfs:
                self.liq.on_level_swing(sw, bar.end)
        breaks = st.update(bar)
        out += breaks
        if tf in self.fvgs:
            gaps = self.fvgs[tf].update(bar, atr)
            out += gaps
            if tf == cfg.fvg_level_tf:
                for e in gaps:
                    if e.kind == "fvg_created":
                        self.liq.on_gap(e.direction, e.meta["top"], e.meta["bottom"], bar.end)

        if tf == 15:
            self._seq15 = bar.seq
            out += self.obs15.update(bar)
            for brk in breaks:
                out += self.obs15.on_break(brk, st.bars, atr)
            for s in self.sma15.values():
                s.update(bar.close)
            sweeps = self.sweeps15.update(bar)
            out += sweeps
            out += self.fib.update(bar, breaks, st.bars)
            for e in sweeps:
                if e.kind == "breakout" and e.meta["level_kind"] in cfg.setup_level_kinds:
                    self.retest_cands.append(dict(level=e.price, direction=e.direction, created_at=bar.end,
                                                  seq=bar.seq, level_kind=e.meta["level_kind"]))
            self.retest_cands = [c for c in self.retest_cands
                                 if bar.seq - c["seq"] <= cfg.breakout_retest_expiry_bars]
        elif tf == 5:
            out += self._fib_touch_events(bar)
            out += self._setups_on_5m(bar)
        return out

    # -- step 3/4 events on the 5M chart -----------------------------------
    def _fib_touch_events(self, bar: Bar) -> list[Event]:
        g, cfg = self.fib, self.cfg
        if g.state != LOCKED or bar.start < g.locked_at:
            return []
        flags = self._fib_flags.setdefault((g.grid_id, g.pullback_id), set())
        d = g.direction
        depth = g.depth(bar.low if d == 1 else bar.high)
        out = []
        if "idm" not in flags and depth >= cfg.fib_idm[0]:
            flags.add("idm")
            out.append(Event("fib_idm_touch_5m", "fib_idm_touch", 5, d, bar.end, g.level(cfg.fib_idm[0]),
                             g.snapshot()))
        if "def" not in flags and cfg.fib_defense[0] <= depth <= cfg.fib_invalidation:
            flags.add("def")
            closed_back = (bar.close > g.level(cfg.fib_defense[1])) if d == 1 else (bar.close < g.level(cfg.fib_defense[1]))
            out.append(Event("fib_defense_entry_5m", "fib_defense_entry", 5, d, bar.end,
                             g.level(cfg.fib_defense[0]), {**g.snapshot(), "closed_back": closed_back}))
        return out

    def _setups_on_5m(self, bar: Bar) -> list[Event]:
        cfg, g, out = self.cfg, self.fib, []
        # A. Fibonacci defense-zone pullback
        if "fib_pullback" in cfg.setups_enabled and g.state == LOCKED and bar.start >= g.locked_at:
            d = g.direction
            l50, l65, l786 = g.level(cfg.fib_defense[0]), g.level(cfg.fib_defense[1]), g.level(cfg.fib_invalidation)
            if d == 1:
                ok = bar.low <= l50 and bar.low > l786 and bar.close > l50 and self._rejection(bar, d)
            else:
                ok = bar.high >= l50 and bar.high < l786 and bar.close < l50 and self._rejection(bar, d)
            key = ("fib", g.grid_id, g.pullback_id)
            if ok and self._arms[key] < cfg.max_arms_per_pullback:
                self._arms[key] += 1
                conf = self._confluence(d, min(l50, l65), max(l50, l65))
                ctx = dict(setup="fib_pullback", confluence="+".join(conf) or "none",
                           fib_origin=g.origin, fib_extreme=g.extreme, grid_id=g.grid_id,
                           pullback_id=g.pullback_id)
                if cfg.fib_requires_confluence and not conf:
                    out.append(Event("setup_rejected_fib_pullback", "setup_rejected", 5, d, bar.end,
                                     bar.close, {**ctx, "reason": "no_confluence"}))
                else:
                    out += self._arm(bar, "fib_pullback", d, bar.low if d == 1 else bar.high, ctx)

        # B. sweep-and-reclaim of a 15M liquidity pool, judged on the 5M chart
        for e in self.sweeps5.update(bar):
            if e.kind != "sweep" or "sweep_reclaim" not in cfg.setups_enabled:
                continue
            d = e.direction
            ctx = dict(setup="sweep_reclaim", level_kind=e.meta["level_kind"], level=e.price)
            # the sweep itself guarantees the body closed back across the level
            if cfg.strict_incomplete_bars and self._late(bar):
                out.append(Event("setup_rejected_sweep_reclaim", "setup_rejected", 5, d, bar.end,
                                 bar.close, {**ctx, "reason": "incomplete_bar"}))
            elif cfg.trend_tf and self.structure[cfg.trend_tf].trend != d:      # rulebook v3: with the 15M trend only
                out.append(Event("setup_rejected_sweep_reclaim", "setup_rejected", 5, d, bar.end,
                                 bar.close, {**ctx, "reason": "against_trend"}))
            elif self._rejection(bar, d):
                out += self._arm(bar, "sweep_reclaim", d, e.meta["wick"], ctx)
                if cfg.sweep_entry == "5m_close":      # rulebook v2: no 1M trigger, enter at this bar's close
                    t = self.triggers.pop()
                    out += self._fill(t, bar, bar.close, tod=bar.end.time(), end_inclusive=True)
            else:
                out.append(Event("setup_rejected_sweep_reclaim", "setup_rejected", 5, d, bar.end,
                                 bar.close, {**ctx, "reason": "weak_rejection_wick"}))

        # C. 15M breakout + 5M retest that holds (polarity flip)
        if "breakout_retest" in cfg.setups_enabled:
            tol, keep = cfg.breakout_retest_tolerance, []
            for c in self.retest_cands:
                if bar.end <= c["created_at"]:
                    keep.append(c)
                    continue
                L, d = c["level"], c["direction"]
                failed = bar.close < L - tol if d == 1 else bar.close > L + tol
                held = (bar.low <= L + tol and bar.close > L) if d == 1 else \
                       (bar.high >= L - tol and bar.close < L)
                held = held and self._rejection(bar, d)
                if failed:
                    continue
                if held:
                    ctx = dict(setup="breakout_retest", level_kind=c["level_kind"], level=L)
                    out += self._arm(bar, "breakout_retest", d, bar.low if d == 1 else bar.high, ctx)
                    continue
                keep.append(c)
            self.retest_cands = keep
        return out

    def _late(self, bar: Bar) -> bool:
        """The bar's last minute is missing, so its close was only learned after its scheduled end."""
        close_time = datetime.combine(bar.session, self.cfg.session_end)
        return bar.end > min(bar.start + timedelta(minutes=bar.tf), close_time)

    def _rejection(self, bar: Bar, d: int) -> bool:
        """Step 4: a clear rejection wick on the side of the trade (+ optional candle colour)."""
        rng = bar.high - bar.low
        if rng <= 0:
            return False
        wick = (bar.body_low - bar.low) if d == 1 else (bar.high - bar.body_high)
        need, tol = self.cfg.rejection_wick_min_frac, self.cfg.price_tolerance
        ok = wick / rng >= need or (tol > 0 and wick >= need * rng - tol)
        if self.cfg.require_trend_colored_body:
            ok = ok and (bar.is_bull if d == 1 else bar.is_bear)
        return ok

    def _confluence(self, d: int, lo: float, hi: float) -> list[str]:
        flags = []
        if any(o.bottom <= hi and o.top >= lo for o in self.obs15.intact(d)):
            flags.append("ob15")
        if any(f.direction == d and f.bottom <= hi and f.top >= lo for f in self.fvgs[15].active):
            flags.append("fvg15")
        tol = self.cfg.confluence_sma_tolerance
        for p, s in self.sma15.items():
            if s.value is not None and lo - tol <= s.value <= hi + tol:
                flags.append(f"sma{p}")
        return flags

    def _arm(self, bar: Bar, setup: str, d: int, wick: float, ctx: dict) -> list[Event]:
        cfg = self.cfg
        t = Trigger(next(_tids), setup, d, bar.end, bar.end + timedelta(minutes=cfg.trigger_timeout_min),
                    wick, wick - d * cfg.stop_buffer_points, bar.high if d == 1 else bar.low,
                    bar.close, ctx, self.structure[60].trend)
        self.triggers.append(t)
        return [Event(f"setup_confirmed_{setup}", "setup_confirmed", 5, d, bar.end, bar.close,
                      {**ctx, "wick": wick, "stop": t.stop, "trigger_id": t.id})]

    # -- step 5/6: the 1-minute trigger -------------------------------------
    def _tev(self, kind: str, t: Trigger, when: datetime, price: float, **meta) -> Event:
        return Event(f"{kind}_{t.setup}", kind, 1, t.direction, when, price,
                     {**t.ctx, "trigger_id": t.id, **meta})

    def _micro_level(self, t: Trigger, bar_start: datetime) -> tuple[float, datetime] | None:
        """Latest unbroken 1M swing in the trade direction that was ALREADY CONFIRMED when this bar
        opened: a swing with n bars each side exists only after its n-th right-hand bar has closed
        (sw.confirmed_at <= bar_start), so the bar being judged can never confirm its own level."""
        d = t.direction
        pivots = self.swings[1].highs if d == 1 else self.swings[1].lows
        earliest = t.created_at - timedelta(minutes=self.cfg.micro_swing_lookback_min)
        for sw in reversed(pivots):
            if sw.confirmed_at > bar_start:
                continue
            if sw.bar_start < earliest:
                break
            if t.used_pivot_time is not None and sw.bar_start <= t.used_pivot_time:
                break
            if (sw.price - t.ref_close) * d > 0:      # must still be unbroken at confirmation
                return sw.price, sw.bar_start
        return None

    def _update_triggers(self, b: Bar, atr1: float) -> list[Event]:
        out, alive = [], []
        for t in self.triggers:
            evs, finished = self._step(t, b, atr1)
            out += evs
            if not finished:
                alive.append(t)
        self.triggers = alive
        return out

    def _step(self, t: Trigger, b: Bar, atr1: float) -> tuple[list[Event], bool]:
        cfg, d, now = self.cfg, t.direction, b.end
        if cfg.deadline_covers_retest and now > t.expires_at:
            # rulebook v1: ONE deadline -- the retest close (the signal) must come within the timeout too
            return [self._tev("trigger_cancelled", t, now, b.close, reason="expired")], True
        if t.phase == "retest" and b.seq > t.fvg_seq:
            top, bot = t.fvg
            touch = b.low <= top if d == 1 else b.high >= bot
            if touch and cfg.retest_mode == "close_confirm":
                # rulebook v1: decided at this bar's CLOSE. Touch = the bar trades into the gap
                # (low <= top for a bullish gap). It must not have hit the stop and must not
                # close through the gap's far edge; the spot reference is the close.
                if (b.low <= t.stop) if d == 1 else (b.high >= t.stop):
                    return [self._tev("trigger_cancelled", t, now, b.close, reason="stop_hit_before_entry")], True
                if (b.close < bot) if d == 1 else (b.close > top):
                    t.phase = "choch"
                    return [self._tev("trigger_reset", t, now, b.close, reason="fvg_failed")], False
                return self._fill(t, b, b.close, retest_low=b.low, retest_high=b.high), True
            if touch:
                limit = top if d == 1 else bot
                fill = min(b.open, limit) if d == 1 else max(b.open, limit)
                return self._fill(t, b, fill), True
        stop_hit = b.low <= t.stop if d == 1 else b.high >= t.stop
        if stop_hit:
            return [self._tev("trigger_cancelled", t, now, b.close, reason="stop_hit_before_entry")], True
        if now > t.expires_at:
            return [self._tev("trigger_cancelled", t, now, b.close, reason="expired")], True

        out: list[Event] = []
        if t.phase == "retest":
            top, bot = t.fvg
            failed = b.close < bot if d == 1 else b.close > top
            if failed or b.seq - t.fvg_seq > cfg.retest_timeout_bars:
                t.phase = "choch"
                out.append(self._tev("trigger_reset", t, now, b.close,
                                     reason="fvg_failed" if failed else "no_retest"))
            return out, False

        if t.phase == "choch":
            lv = self._micro_level(t, b.start)
            if lv is None and not t.used_fallback:
                lv = (t.fallback_level, None)
            if lv is not None and (b.close - lv[0]) * d > 0:
                t.phase, t.choch_seq, t.choch_time, t.choch_level = "fvg", b.seq, now, lv[0]
                if lv[1] is None:
                    t.used_fallback = True
                else:
                    t.used_pivot_time = lv[1]
                out.append(self._tev("trigger_choch", t, now, lv[0],
                                     micro_level="fallback_5m_extreme" if lv[1] is None else "1m_swing"))

        if t.phase == "fvg":
            if b.seq - t.choch_seq > cfg.fvg1_window_bars:
                t.phase = "choch"
                out.append(self._tev("trigger_reset", t, now, b.close, reason="no_1m_fvg"))
            elif len(self.m1) == 3:
                f = find_fvg(self.m1[0], self.m1[2], d, max(cfg.fvg1_min_points, cfg.fvg1_min_atr * atr1))
                if f is not None:
                    t.phase, t.fvg, t.fvg_seq, t.fvg_time = "retest", f, b.seq, now
                    out.append(self._tev("trigger_fvg", t, now, f[0] if d == 1 else f[1],
                                         fvg_top=f[0], fvg_bottom=f[1]))
        return out, False

    def _fill(self, t: Trigger, b: Bar, fill: float, tod=None, end_inclusive: bool = False, **extra) -> list[Event]:
        """tod: the time judged against the entry window (default: the minute's start); end_inclusive: a window
        end equal to tod still counts (rulebook v2: the 5M setup bar closes at or before 14:30)."""
        cfg, d = self.cfg, t.direction
        tod = tod or b.start.time()
        risk = (fill - t.stop) * d
        obstacle, okind = self._first_obstacle(d, fill)
        rr = (obstacle - fill) * d / risk if (obstacle is not None and risk > 0) else float("inf")
        target1 = obstacle if obstacle is not None else fill + d * 2 * risk
        reason = None
        if not any((s <= tod <= e if end_inclusive else s <= tod < e) and t.setup in setups
                   for s, e, setups in cfg.entry_windows):
            reason = "outside_window"
        elif risk > cfg.max_stop_points:
            reason = "stop_too_wide"
        elif risk < cfg.min_stop_points:
            reason = "stop_too_tight"
        elif rr < cfg.min_rr:
            reason = "rr_too_low"
        elif cfg.require_htf_alignment and t.htf_trend != d:
            reason = "htf_misaligned"
        elif self._last_signal and b.end - self._last_signal < timedelta(minutes=cfg.signal_cooldown_min):
            reason = "cooldown"
        meta = dict(entry=fill, stop=t.stop, risk=risk, target1=target1, rr=rr, obstacle_kind=okind,
                    entry_minute=b.start, confirm_time=t.created_at, choch_time=t.choch_time,
                    fvg_time=t.fvg_time, htf_trend=t.htf_trend, weekday=b.start.strftime("%a"),
                    fvg_top=t.fvg[0] if t.fvg else None, fvg_bottom=t.fvg[1] if t.fvg else None,
                    choch_level=t.choch_level, retest_mode=cfg.retest_mode, **extra)
        if reason:
            return [self._tev("signal_skipped", t, b.end, fill, reason=reason, **meta)]
        self._last_signal = b.end
        return [self._tev("signal", t, b.end, fill, **meta)]

    def _first_obstacle(self, d: int, px: float) -> tuple[float | None, str | None]:
        cands: list[tuple[float, str]] = []
        g = self.fib
        if g.state != "none" and g.direction == d and (g.extreme - px) * d > 0:
            cands.append((g.extreme, "fib_0.0"))
        for lv in self.liq.active(("PDH", "PDL", "EQH", "EQL")):
            if 15 not in lv.broken_tfs and (lv.price - px) * d > 0:
                cands.append((lv.price, lv.kind))
        for o in self.obs15.intact(-d):
            edge = o.bottom if d == 1 else o.top
            if (edge - px) * d > 0:
                cands.append((edge, "ob15"))
        for f in self.fvgs[15].active:
            if f.direction == -d:
                edge = f.bottom if d == 1 else f.top
                if (edge - px) * d > 0:
                    cands.append((edge, "fvg15"))
        s200 = self.sma15.get(200)
        if s200 is not None and s200.value is not None and (s200.value - px) * d > 0:
            cands.append((s200.value, "sma200"))
        if not cands:
            return None, None
        return min(cands, key=lambda c: abs(c[0] - px))
