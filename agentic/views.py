"""What the trader agent can see at a decision time, and what it makes of it.

Every number at a slot uses bars that closed at or before that slot, plus things known before the
open: yesterday's session, the last US close and yesterday's India VIX. Moves are divided by the
14-day average daily range, so the same numbers mean the same thing in 2021 and 2026.

`trend` (-1..+1) is a fixed rule. `edge` is a model's forecast of the coming move, refitted each
month on earlier days only.
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import date

import numpy as np
import pandas as pd

from .agents.base import twap
from .agents.strategies import build_variants
from .data import Market

PRICE_AGENTS = ["sweep_reclaim_v1", "orb_twap_v1", "noise_band_momentum_v1", "intraday_momentum_v1",
                "twap_reversion_v1", "gap_fade_v1", "gap_go_v1", "nr_orb_v1", "ib_breakout_v1",
                "first5_momentum_v1", "ib_failure_v1"]
# features that change sign when the chart is turned upside down, and those that do not
ODD = ["r5", "r15", "r30", "r60", "ret_open", "gap", "twap_dev", "twap_slope", "day_pos", "or_pos", "pdh_dist",
       "swing", "ret1d", "us_ret", "votes"]
EVEN = ["er30", "range_sofar", "vol30", "minute", "vix", "vix_chg"]
FEATS = ODD + EVEN


# ------------------------------------------------------------------ overnight information
def fetch_overnight(path: str = "data/external/overnight.csv", years: int = 6) -> pd.DataFrame:
    """Daily closes of the S&P 500 and India VIX (Yahoo, free, unofficial), saved for replays."""
    cols = {}
    for name, sym in (("us", "%5EGSPC"), ("vix", "%5EINDIAVIX")):
        url = f"https://query2.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&range={years}y"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            d = json.load(r)["chart"]["result"][0]
        days = pd.to_datetime(d["timestamp"], unit="s").date
        cols[name] = pd.Series(d["indicators"]["quote"][0]["close"], index=days).groupby(level=0).last()
    df = pd.DataFrame(cols)
    df.index.name = "day"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.to_csv(path)
    return df


def load_overnight(path: str = "data/external/overnight.csv") -> pd.DataFrame | None:
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    df.index = [date.fromisoformat(x) for x in df.pop("day")]
    return df


def overnight_row(table: pd.DataFrame | None, day: date) -> dict:
    """Only closes from calendar days before `day`: the US session of the day before ends about 02:30 IST."""
    out = dict(us_ret=np.nan, vix=np.nan, vix_chg=np.nan)
    if table is None:
        return out
    us, vix = table.us[table.index < day].dropna(), table.vix[table.index < day].dropna()
    if len(us) > 1:
        out["us_ret"] = float(us.iloc[-1] / us.iloc[-2] - 1) * 100
    if len(vix) > 1:
        out["vix"], out["vix_chg"] = float(vix.iloc[-1]), float(vix.iloc[-1] / vix.iloc[-2] - 1)
    return out


# ------------------------------------------------------------------ features
def price_agents(market: Market) -> list:
    agents = [a for a in build_variants() if a.name.endswith("#0") and a.family in PRICE_AGENTS]
    for a in agents:
        a.prepare(market)
    return agents


def day_view(market: Market, i: int, slots, agents: list, overnight: pd.DataFrame | None) -> pd.DataFrame:
    """One row per decision slot (minutes after the open) whose last bar exists."""
    s, dly = market.sessions[i], market.daily.iloc[i]
    atr = dly.atr14
    ks = [(m, s.idx_at(m - 1)) for m in slots]
    ks = [(m, k) for m, k in ks if k is not None and k >= 20]
    if not np.isfinite(atr) or atr <= 0 or not ks:
        return pd.DataFrame()
    c, tw = s.c, twap(s)
    hi, lo = np.maximum.accumulate(s.h), np.minimum.accumulate(s.l)
    n_or = min(15, len(s))
    or_h, or_l = s.h[:n_or].max(), s.l[:n_or].min()
    props = [p for a in agents for p in a.day_proposals(market, i)]
    prev = market.sessions[i - 1].c[-1], market.sessions[i - 2].c[-1]
    night = overnight_row(overnight, s.day)
    rows = []
    for m, k in ks:
        def ret(n):
            return (c[k] - (c[k - n] if k >= n else s.o[0])) / atr
        path = np.abs(np.diff(c[max(k - 30, 0):k + 1]))
        a, b = slice(max(k - 14, 0), k + 1), slice(max(k - 29, 0), max(k - 14, 1))
        # higher high and higher low than the 15 minutes before: +1; lower and lower: -1; mixed: 0
        swing = (np.sign(s.h[a].max() - s.h[b].max()) + np.sign(s.l[a].min() - s.l[b].min())) / 2
        rows.append(dict(
            minute=m, k=k, atr=atr, close=c[k], r5=ret(5), r15=ret(15), r30=ret(30), r60=ret(60),
            ret_open=(c[k] - s.o[0]) / atr, gap=(s.o[0] - prev[0]) / atr, twap_dev=(c[k] - tw[k]) / atr,
            twap_slope=(tw[k] - tw[max(k - 15, 0)]) / atr,
            day_pos=2 * (c[k] - lo[k]) / max(hi[k] - lo[k], 1e-9) - 1,
            or_pos=float(np.clip((c[k] - (or_h + or_l) / 2) / max(or_h - or_l, 1e-9), -3, 3)),
            pdh_dist=(c[k] - (dly.prev_high + dly.prev_low) / 2) / atr, swing=swing,
            ret1d=(prev[0] - prev[1]) / atr,
            votes=float(sum({p.agent: p.direction for p in props if p.bar_index <= k}.values())),
            er30=abs(c[k] - c[max(k - 30, 0)]) / path.sum() if path.sum() > 0 else 0.0,
            range_sofar=(hi[k] - lo[k]) / atr, vol30=path.std() * np.sqrt(375) / atr, **night))
    df = pd.DataFrame(rows)
    df["trend"] = trend_score(df)
    df.insert(0, "day", s.day)
    return df


def trend_score(f: pd.DataFrame) -> np.ndarray:
    """Up or down, and how clearly: the average of five readings, each squeezed into -1..+1.
    Recent push, side of the day's average price, slope of that average, place in the day's range, swings."""
    return np.mean([np.tanh(f.r30 / 0.15), np.tanh(f.twap_dev / 0.15), np.tanh(f.twap_slope / 0.03),
                    f.day_pos, f.swing], axis=0)


def build_views(market: Market, slots, overnight, days=None) -> pd.DataFrame:
    agents = price_agents(market)
    keep = set(market.days if days is None else days)
    out = [day_view(market, i, slots, agents, overnight) for i, d in enumerate(market.days) if i >= 2 and d in keep]
    out = [x for x in out if len(x)]
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def add_targets(v: pd.DataFrame, market: Market, horizons, flat_min: int) -> pd.DataFrame:
    """Move from the next bar's open to `h` minutes later (or 15:15), in daily ranges. For training only."""
    v = v.copy()
    for h in horizons:
        y = np.full(len(v), np.nan)
        for n, (d, m, k, atr) in enumerate(zip(v.day, v.minute, v.k, v.atr)):
            s = market.sessions[market.pos[d]]
            e = s.last_idx_before(min(m + h, flat_min))
            if e > k + 1:
                y[n] = (s.c[e] - s.o[k + 1]) / atr
        v[f"y{h}"] = y
    return v


