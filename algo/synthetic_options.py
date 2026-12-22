"""Synthetic 1-minute option candles priced off synthetic spot (tests and demos only).

Lets the stage-2 pipeline (historical option quotes -> fills -> costs -> stats)
run end to end before you have real option data. The numbers mean nothing
about the market.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from .config import AlgoConfig
from .instruments import atm_strike, weekly_expiry
from .pricing import business_year_frac
from .reference import expiry_weekday_on


def _ncdf(x: np.ndarray) -> np.ndarray:
    # Abramowitz-Stegun 7.1.26 erf (abs error < 1.5e-7): no scipy needed
    z = np.abs(x) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * z)
    y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * np.exp(-z * z)
    return 0.5 * (1 + np.sign(x) * y)


def _b76(F, K, T, r, sig, call: bool):
    sd = sig * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    df = np.exp(-r * T)
    if call:
        return df * (F * _ncdf(d1) - K * _ncdf(d2))
    return df * (K * _ncdf(-d2) - F * _ncdf(-d1))


def option_candles(spot: pd.DataFrame, cfg: AlgoConfig, strikes_each_side: int = 8) -> pd.DataFrame:
    out = []
    for day, g in spot.groupby(spot.ts.dt.date):
        e0 = weekly_expiry(day, expiry_weekday_on(day), cfg.holidays)
        exps = [e0] + ([weekly_expiry(day + timedelta(days=1), expiry_weekday_on(day), cfg.holidays)] if e0 == day else [])
        atm = atm_strike(float(g.open.iloc[0]), cfg.strike_step)
        ks = np.array([atm + i * cfg.strike_step for i in range(-strikes_each_side, strikes_each_side + 1)], float)
        ends = [t.to_pydatetime() + timedelta(minutes=1) for t in g.ts]
        day_open = float(g.open.iloc[0])
        for exp in exps:
            T = np.array([business_year_frac(t, exp, cfg.session_start, cfg.session_end, cfg.holidays,
                                             cfg.sim_overnight_weight) for t in ends])[:, None]
            for right in ("CE", "PE"):
                cols = {}
                for col in ("open", "high", "low", "close"):
                    S = g[col].to_numpy(float)[:, None]
                    F = S * np.exp(cfg.risk_free * T)
                    lvl = cfg.sim_iv * np.exp(-cfg.sim_iv_spot_beta * (S / day_open - 1))
                    iv = np.clip(lvl - cfg.sim_iv_skew * np.log(ks[None, :] / F), 0.05, 1.5)
                    cols[col] = _b76(F, ks[None, :], T, cfg.risk_free, iv, right == "CE")
                hi = np.maximum(cols["high"], cols["low"]) if right == "CE" else np.maximum(cols["low"], cols["high"])
                lo = np.minimum(cols["high"], cols["low"])
                o, c = cols["open"], cols["close"]
                hi, lo = np.maximum.reduce([hi, o, c]), np.minimum.reduce([lo, o, c])
                n, m = o.shape
                out.append(pd.DataFrame({
                    "ts": np.repeat(g.ts.to_numpy(), m), "expiry": exp, "strike": np.tile(ks.astype(int), n),
                    "right": right, "open": o.ravel().round(2), "high": hi.ravel().round(2),
                    "low": lo.ravel().round(2), "close": c.ravel().round(2)}))
    return pd.concat(out, ignore_index=True)
