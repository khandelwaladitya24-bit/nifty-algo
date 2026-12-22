"""Intraday regime labels, recomputed every minute after the opening range.

  trend_up / trend_down  clean directional move: efficiency ratio high, price beyond the
                         opening range and on one side of the average price
  range                  low efficiency, price back inside a normal-width opening range
  chop                   low efficiency AND an unusually wide opening range (whipsaw)
  unclear                everything else -- most strategies stand aside
  pre_or                 opening range not finished yet

Thresholds are TRANSLATED guesses. Validate them the same way as the SMC
events: label history, then check what each label is followed by.
"""
from __future__ import annotations

from .market import MarketState


class RegimeClassifier:
    def __init__(self, er_window: int = 30, er_trend: float = 0.30, er_range: float = 0.20,
                 narrow_or_mult: float = 1.2, wide_or_mult: float = 1.5):
        self.er_window, self.er_trend, self.er_range = er_window, er_trend, er_range
        self.narrow_or_mult, self.wide_or_mult = narrow_or_mult, wide_or_mult

    def classify(self, s: MarketState) -> tuple[str, dict]:
        if not s.or_done:
            return "pre_or", {}
        c = s.last.close
        er = s.efficiency_ratio(self.er_window)
        med = s.median_or_width
        w = s.or_width
        f = dict(er=er, or_width=w, median_or=med, avg_price=s.avg_price, close=c)
        if er is None:
            return "unclear", f
        if er >= self.er_trend and c > s.or_high and c > s.avg_price:
            return "trend_up", f
        if er >= self.er_trend and c < s.or_low and c < s.avg_price:
            return "trend_down", f
        if er <= self.er_range:
            if med is not None and w > self.wide_or_mult * med:
                return "chop", f
            if s.or_low <= c <= s.or_high and (med is None or w <= self.narrow_or_mult * med):
                return "range", f
        return "unclear", f
