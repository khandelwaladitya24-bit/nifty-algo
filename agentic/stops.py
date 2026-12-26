"""Smaller biggest losses: a stop on the option's own price. PAPER MONEY ONLY.

    python -m agentic.stops dev       # compare on dev, freeze one rule (plan: config/trader/options_grid_v5.json)
    python -m agentic.stops check     # one look at validation
"""
from __future__ import annotations

import json
import os
import sys
import time

from . import options as O
from . import trader as T
from .types import file_hash

GRID, FROZEN = "config/trader/options_grid_v5.json", "config/trader/options_v6_frozen.json"
KEYS = ("trades", "win_rate", "net_pnl", "rs_sharpe_day", "halves", "avg_win", "avg_loss", "worst_trade", "worst_day", "ten_worst_days", "max_drawdown", "last_balance")


def smaller(r: dict, core: dict) -> bool:
    return r["worst_trade"] >= core["worst_trade"] * 2 / 3 and r["ten_worst_days"] > core["ten_worst_days"]


def core_rules() -> dict:
    with open(O.CORE, encoding="utf-8") as f:
        return json.load(f)["choice"]["rules"]


def dev():
    if os.path.exists(FROZEN):
        raise SystemExit("already chosen; a change is a new plan")
    with open(GRID, encoding="utf-8") as f:
        plan = json.load(f)
    fixed, core, g = dict(O.ATM, spend=plan["size"]["spend"]), core_rules(), plan["grid"]
    rules = [core] + [dict(core, premium_stop=p, premium_trail=t) for p in g["premium_stop"] for t in g["premium_trail"]]
    rows = O.compare([dict(buy=fixed, rules=q) for q in rules], *O._setup("dev"))
    ok = [r for r in rows[1:] if smaller(r, rows[0])]
    best = max(ok, key=lambda r: r["rs_sharpe_day"]) if ok else rows[0]
    for r in rows:
        print({k: v for k, v in r["choice"]["rules"].items() if k.startswith("premium")}, {k: r[k] for k in KEYS}, "QUALIFIES" if r in ok else "")
    choice = dict(buy=dict(fixed, spend_from_balance=True), rules=best["choice"]["rules"])
    with open(FROZEN, "w", encoding="utf-8") as f:
        json.dump(dict(written=time.strftime("%Y-%m-%d %H:%M"), grid_hash=file_hash(GRID), choice=choice, qualified=len(ok), dev=best, all_dev=rows,
                       configurations_tried=len(rows) - 1 + plan["configurations_tried_before"]), f, indent=1)
    print("frozen:", choice)


def check():
    out = os.path.join(T.OUT, "check_options_v5.json")
    if os.path.exists(out):
        raise SystemExit(f"already done: {out}")
    with open(FROZEN, encoding="utf-8") as f:
        fz = json.load(f)
    if fz["grid_hash"] != file_hash(GRID):
        raise SystemExit("the plan changed after the choice was frozen")
    rules, fixed = fz["choice"]["rules"], {k: v for k, v in fz["choice"]["buy"].items() if k != "spend_from_balance"}
    names = ("new", "core", "new_real_account", "core_real_account")
    r = dict(zip(names, O.compare([dict(buy=b, rules=q) for b in (fixed, fz["choice"]["buy"]) for q in (rules, core_rules())], *O._setup("validation"))))
    r["smaller_losses"], r["ready_for_real_money"] = smaller(r["new"], r["core"]), r["new"]["rs_day_95"][0] > 0
    with open(out, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1, default=str)
    for n in names:
        print(n, {k: r[n][k] for k in KEYS}, r[n]["rs_day_95"], r[n]["exits"])
    print({k: r[k] for k in ("smaller_losses", "ready_for_real_money")})


if __name__ == "__main__":
    {"dev": dev, "check": check}[sys.argv[1]]()
