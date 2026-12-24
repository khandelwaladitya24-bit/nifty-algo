"""Context agents C1, C3, C4: features only, never trades.

C1 regime      per-bar label from the repo's RegimeClassifier rules (algo/regime.py), computed
               causally: trend_up / trend_down / range / chop / unclear / pre_or
C3 volatility  yesterday's 20-day realised volatility and its percentile within the trailing
               250 sessions (India VIX is not in this dataset; add it as a column to use it)
C4 calendar    expiry day, days to the traded expiry, gap day, weekday
C2 (gamma proxy) and C5 (options flow) need the OI panel; they are in the catalogue for P3.
"""
from __future__ import annotations

import numpy as np

from ..data import Market
from .base import ContextAgent, twap


class RegimeAgent(ContextAgent):
    name = "regime"

    def __init__(self, er_window: int = 30, er_trend: float = 0.30, er_range: float = 0.20,
                 narrow_or_mult: float = 1.2, wide_or_mult: float = 1.5, or_minutes: int = 15):
        self.er_window, self.er_trend, self.er_range = er_window, er_trend, er_range
        self.narrow, self.wide, self.or_minutes = narrow_or_mult, wide_or_mult, or_minutes

    def labels(self, market: Market, i: int) -> list[str]:
        s = market.sessions[i]
        med = market.daily.prev_or_width_med20.iloc[i]
        tw = twap(s)
        out = []
        orh = orl = None
        for k in range(len(s)):
            if s.minute[k] < self.or_minutes - 1:
                out.append("pre_or")
                continue
            if orh is None:
                idx = np.where(s.minute < self.or_minutes)[0]
                orh, orl = s.h[idx].max(), s.l[idx].min()
            w = orh - orl
            c = s.c[k]
            if k < self.er_window:
                out.append("unclear")
                continue
            path = np.abs(np.diff(s.c[k - self.er_window:k + 1])).sum()
            er = abs(c - s.c[k - self.er_window]) / path if path > 0 else 0.0
            if er >= self.er_trend and c > orh and c > tw[k]:
                out.append("trend_up")
            elif er >= self.er_trend and c < orl and c < tw[k]:
                out.append("trend_down")
            elif er <= self.er_range and med == med and w > self.wide * med:
                out.append("chop")
            elif er <= self.er_range and orl <= c <= orh and (med != med or w <= self.narrow * med):
                out.append("range")
            else:
                out.append("unclear")
        return out

    def day_features(self, market, i):
        return {"regime": self.labels(market, i)}


class VolatilityAgent(ContextAgent):
    name = "volatility"

    def day_features(self, market, i):
        f = market.daily.iloc[i]
        pct = f.rv_pct
        terc = None if pct != pct else ("low" if pct < 1 / 3 else "mid" if pct < 2 / 3 else "high")
        return {"rv20": None if f.rv20 != f.rv20 else float(f.rv20), "rv_tercile": terc}


class CalendarAgent(ContextAgent):
    name = "calendar"

    def __init__(self, chain=None, max_days: int = 9):
        self.chain, self.max_days = chain, max_days

    def day_features(self, market, i):
        s = market.sessions[i]
        f = market.daily.iloc[i]
        out = {"weekday": s.day.strftime("%a"),
               "gap_day": bool(f.prev_close == f.prev_close and (s.o[0] > f.prev_high or s.o[0] < f.prev_low))}
        if self.chain is not None:
            exp = self.chain.expiry_for(s.day, self.max_days)
            out["expiry_day"] = s.day in set(self.chain.expiries)
            out["traded_expiry"] = exp
            out["dte"] = None if exp is None else (exp - s.day).days
        return out
