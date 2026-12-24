"""Research on carrying trades overnight (plan: config/trader/trader_grid_v3.json).

    python -m agentic.overnight dev      # choose a carry rule on dev and freeze it
    python -m agentic.overnight check    # one second look at validation and forward with the frozen rule
"""
from __future__ import annotations

import json
import os
import sys
import time as _time
from dataclasses import asdict, replace
from datetime import date

import numpy as np
import pandas as pd

from smc_engine.locked_window import keep_out

from . import trader as T
from .broker import PaperBroker
from .types import file_hash
from .views import build_views
from .world import fetch_history, load_history, night_changes, night_forecast

GRID3 = "config/trader/trader_grid_v3.json"
FROZEN3 = "config/trader/trader_v3_frozen.json"


def gaps(market) -> pd.Series:
    """Open against the previous close, in %, by day."""
    s = market.sessions
    return pd.Series({b.day: (b.o[0] / a.c[-1] - 1) * 100 for a, b in zip(s[:-1], s[1:])})


def forecasts(market, world, earlier=None) -> dict:
    """Expected opening gap by day. `earlier` = (changes, gaps) of older sessions to learn from as well."""
    X, y = night_changes(world, market.days), gaps(market)
    if earlier is not None:
        X, y = pd.concat([earlier[0], X]), pd.concat([earlier[1], y])
    f = night_forecast(X, y)
    return {d: float(x) for d, x in f.items() if np.isfinite(x)}


def load_frozen() -> T.Config:
    with open(FROZEN3, encoding="utf-8") as f:
        fz = json.load(f)
    if fz["grid_hash"] != file_hash(GRID3):
        raise SystemExit("the plan changed after the rule was frozen")
    return T.Config(**fz["config"])


def compare(market, view, cfg, base, days, night) -> dict:
    broker = PaperBroker(market.inst)
    a, b = (T.run_days(market, view, c, broker, days, night=night) for c in (cfg, base))
    held = [t for t in a if t["entry_day"] != t["day"]]
    diff = T.daily(a, days) - T.daily(b, days)
    return dict(with_carry=T.summary(a, days), without=T.summary(b, days), carried=len(held),
                carried_net=round(sum(t["net_pnl"] for t in held)), worst_carried=round(min((t["net_pnl"] for t in held), default=0)),
                adds_r_day=round(float(diff.mean()), 4), adds_r_day_95=T.interval(diff) if diff.any() else [0.0, 0.0])


def dev():
    if os.path.exists(FROZEN3):
        raise SystemExit("already chosen; a change is a new plan")
    with open(GRID3, encoding="utf-8") as f:
        plan = json.load(f)
    g, _ = T.load_grid()
    base, _ = T.load_frozen()
    market, v = T.history([base])
    d0, d1 = date.fromisoformat(g["data"]["dev_trade_from"]), date.fromisoformat(g["data"]["dev"][1])
    days = [d for d in market.days if d0 <= d <= d1]
    night = forecasts(market, load_history() if os.path.exists("data/external/world.csv") else fetch_history())
    view = T.add_opinion(v[(v.day >= d0) & (v.day <= d1)], np.zeros(((v.day >= d0) & (v.day <= d1)).sum()), PaperBroker(market.inst))
    cfgs = [base] + [replace(base, carry=c, at_open=o, **plan["fixed"]) for c in plan["grid"]["carry"][1:] for o in plan["grid"]["at_open"]]
    rows = [(c, compare(market, view, c, base, days, night)) for c in cfgs]
    for c, x in rows:
        w = x["with_carry"]
        print(f"{c.carry:10s} {c.at_open if c.carry != 'never' else '-':7s} trades {w['trades']} carried {x['carried']:3d} Rs {w['net_pnl']:>9,} "
              f"Sharpe {w['sharpe_day']:+.3f} worst fall {w['max_drawdown']:>9,} adds {x['adds_r_day']:+.4f} R/day {x['adds_r_day_95']} worst carried {x['worst_carried']:,}")
    c, x = max(rows, key=lambda r: r[1]["with_carry"]["sharpe_day"])
    with open(FROZEN3, "w", encoding="utf-8") as f:
        json.dump(dict(written=_time.strftime("%Y-%m-%d %H:%M"), grid_hash=file_hash(GRID3), config=asdict(c), dev=x,
                       configurations_tried=len(cfgs) - 1 + plan["configurations_tried_before"]), f, indent=1)
    print("frozen:", c.carry, c.at_open)


def check():
    cfg, (base, _), (g, _) = load_frozen(), T.load_frozen(), T.load_grid()
    out = os.path.join(T.OUT, f"check_{cfg.key()}.json")
    if os.path.exists(out):
        raise SystemExit(f"already done: {out}")
    world = load_history()
    old, v = T.history([base])
    res = {}
    for name in ("validation", "forward"):
        d0, d1 = (date.fromisoformat(x) for x in g["data"][name])
        market, night = old, None
        if name == "forward":
            market = T.recent_market(T.fetch_recent())
            v = build_views(market, cfg.slots, T.load_overnight())
            night = forecasts(market, world, (night_changes(world, old.days), gaps(old)))
        else:
            night = forecasts(market, world)
        view = v[(v.day >= d0) & (v.day <= d1)]
        days = [d for d in market.days if view.day.min() <= d <= d1]
        keep_out(days)
        view = T.add_opinion(view, np.zeros(len(view)), PaperBroker(market.inst))
        res[name] = compare(market, view, cfg, base, days, night)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    {"dev": dev, "check": check}[sys.argv[1]]()
