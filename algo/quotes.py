"""Where option prices come from.

  SimQuoteSource   replay mode without option data: prices every strike off NIFTY
                   spot with Black-76, an IV that rises when the market falls,
                   a put skew, and a bid-ask spread. Good enough to exercise the
                   whole machine; NOT good enough to judge option P&L.
                   For real conclusions, replay real option prices or forward-test.
  LiveQuoteSource  thin wrapper over the broker's streaming quote cache.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from datetime import date, datetime

from smc_engine.types import Bar

from .config import AlgoConfig
from .instruments import OptionContract
from .market import Quote
from .pricing import black76, business_year_frac


class QuoteSource(ABC):
    @abstractmethod
    def quote(self, contract: OptionContract) -> Quote | None: ...

    def update(self, bar: Bar, vix: float | None = None) -> None:
        """Called once per spot minute. Live sources can ignore it."""


def _round_down(x: float, tick: float) -> float:
    return math.floor(x / tick + 1e-9) * tick


def _round_up(x: float, tick: float) -> float:
    return math.ceil(x / tick - 1e-9) * tick


class SimQuoteSource(QuoteSource):
    def __init__(self, cfg: AlgoConfig):
        self.cfg = cfg
        self.spot: float | None = None
        self.now: datetime | None = None
        self.session: date | None = None
        self.day_open: float | None = None
        self.base_iv = cfg.sim_iv

    def update(self, bar: Bar, vix: float | None = None) -> None:
        if bar.session != self.session:
            self.session, self.day_open = bar.session, bar.open
        if vix is not None and vix > 0:
            self.base_iv = vix / 100.0
        self.spot, self.now = bar.close, bar.end

    def iv(self, K: float, F: float, spot: float) -> float:
        c = self.cfg
        level = self.base_iv * math.exp(-c.sim_iv_spot_beta * (spot / self.day_open - 1.0))
        return min(max(level - c.sim_iv_skew * math.log(K / F), 0.05), 1.5)

    def fair(self, contract: OptionContract, spot: float, now: datetime) -> float:
        c = self.cfg
        T = business_year_frac(now, contract.expiry, c.session_start, c.session_end, c.holidays,
                               c.sim_overnight_weight)
        F = spot * math.exp(c.risk_free * T)
        return black76(F, contract.strike, T, c.risk_free, self.iv(contract.strike, F, spot), contract.right)

    def quote_at(self, contract: OptionContract, spot: float, now: datetime) -> Quote:
        c, tick = self.cfg, self.cfg.tick
        px = self.fair(contract, spot, now)
        half = c.spread_mult * max(c.sim_min_spread, c.sim_rel_spread * px) / 2
        bid = max(tick, _round_down(px - half, tick))
        ask = max(bid + tick, _round_up(px + half, tick))
        return Quote(contract, round(bid, 2), round(ask, 2), now)

    def quote(self, contract: OptionContract) -> Quote | None:
        if self.spot is None:
            return None
        return self.quote_at(contract, self.spot, self.now)

    def bar_extremes(self, contract: OptionContract, bar: Bar) -> dict:
        """Best ask / best bid reached inside a spot bar (option price is monotonic in spot)."""
        t = bar.end
        q_open = self.quote_at(contract, bar.open, t)
        q_hi = self.quote_at(contract, bar.high, t)
        q_lo = self.quote_at(contract, bar.low, t)
        if contract.right == "CE":
            return dict(open=q_open, min_ask=q_lo.ask, max_bid=q_hi.bid)
        return dict(open=q_open, min_ask=q_hi.ask, max_bid=q_lo.bid)


class QuoteCache(QuoteSource):
    """Latest streamed quote per contract (paper trading on live data, or a live adapter's cache)."""

    def __init__(self, max_age_sec: float = 15.0):
        self._q: dict[OptionContract, Quote] = {}
        self.max_age_sec = max_age_sec
        self.now: datetime | None = None

    def put(self, q: Quote) -> None:
        self._q[q.contract] = q
        self.now = q.ts

    def quote(self, contract: OptionContract) -> Quote | None:
        q = self._q.get(contract)
        if q is None or (self.now and (self.now - q.ts).total_seconds() > self.max_age_sec):
            return None          # stale quotes are treated as missing: no trading on old prices
        return q
