"""Strategy agents S1-S10. Every number comes from the agent's rulebook in config/agents/.

All of them read the signal series (spot) only. Stops and targets are fixed levels on
that series, set at the signal. See each rulebook's `evidence` field: every one of
these is a hypothesis, not a known edge.
"""
from __future__ import annotations

import os
import warnings

import numpy as np
import pandas as pd

from ..data import Market
from ..types import Proposal
from .base import StrategyAgent, atr_wilder, decision_minute, five_minute_bars, minute_of, twap


class SweepReclaimV1(StrategyAgent):
    """S1: wraps the repo's frozen smc_engine pipeline (rulebook_v1.json), unchanged."""
    name = "sweep_reclaim_v1"

    def prepare(self, market: Market) -> None:
        from algo.rulebook import Rulebook
        from smc_engine.playbook import SMCEngine
        rb = Rulebook.load(self.rulebook["source_rulebook"])
        self.source_hash = rb.hash
        rows = [(t, s.o[k], s.h[k], s.l[k], s.c[k]) for s in market.sessions for k, t in enumerate(s.ts)]
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])
        self.by_day: dict = {}
        for e in SMCEngine(rb.smc_config()).run(df):
            if e.kind != "signal" or e.meta.get("setup") != "sweep_reclaim":
                continue
            self.by_day.setdefault(e.available_at.date(), []).append(e)

    def day_proposals(self, market: Market, i: int) -> list[Proposal]:
        s = market.sessions[i]
        out = []
        index = {t: k for k, t in enumerate(s.ts)}
        for e in self.by_day.get(s.day, []):
            k = index.get(e.available_at - pd.Timedelta(minutes=1))
            if k is None:
                continue
            m, d = e.meta, e.direction
            target = m["entry"] + d * self.p["target_r"] * m["risk"]
            p = self._proposal(s, k, d, m["stop"], target, self.p["time_exit"], level_kind=m.get("level_kind"))
            p.spot_ref = float(m["entry"])   # rulebook: reference = close of the retest bar
            out.append(p)
        return out


class OrbTwapV1(StrategyAgent):
    """S2: 15-minute opening range breakout, confirmed by a 5M close and the session TWAP."""
    name = "orb_twap_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        so = market.inst.session_open
        n_or = p["or_minutes"]
        or_idx = np.where(s.minute < n_or)[0]
        if len(or_idx) < n_or - 2:
            return []
        orh, orl = s.h[or_idx].max(), s.l[or_idx].min()
        mid = (orh + orl) / 2
        tw, atr = twap(s), atr_wilder(s, p["atr_period"])
        lo, hi = minute_of(p["entry_from"], so), minute_of(p["entry_until"], so)
        for k, _, o5, h5, l5, c5 in five_minute_bars(s, start_minute=n_or):
            dm = decision_minute(s, k)
            if dm < lo or dm > hi:
                continue
            buf = p["atr_buffer"] * atr[k]
            for d, ok in ((1, c5 > orh + buf and c5 > tw[k]), (-1, c5 < orl - buf and c5 < tw[k])):
                if ok:
                    r = abs(c5 - mid)
                    if r <= 0:
                        return []
                    tgt = None if p["target_r"] is None else c5 + d * p["target_r"] * r
                    return [self._proposal(s, k, d, mid, tgt, p["time_exit"], or_width=float(orh - orl))]
        return []


