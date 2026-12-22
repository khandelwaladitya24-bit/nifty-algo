"""Uncertainty for the research report (framework section 03/04).

stationary_bootstrap : Politis-Romano resampling of DAYS with random block lengths
                       (mean `mean_block` days), so clustered losses stay together.
mean_ci              : CI for the mean of per-trade values, resampling the days the
                       trades fell on (days with no trade are kept -- they matter for P&L).
drawdown_mc          : distribution of max drawdown from resampled daily P&L paths.
All results carry a Monte Carlo standard error so nobody reads 3 decimals as exact.
"""
from __future__ import annotations

import numpy as np


def stationary_bootstrap(n_days: int, n_boot: int, mean_block: float, rng: np.random.Generator,
                         chunk: int = 2000):
    """Yields index arrays of shape (k, n_days), k <= chunk."""
    p = 1.0 / mean_block
    done = 0
    while done < n_boot:
        k = min(chunk, n_boot - done)
        idx = np.empty((k, n_days), dtype=np.int64)
        idx[:, 0] = rng.integers(0, n_days, k)
        new = rng.random((k, n_days)) < p
        starts = rng.integers(0, n_days, (k, n_days))
        for t in range(1, n_days):
            idx[:, t] = np.where(new[:, t], starts[:, t], (idx[:, t - 1] + 1) % n_days)
        yield idx
        done += k


def mean_ci(day_sums: np.ndarray, day_counts: np.ndarray, n_boot: int = 10000, mean_block: float = 5,
            alpha: float = 0.05, seed: int = 0) -> dict:
    """CI of sum(values)/count(values) with day-block resampling.

    day_sums[d] = sum of the per-trade values on day d, day_counts[d] = number of trades that day.
    """
    day_sums, day_counts = np.asarray(day_sums, float), np.asarray(day_counts, float)
    n = len(day_sums)
    if day_counts.sum() == 0 or n < 2:
        return dict(mean=np.nan, lo=np.nan, hi=np.nan, mc_se=np.nan, n=int(day_counts.sum()), n_boot=0)
    point = day_sums.sum() / day_counts.sum()
    rng = np.random.default_rng(seed)
    stats = []
    for idx in stationary_bootstrap(n, n_boot, mean_block, rng):
        s, c = day_sums[idx].sum(1), day_counts[idx].sum(1)
        stats.append(np.where(c > 0, s / np.maximum(c, 1), np.nan))
    b = np.concatenate(stats)
    b = b[~np.isnan(b)]
    lo, hi = np.quantile(b, [alpha / 2, 1 - alpha / 2])
    # MC error of a quantile, via the binomial approximation on order statistics
    se = float(np.sqrt((alpha / 2) * (1 - alpha / 2) / len(b)) / max(_dens(b, lo), 1e-12)) if len(b) > 100 else np.nan
    return dict(mean=float(point), lo=float(lo), hi=float(hi), mc_se=se, n=int(day_counts.sum()), n_boot=len(b))


def _dens(b: np.ndarray, x: float) -> float:
    h = 1.06 * np.std(b) * len(b) ** (-0.2)
    return float(np.mean(np.exp(-0.5 * ((b - x) / h) ** 2)) / (h * np.sqrt(2 * np.pi)))


def drawdown_mc(daily_pnl: np.ndarray, n_boot: int = 10000, mean_block: float = 5, seed: int = 0,
                q=(0.5, 0.95, 0.99)) -> dict:
    x = np.asarray(daily_pnl, float)
    if len(x) < 2:
        return {}
    rng = np.random.default_rng(seed)
    dds = []
    for idx in stationary_bootstrap(len(x), n_boot, mean_block, rng):
        eq = np.cumsum(x[idx], axis=1)
        dds.append((eq - np.maximum.accumulate(np.maximum(eq, 0), axis=1)).min(axis=1))
    d = -np.concatenate(dds)
    out = {f"max_dd_p{int(qq * 100)}": float(np.quantile(d, qq)) for qq in q}
    p99 = out.get("max_dd_p99")
    if p99 is not None:
        out["max_dd_p99_mc_se"] = float(np.sqrt(0.99 * 0.01 / len(d)) / max(_dens(d, p99), 1e-12))
    return out


def bonferroni_alpha(alpha: float, n_variants: int) -> float:
    return alpha / max(1, n_variants)


def by_day(dates, values, all_days) -> tuple[np.ndarray, np.ndarray]:
    """Aggregate per-trade values onto the full list of session days (no-trade days = 0, 0)."""
    pos = {d: i for i, d in enumerate(all_days)}
    s, c = np.zeros(len(all_days)), np.zeros(len(all_days))
    for d, v in zip(dates, values):
        if d in pos and v == v:
            s[pos[d]] += v
            c[pos[d]] += 1
    return s, c
