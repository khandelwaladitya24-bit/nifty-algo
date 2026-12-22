"""Async shell for paper-live and live trading.

The engine core is synchronous and identical to replay. This module adds the
I/O around it:
  * a market-data loop: spot ticks -> 1-minute bars -> engine.on_spot_bar();
    option quotes -> quote cache (and paper fills when paper trading)
  * a 1-second timer: OMS chasing in seconds, bar closing on time, stale-data watchdog
  * reconciliation: journal vs broker positions at start-up and every `reconcile_every_sec`
    (two mismatches in a row -> no new entries, critical alert; a human decides)
  * feed failure: no spot tick for `stale_after_sec` -> no new entries; still nothing after
    `flatten_after_feed_loss_sec` with a position open -> flatten and halt for the day;
    the feed raising or ending mid-session counts as a failure
  * optional QuoteRecorder (every tick and quote to disk) and AuditLog (hash-chained JSONL)
  * live money is refused unless the rulebook enables it (v1: it does not)

`feed` is any async iterator yielding ("spot", ts, ltp) or ("quote", Quote).
A broker adapter (brokers/live_template.py) turns its websocket into that shape.
"""
from __future__ import annotations

import asyncio
import os
import time as _time
from datetime import datetime, timedelta

from smc_engine.types import Bar

from .events import RiskEvent


class MinuteBarBuilder:
    def __init__(self, session_start, session_end):
        self.session_start, self.session_end = session_start, session_end
        self._cur: dict | None = None
        self._seq = 0

    def on_tick(self, ts: datetime, px: float) -> Bar | None:
        if not (self.session_start <= ts.time() < self.session_end):
            return None
        start = ts.replace(second=0, microsecond=0)
        done = None
        if self._cur and self._cur["start"] != start:
            done = self._close()
        if self._cur is None:
            self._cur = dict(start=start, o=px, h=px, l=px, c=px)
        else:
            c = self._cur
            c["h"], c["l"], c["c"] = max(c["h"], px), min(c["l"], px), px
        return done

    def close_if_due(self, now: datetime) -> Bar | None:
        if self._cur and now >= self._cur["start"] + timedelta(minutes=1):
            return self._close()
        return None

    def _close(self) -> Bar:
        c = self._cur
        self._cur = None
        self._seq += 1
        return Bar(1, c["start"], c["start"] + timedelta(minutes=1), c["o"], c["h"], c["l"], c["c"],
                   c["start"].date(), self._seq)


class LiveRunner:
    def __init__(self, engine, feed, quote_cache=None, stale_after_sec: float = 10.0, clock=datetime.now,
                 kill_file: str = "KILL", recorder=None, live_enabled: bool = False,
                 reconcile_every_sec: float = 60.0, flatten_after_feed_loss_sec: float = 30.0):
        if getattr(engine.broker, "name", "") != "paper" and not live_enabled:
            raise RuntimeError("live trading is disabled by the rulebook (accounts.live.enabled = false); "
                               "use the PaperBroker on the live feed")
        self.e = engine
        self.recorder = recorder
        self.reconcile_every = reconcile_every_sec
        self.flatten_after = flatten_after_feed_loss_sec
        self._last_reconcile = _time.monotonic()
        self._mismatches = 0
        self._feed_flattened = False
        engine.oms.time_based = True        # chase every 2 s, entry timeout 15 s (rulebook)
        self.kill_file = kill_file
        self._killed = False
        self.feed = feed
        self.cache = quote_cache
        self.stale_after = stale_after_sec
        self.clock = clock
        self.builder = MinuteBarBuilder(engine.cfg.session_start, engine.cfg.session_end)
        self._last_tick = _time.monotonic()
        self._stop = asyncio.Event()

    def reconcile(self, required_misses: int = 1) -> bool:
        """Journal positions must equal broker positions, or nothing new trades."""
        self.e.bus.dispatch()
        mine = self.e.journal.net_positions()
        theirs = {str(c): q for c, q in self.e.broker.positions().items()}
        if mine == theirs:
            self._mismatches = 0
            self.e.bus.publish(RiskEvent(self.clock(), "reconcile_ok", f"positions={mine}"))
            return True
        self._mismatches += 1
        if self._mismatches >= required_misses:
            self.e.risk.halted = "reconcile_mismatch"
            self.e.bus.publish(RiskEvent(self.clock(), "reconcile", f"journal={mine} broker={theirs}",
                                         severity="critical"))
        self.e.bus.dispatch()
        return False

    def feed_failed(self, why: str) -> None:
        now = self.clock()
        if not self.e.risk.halted:
            self.e.risk.halted = f"feed_failure:{why}"
        self.e.bus.publish(RiskEvent(now, "feed_failure", why, severity="critical"))
        if self.e.portfolio.open_trades() and not self._feed_flattened:
            self._feed_flattened = True
            self.e.flatten_all("feed_lost")
        self.e.bus.dispatch()

    async def run(self) -> None:
        self.reconcile()
        await asyncio.gather(self._market_loop(), self._timer_loop())

    def stop(self) -> None:
        self._stop.set()

    async def _market_loop(self) -> None:
        try:
            async for msg in self.feed:
                if msg[0] == "spot":
                    _, ts, px = msg
                    self._last_tick = _time.monotonic()
                    if self.recorder:
                        self.recorder.on_spot(ts, px)
                    self.e.check_pending_entries(px)      # abandon an entry once spot ran 0.5R or hit the stop
                    bar = self.builder.on_tick(ts, px)
                    if bar:
                        self.e.on_spot_bar(bar)
                elif msg[0] == "quote":
                    q = msg[1]
                    if self.recorder:
                        self.recorder.on_quote(q)
                    if self.cache is not None:
                        self.cache.put(q)
                    if hasattr(self.e.broker, "on_quote"):
                        self.e.broker.on_quote(q)
                if self._stop.is_set():
                    break
            else:
                if self.e.cfg.session_start <= self.clock().time() < self.e.cfg.session_end:
                    self.feed_failed("feed ended during the session")
        except Exception as exc:                      # websocket dropped, decode error, ...
            self.feed_failed(f"{type(exc).__name__}: {exc}")
        finally:
            if self.recorder:
                self.recorder.flush()
        self._stop.set()

    async def _timer_loop(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(1.0)
            now = self.clock()
            bar = self.builder.close_if_due(now)
            if bar:
                self.e.on_spot_bar(bar)
            if self.kill_file and not self._killed and os.path.exists(self.kill_file):
                self._killed = True                   # manual kill switch: `touch KILL`
                self.e.risk.permanent_halt = "manual_kill"
                self.e.flatten_all("kill_switch")
            self.e.on_timer(now, _time.monotonic())
            in_session = self.e.cfg.session_start <= now.time() < self.e.cfg.session_end
            silent = _time.monotonic() - self._last_tick
            if in_session and silent > self.stale_after and not self.e.risk.halted:
                self.e.risk.halted = "stale_data"
                self.e.bus.publish(RiskEvent(now, "stale_data", f"no spot tick for {self.stale_after}s",
                                             severity="critical"))
            if in_session and silent > self.flatten_after and self.e.portfolio.open_trades() \
                    and not self._feed_flattened:
                self.feed_failed(f"no spot tick for {silent:.0f}s with a position open")
            if _time.monotonic() - self._last_reconcile >= self.reconcile_every:
                self._last_reconcile = _time.monotonic()
                self.reconcile(required_misses=2)
            self.e.bus.dispatch()
