"""Performance report for a replay or a paper session."""
from __future__ import annotations

import math
import os

import numpy as np
import pandas as pd

from smc_engine.event_study import _md


def trades_frame(engine) -> pd.DataFrame:
    rows = []
    for t in engine.portfolio.trades.values():
        if t.status == "cancelled" and not any(l.entry_qty for l in t.legs):
            continue
        net = t.net_pnl()
        rows.append(dict(
            id=t.id, strategy=t.strategy, category=t.category, direction=t.direction, reason=t.intent.reason,
            session=t.session, opened=t.opened_at, closed=t.closed_at, lots=t.lots,
            legs=" ".join(f"{'+' if l.side > 0 else '-'}{l.contract}" for l in t.legs),
            entry_net=round(t.entry_net(), 2), gross=round(t.realized_gross(), 2), costs=round(t.costs, 2),
            net=round(net, 2), planned_risk=round(t.planned_risk, 2), max_loss=round(t.max_loss, 2),
            within_paper_budget=t.intent.meta.get("_sizing", {}).get("within_budget"),
            delta_only_risk=t.intent.meta.get("_sizing", {}).get("delta_only_estimate"),
            spot_ref=t.entry_spot_ref, spot_at_fill=t.entry_spot,
            R=round(net / t.planned_risk, 3) if t.planned_risk > 0 else np.nan,
            slippage=round(t.slippage, 2), exit_reason=t.exit_reason, status=t.status,
            partials=",".join(t.intent.meta.get("_partials", []))))
    return pd.DataFrame(rows)


def by_strategy(tr: pd.DataFrame) -> pd.DataFrame:
    if tr.empty:
        return pd.DataFrame()
    out = []
    for name, g in [("ALL", tr), *tr.groupby("strategy")]:
        wins, losses = g.net[g.net > 0], g.net[g.net <= 0]
        out.append(dict(strategy=name, trades=len(g), win_rate=(g.net > 0).mean(), avg_R=g.R.mean(),
                        expectancy=g.net.mean(), total_net=g.net.sum(), total_costs=g.costs.sum(),
                        costs_pct_of_gross=(g.costs.sum() / g.gross.abs().sum()) if g.gross.abs().sum() else np.nan,
                        avg_slippage=g.slippage.mean(),
                        profit_factor=(wins.sum() / -losses.sum()) if losses.sum() < 0 else np.nan))
    return pd.DataFrame(out)


def equity_stats(daily: pd.DataFrame, capital: float) -> dict:
    if daily.empty:
        return {}
    eq = capital + daily.pnl.cumsum()
    dd = eq - eq.cummax()
    r = daily.pnl / capital
    years = max(len(daily) / 252, 1e-9)
    ann = daily.pnl.sum() / capital / years
    down = r[r < 0]
    return dict(days=len(daily), total_pnl=daily.pnl.sum(), return_pct=100 * daily.pnl.sum() / capital,
                max_drawdown=dd.min(), max_drawdown_pct=100 * dd.min() / capital,
                sharpe=(r.mean() / r.std() * math.sqrt(252)) if r.std() > 0 else np.nan,
                sortino=(r.mean() / down.std() * math.sqrt(252)) if len(down) > 1 and down.std() > 0 else np.nan,
                calmar=(ann / (-dd.min() / capital)) if dd.min() < 0 else np.nan,
                worst_day=daily.pnl.min(), best_day=daily.pnl.max(), pct_days_traded=(daily.trades > 0).mean())


def write_report(engine, out_dir: str, label: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    p = engine.cfg.profile
    tr = trades_frame(engine)
    daily = pd.DataFrame(engine.daily)
    strat = by_strategy(tr)
    stats = equity_stats(daily, p.capital)
    rej = pd.DataFrame([dict(strategy=s, reason=r, count=n) for (s, r), n in sorted(engine.rejections.items())])
    intents = pd.DataFrame([dict(strategy=s, intents=n) for s, n in engine.intent_count.items()])
    tr.to_csv(os.path.join(out_dir, "trades.csv"), index=False)
    daily.to_csv(os.path.join(out_dir, "daily.csv"), index=False)
    strat.to_csv(os.path.join(out_dir, "by_strategy.csv"), index=False)
    rej.to_csv(os.path.join(out_dir, "rejections.csv"), index=False)

    L = [f"# Replay report -- profile `{p.name}`\n",
         f"Data: {label}. Capital Rs {p.capital:,.0f}; categories allowed: {', '.join(p.allowed_categories)}; "
         f"risk/trade {p.risk_per_trade:.1%}; daily loss limit {p.daily_loss_limit:.1%}; max lots {p.max_lots}.\n",
         "Option prices in replay come from a MODEL unless you supplied real option data. Treat P&L as a test "
         "of the machinery, not of the edge.\n",
         "## Account\n", _md(pd.DataFrame([stats])) if stats else "_no days_\n",
         "## By strategy\n", _md(strat), "## What the risk guard blocked\n",
         "Intents generated per strategy:\n", _md(intents), "Rejections:\n", _md(rej),
         "## Regime minutes\n", _md(pd.DataFrame([dict(regime=k, minutes=v) for k, v in engine.regime_minutes.items()])),
         "## Last 15 trades\n",
         _md(tr.tail(15)[["id", "strategy", "reason", "opened", "legs", "lots", "net", "R", "exit_reason"]]
             if not tr.empty else tr)]
    path = os.path.join(out_dir, "report.md")
    with open(path, "w") as f:
        f.write("\n".join(L))
    return path