class NoiseBandMomentumV1(StrategyAgent):
    """S3: break of the 'noise area' around the open, checked at half-hour marks."""
    name = "noise_band_momentum_v1"

    def prepare(self, market):
        n = len(market.sessions)
        width = 400
        mat = np.full((n, width), np.nan)
        for i, s in enumerate(market.sessions):
            m = s.minute[s.minute < width]
            mat[i, m] = np.abs(s.c[: len(m)] / s.o[0] - 1.0)
        lb = self.p["lookback_days"]
        self.sigma = np.full((n, width), np.nan)
        for i in range(lb, n):
            w = mat[i - lb:i]
            cnt = np.sum(~np.isnan(w), axis=0)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)   # all-NaN minute columns -> NaN, as intended
                self.sigma[i] = np.where(cnt >= lb - 4, np.nanmean(w, axis=0), np.nan)

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        pc = market.daily.prev_close.iloc[i]
        if np.isnan(pc):
            return []
        tw = twap(s)
        o = s.o[0]
        for cm in p["check_minutes"]:
            k = s.idx_at(cm - 1)
            if k is None:
                continue
            sig = self.sigma[i, cm - 1]
            if np.isnan(sig):
                continue
            ub, lb = max(o, pc) * (1 + sig), min(o, pc) * (1 - sig)
            c = s.c[k]
            if c > ub:
                stop = min(max(ub, tw[k]), c - self.pts(market, p["min_stop_points"]))
                return [self._proposal(s, k, 1, stop, None, p["time_exit"], sigma=float(sig))]
            if c < lb:
                stop = max(min(lb, tw[k]), c + self.pts(market, p["min_stop_points"]))
                return [self._proposal(s, k, -1, stop, None, p["time_exit"], sigma=float(sig))]
        return []


class IntradayMomentumV1(StrategyAgent):
    """S4: previous close -> 09:45 return predicts the last half hour."""
    name = "intraday_momentum_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        so = market.inst.session_open
        pc = market.daily.prev_close.iloc[i]
        km = s.idx_at(minute_of(p["measure_at"], so) - 1)
        ke = s.idx_at(minute_of(p["enter_at"], so) - 1)
        if np.isnan(pc) or km is None or ke is None:
            return []
        r = s.c[km] / pc - 1.0
        if abs(r) < p["min_abs_return"]:
            return []
        d = 1 if r > 0 else -1
        ref = s.c[ke]
        return [self._proposal(s, ke, d, ref * (1 - d * p["stop_frac"]), None, p["time_exit"], r_0945=float(r))]


class TwapReversionV1(StrategyAgent):
    """S5: 5M close outside TWAP +/- 2 sigma, then a 1M close back inside -> fade toward TWAP."""
    name = "twap_reversion_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        so = market.inst.session_open
        tw = twap(s)
        dev = s.c - tw
        n = np.arange(1, len(s) + 1)
        sd = np.sqrt(np.maximum(np.cumsum(dev ** 2) / n - (np.cumsum(dev) / n) ** 2, 0))
        lo, hi = minute_of(p["entry_from"], so), minute_of(p["entry_until"], so)
        armed = None   # (direction to trade, expiry minute, extreme so far, first idx)
        five = {k: (k0, h5, l5, c5) for k, k0, _, h5, l5, c5 in five_minute_bars(s)}
        for k in range(len(s)):
            if k + 1 < p["min_bars"]:
                continue
            band = p["band_sigma"] * sd[k]
            if armed is not None:
                d, until, ext = armed
                ext = max(ext, s.h[k]) if d == -1 else min(ext, s.l[k])
                armed = (d, until, ext)
                dm = decision_minute(s, k)
                if dm > until:
                    armed = None
                elif (d == -1 and s.c[k] < tw[k] + band) or (d == 1 and s.c[k] > tw[k] - band):
                    if lo <= dm <= hi:
                        stop = ext - d * self.pts(market, p["stop_buffer_points"])
                        ref = s.c[k]
                        if abs(ref - stop) >= self.pts(market, p["min_r_points"]) and (tw[k] - ref) * d > 0:
                            return [self._proposal(s, k, d, stop, tw[k], p["time_exit"], band=float(band))]
                    armed = None
            if k in five and armed is None:
                k0, h5, l5, c5 = five[k]
                if c5 > tw[k] + band:
                    armed = (-1, decision_minute(s, k) + p["reentry_within_min"], h5)
                elif c5 < tw[k] - band:
                    armed = (1, decision_minute(s, k) + p["reentry_within_min"], l5)
        return []


class _GapBase(StrategyAgent):
    def _first(self, market, i):
        s, p = market.sessions[i], self.p
        f = market.daily.iloc[i]
        if np.isnan(f.prev_close) or np.isnan(f.atr14):
            return None
        gap = s.o[0] - f.prev_close
        if abs(gap) <= p["gap_atr_mult"] * f.atr14:
            return None
        idx = np.where(s.minute < p["first_bar_minutes"])[0]
        if len(idx) == 0 or s.minute[idx[-1]] != p["first_bar_minutes"] - 1:
            return None
        k = idx[-1]
        return s, p, f, gap, k, s.o[0], s.h[idx].max(), s.l[idx].min(), s.c[k]