# ------------------------------------------------------------------ the forecast
class Forecaster:
    """Expected move in daily ranges. Each row is also learned upside down, so the model has no
    built-in liking for longs just because the training years went up."""

    def __init__(self, kind: str):
        self.kind = kind

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "Forecaster":
        ok = np.isfinite(y)
        X, y = X.loc[ok, FEATS], np.clip(y[ok], -1, 1)
        flip = X.copy()
        flip[ODD] = -flip[ODD]
        Z, t = pd.concat([X, flip], ignore_index=True), np.r_[y, -y]
        if self.kind == "ridge":
            from sklearn.linear_model import Ridge
            self.scale = Z[ODD].std().replace(0, 1)
            self.m = Ridge(alpha=len(Z) * 0.05, fit_intercept=False).fit((Z[ODD] / self.scale).fillna(0.0), t)
        else:
            from sklearn.ensemble import HistGradientBoostingRegressor
            Z = Z.fillna({c: 0.0 for c in FEATS if Z[c].isna().all()})     # e.g. no overnight file: binning needs a value
            self.m = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=120, min_samples_leaf=400,
                                                   l2_regularization=10.0, random_state=0).fit(Z, t)
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        if self.kind == "ridge":
            return self.m.predict((X[ODD] / self.scale).fillna(0.0))
        flip = X[FEATS].copy()
        flip[ODD] = -flip[ODD]
        return (self.m.predict(X[FEATS]) - self.m.predict(flip)) / 2


def walk_forward(train: pd.DataFrame, target: pd.DataFrame, kind: str, horizon: int) -> np.ndarray:
    """Forecast each month of `target` with a model fitted on days before that month."""
    out = np.full(len(target), np.nan)
    month = np.array([(d.year, d.month) for d in target.day])
    for y, m in sorted(set(map(tuple, month))):
        tr = train[train.day < date(y, m, 1)]
        sel = (month == (y, m)).all(axis=1)
        out[sel] = Forecaster(kind).fit(tr, tr[f"y{horizon}"].to_numpy()).predict(target[sel])
    return out
