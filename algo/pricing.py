"""Black-76 pricing, implied volatility and Greeks for NIFTY index options.

NIFTY options are European and cash-settled, so Black-76 on the forward is the
right model. In live trading, get the forward from put-call parity at the ATM
strike (forward_from_parity) instead of guessing carry.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time

MIN_T = 1.0 / (365 * 24 * 60)          # one minute, in years


def _n(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def year_frac(now: datetime, expiry: date, expiry_time: time = time(15, 30)) -> float:
    """Calendar time -- the market convention for quoting IV."""
    secs = (datetime.combine(expiry, expiry_time) - now).total_seconds()
    return max(secs / (365 * 24 * 3600), MIN_T)


def business_year_frac(now: datetime, expiry: date, session_start: time = time(9, 15),
                       session_end: time = time(15, 30), holidays=(), overnight_weight: float = 0.35,
                       days_per_year: int = 252) -> float:
    """Trading time: variance accrues during market hours (+ a share for each overnight gap).

    With calendar time, 6 trading hours count as a quarter of a day, so intraday
    options look far too cheap next to how much NIFTY actually moves in a session.
    The simulator prices with this clock so intraday theta and gamma stay consistent.
    """
    from datetime import timedelta
    today = now.date()
    if today > expiry:
        return MIN_T
    day_min = (datetime.combine(today, session_end) - datetime.combine(today, session_start)).total_seconds() / 60
    s0, s1 = datetime.combine(today, session_start), datetime.combine(today, session_end)
    rem = day_min if now < s0 else 0.0 if now >= s1 else (s1 - now).total_seconds() / 60
    full = 0
    d = today
    while d < expiry:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in holidays:
            full += 1
    return max((rem / day_min + full + overnight_weight * full) / days_per_year, MIN_T)


def black76(F: float, K: float, T: float, r: float, sigma: float, right: str) -> float:
    df = math.exp(-r * T)
    if sigma <= 0 or T <= 0:
        intrinsic = max(F - K, 0.0) if right == "CE" else max(K - F, 0.0)
        return df * intrinsic
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if right == "CE":
        return df * (F * _n(d1) - K * _n(d2))
    return df * (K * _n(-d2) - F * _n(-d1))


def greeks(F: float, K: float, T: float, r: float, sigma: float, right: str) -> dict:
    """Delta/gamma w.r.t. spot (F = S e^{rT}), vega per 1 vol point, theta = value lost per calendar day."""
    sd = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    df = math.exp(-r * T)
    delta = _n(d1) if right == "CE" else _n(d1) - 1.0          # carry terms cancel for spot delta
    S = F * df
    gamma = _pdf(d1) / (S * sd)
    vega = F * df * _pdf(d1) * math.sqrt(T) / 100.0
    t1 = max(T - 1 / 365, MIN_T)
    theta = black76(F, K, t1, r, sigma, right) - black76(F, K, T, r, sigma, right)
    return dict(delta=delta, gamma=gamma, vega=vega, theta=theta)


def implied_vol(price: float, F: float, K: float, T: float, r: float, right: str,
                lo: float = 0.005, hi: float = 3.0, tol: float = 1e-6) -> float | None:
    """Bisection: slow-ish but never diverges. None if price is outside no-arbitrage bounds."""
    if price <= black76(F, K, T, r, lo, right) or price >= black76(F, K, T, r, hi, right):
        return None
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if black76(F, K, T, r, mid, right) > price:
            hi = mid
        else:
            lo = mid
        if hi - lo < tol:
            break
    return 0.5 * (lo + hi)


def forward_from_parity(call_mid: float, put_mid: float, K: float, T: float, r: float) -> float:
    """C - P = e^{-rT} (F - K)  =>  F = K + e^{rT} (C - P)."""
    return K + math.exp(r * T) * (call_mid - put_mid)
