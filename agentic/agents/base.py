"""Agent base classes and the causal intraday helpers every agent shares.

An agent is an isolated module with its own rulebook file (hashed), status and state.
Strategy agents return `Proposal`s; they never place orders and never call each other.

Replay and live use the same code: `prepare(market)` precomputes anything causal over
the sessions it is given, and `day_proposals(market, i)` returns session i's proposals.
The prefix-invariance test cuts the data at a random minute, re-runs both calls, and
requires identical proposals up to the cut. That is what stops look-ahead.
"""
from __future__ import annotations

import json
from datetime import datetime, time, timedelta

import numpy as np

from ..data import Market, Session, t_
from ..types import Proposal, Status, canonical_hash

ONE_MIN = timedelta(minutes=1)


class StrategyAgent:
    name = "base"

    def __init__(self, rulebook_path: str, overrides: dict | None = None, variant: str | None = None):
        """`overrides` replace rulebook params for a pre-registered variant (config/learning/);
        the variant gets its own name and hash."""
        with open(rulebook_path, encoding="utf-8") as f:
            self.rulebook = json.load(f)
        assert self.rulebook["name"] == type(self).name, (self.rulebook["name"], type(self).name)
        self.family = type(self).name
        self.rulebook_path = rulebook_path
        self.p = {**self.rulebook["params"], **(overrides or {})}
        self.overrides = dict(overrides or {})
        self.name = variant or type(self).name
        # unchanged v1 agents keep their trial-1 hash (so the trial-1 test lock still applies)
        self.rulebook_hash = canonical_hash(self.rulebook) if not self.overrides else \
            canonical_hash({"rulebook": self.rulebook, "overrides": self.overrides})
        self.status = Status.RESEARCH

    @staticmethod
    def pts(market: Market, x: float) -> float:
        """Point-valued params are written for NIFTY; other instruments scale them by `point_scale`."""
        return x * market.inst.raw.get("point_scale", 1.0)

    def prepare(self, market: Market) -> None:
        """Precompute anything causal over all sessions (optional)."""

    def day_proposals(self, market: Market, i: int) -> list[Proposal]:
        raise NotImplementedError

    def _proposal(self, s: Session, k: int, d: int, stop: float, target: float | None, time_exit: str,
                  **tags) -> Proposal:
        return Proposal(self.name, self.rulebook_hash, s.ts[k] + ONE_MIN, k, d, float(s.c[k]), float(stop),
                        None if target is None else float(target), t_(time_exit), 0.5, tags)


class ContextAgent:
    """Describes the market; never proposes trades. Features at bar k use bars <= k only."""
    name = "context"

    def day_features(self, market: Market, i: int) -> dict:
        raise NotImplementedError


# ---------------------------------------------------------------- causal helpers

def minute_of(t: str, session_open: time) -> int:
    x = t_(t)
    return (x.hour * 60 + x.minute) - (session_open.hour * 60 + session_open.minute)


def twap(s: Session) -> np.ndarray:
    """Session-to-date mean typical price at each bar close (VWAP stand-in when there is no volume)."""
    tp = (s.h + s.l + s.c) / 3.0
    return np.cumsum(tp) / np.arange(1, len(tp) + 1)


def atr_wilder(s: Session, n: int = 14) -> np.ndarray:
    """Session-local Wilder ATR on 1M bars; the first bar uses H-L (overnight gap excluded)."""
    tr = np.empty(len(s))
    tr[0] = s.h[0] - s.l[0]
    pc = s.c[:-1]
    tr[1:] = np.maximum.reduce([s.h[1:] - s.l[1:], np.abs(s.h[1:] - pc), np.abs(s.l[1:] - pc)])
    out = np.empty(len(s))
    out[0] = tr[0]
    for k in range(1, len(s)):
        out[k] = out[k - 1] + (tr[k] - out[k - 1]) / n if k >= n else tr[: k + 1].mean()
    return out


def five_minute_bars(s: Session, start_minute: int = 0):
    """Session-anchored 5M bars: yields (last_idx, first_idx, o, h, l, c) when the bucket's last
    minute (minute % 5 == 4) closes. A bucket whose last minute is missing is skipped: knowing it
    had ended would need the next bar, so emitting it at its last present bar would be look-ahead."""
    bucket = s.minute // 5
    k0 = 0
    for k in range(len(s)):
        if k > 0 and bucket[k] != bucket[k - 1]:
            k0 = k
        if s.minute[k] % 5 != 4:
            continue
        if s.minute[k0] >= start_minute:
            yield k, k0, s.o[k0], s.h[k0:k + 1].max(), s.l[k0:k + 1].min(), s.c[k]


def decision_minute(s: Session, k: int) -> int:
    """Minutes after the open at which bar k closes."""
    return int(s.minute[k]) + 1