class GapFadeV1(_GapBase):
    """S6a: gap that the first 15-minute bar starts to close -> fade toward the previous close."""
    name = "gap_fade_v1"

    def day_proposals(self, market, i):
        x = self._first(market, i)
        if x is None:
            return []
        s, p, f, gap, k, o, h, l, c = x
        g = 1 if gap > 0 else -1
        if (c - o) * g >= 0:
            return []
        d = -g
        buf = self.pts(market, p["stop_buffer_points"])
        stop = h + buf if d == -1 else l - buf
        if abs(c - stop) < self.pts(market, p["min_r_points"]) or (f.prev_close - c) * d <= 0:
            return []
        return [self._proposal(s, k, d, stop, f.prev_close, p["time_exit"], gap=float(gap))]


class GapGoV1(_GapBase):
    """S6b: gap that the first 15-minute bar extends -> go with it."""
    name = "gap_go_v1"

    def day_proposals(self, market, i):
        x = self._first(market, i)
        if x is None:
            return []
        s, p, f, gap, k, o, h, l, c = x
        g = 1 if gap > 0 else -1
        if (c - o) * g <= 0:
            return []
        d = g
        buf = self.pts(market, p["stop_buffer_points"])
        stop = l - buf if d == 1 else h + buf
        r = abs(c - stop)
        if r < self.pts(market, p["min_r_points"]):
            return []
        tgt = None if p["target_r"] is None else c + d * p["target_r"] * r
        return [self._proposal(s, k, d, stop, tgt, p["time_exit"], gap=float(gap))]


class NrOrbV1(StrategyAgent):
    """S9: Crabel - breakout of open +/- stretch, only after an NR7 day or an NR4 inside day."""
    name = "nr_orb_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        f = market.daily.iloc[i]
        if not (f.prev_nr7 or (f.prev_nr4 and f.prev_inside)) or np.isnan(f.stretch10):
            return []
        o, st = s.o[0], f.stretch10
        until = minute_of(p["entry_until"], market.inst.session_open)
        for k in range(len(s)):
            if decision_minute(s, k) > until:
                break
            for d, ok in ((1, s.c[k] > o + st), (-1, s.c[k] < o - st)):
                if ok:
                    r = abs(s.c[k] - o)
                    if r < self.pts(market, p["min_r_points"]):
                        return []
                    tgt = None if p["target_r"] is None else s.c[k] + d * p["target_r"] * r
                    return [self._proposal(s, k, d, o, tgt, p["time_exit"], nr7=bool(f.prev_nr7))]
        return []


class IbBreakoutV1(StrategyAgent):
    """S10: first 5M close beyond the 60-minute initial balance."""
    name = "ib_breakout_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        ib = np.where(s.minute < p["ib_minutes"])[0]
        if len(ib) < p["ib_minutes"] - 5:
            return []
        ibh, ibl = s.h[ib].max(), s.l[ib].min()
        mid, w = (ibh + ibl) / 2, ibh - ibl
        until = minute_of(p["entry_until"], market.inst.session_open)
        for k, _, o5, h5, l5, c5 in five_minute_bars(s, start_minute=p["ib_minutes"]):
            if decision_minute(s, k) > until:
                break
            for d, ok, edge in ((1, c5 > ibh, ibh), (-1, c5 < ibl, ibl)):
                if ok:
                    if abs(c5 - mid) < self.pts(market, p["min_r_points"]):
                        return []
                    return [self._proposal(s, k, d, mid, edge + d * p["extension"] * w, p["time_exit"],
                                           ib_width=float(w))]
        return []


ALL = [SweepReclaimV1, OrbTwapV1, NoiseBandMomentumV1, IntradayMomentumV1, TwapReversionV1,
       GapFadeV1, GapGoV1, NrOrbV1, IbBreakoutV1]


def build_agents(config_dir: str = "config/agents", names: list[str] | None = None) -> list[StrategyAgent]:
    out = []
    for cls in ALL:
        if names is None or cls.name in names:
            out.append(cls(os.path.join(config_dir, f"{cls.name}.json")))
    return out


class First5MomentumV1(StrategyAgent):
    """N1: trade in the direction of the first 5-minute candle."""
    name = "first5_momentum_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        idx = np.where(s.minute < 5)[0]
        if len(idx) < 5 or s.minute[idx[-1]] != 4:
            return []
        k = idx[-1]
        o, h, l, c = s.o[0], s.h[idx].max(), s.l[idx].min(), s.c[k]
        if abs(c - o) < self.pts(market, p["min_body_points"]):
            return []
        d = 1 if c > o else -1
        buf = self.pts(market, p["stop_buffer_points"])
        stop = l - buf if d == 1 else h + buf
        return [self._proposal(s, k, d, stop, None, p["time_exit"], body=float(c - o))]


class IbFailureV1(StrategyAgent):
    """N2: failed initial-balance breakout -> fade toward the IB midpoint."""
    name = "ib_failure_v1"

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        ib = np.where(s.minute < p["ib_minutes"])[0]
        if len(ib) < p["ib_minutes"] - 5:
            return []
        ibh, ibl = s.h[ib].max(), s.l[ib].min()
        mid = (ibh + ibl) / 2
        until = minute_of(p["entry_until"], market.inst.session_open)
        five = {k: (h5, l5, c5) for k, _, _, h5, l5, c5 in five_minute_bars(s, start_minute=p["ib_minutes"])}
        armed = None  # (fade direction, expiry minute, extreme)
        for k in range(len(s)):
            dm = decision_minute(s, k)
            if dm > until + p["reentry_within_min"]:
                break
            if armed is not None:
                d, exp_m, ext = armed
                ext = max(ext, s.h[k]) if d == -1 else min(ext, s.l[k])
                armed = (d, exp_m, ext)
                if dm > exp_m:
                    armed = None
                elif ibl < s.c[k] < ibh:
                    if dm <= until:
                        stop = ext - d * self.pts(market, p["stop_buffer_points"])
                        if abs(s.c[k] - stop) >= self.pts(market, p["min_r_points"]) and (mid - s.c[k]) * d > 0:
                            return [self._proposal(s, k, d, stop, mid, p["time_exit"])]
                    return []
            if armed is None and k in five:
                h5, l5, c5 = five[k]
                if c5 > ibh:
                    armed = (-1, dm + p["reentry_within_min"], h5)
                elif c5 < ibl:
                    armed = (1, dm + p["reentry_within_min"], l5)
        return []


class OiFlowV1(StrategyAgent):
    """N3: first-half-hour option OI flow (put writing vs call writing)."""
    name = "oi_flow_v1"

    def prepare(self, market):
        path = market.inst.raw.get("oi_flow_path")
        self.flow = {}
        if path and os.path.exists(path):
            df = pd.read_csv(path, parse_dates=["day"])
            for r in df.itertuples():
                base = r.pe_a + r.ce_a
                if base > 0:
                    self.flow[r.day.date()] = ((r.pe_b - r.pe_a) - (r.ce_b - r.ce_a)) / base

    def day_proposals(self, market, i):
        s, p = market.sessions[i], self.p
        f = self.flow.get(s.day)
        k = s.idx_at(29)                      # bar 09:44, closes 09:45
        if f is None or k is None or abs(f) < p["theta"]:
            return []
        d = 1 if f > 0 else -1
        ref = s.c[k]
        return [self._proposal(s, k, d, ref * (1 - d * p["stop_frac"]), None, p["time_exit"], oi_flow=float(f))]


ALL_V2 = ALL + [First5MomentumV1, IbFailureV1, OiFlowV1]
FAMILIES = {c.name: c for c in ALL_V2}


def build_variants(grid_path: str = "config/learning/variant_grid_v2.json", config_dir: str = "config/agents",
                   families: list[str] | None = None) -> list[StrategyAgent]:
    """Every pre-registered variant in the grid file, each with its own name and hash."""
    import json
    with open(grid_path, encoding="utf-8") as f:
        grid = json.load(f)["families"]
    out = []
    for fam, overrides in grid.items():
        if families is not None and fam not in families:
            continue
        cls = FAMILIES[fam]
        for j, ov in enumerate(overrides):
            out.append(cls(os.path.join(config_dir, f"{fam}.json"), ov, f"{fam}#{j}"))
    return out
