"""Buying options on the trader's decisions. PAPER MONEY ONLY: options are bought, never written.

    python -m agentic.options dev       # compare stops and trailing on dev (plan: config/trader/options_grid_v4.json)
    python -m agentic.options check     # one look at validation

The account buys at-the-money options only: the owner's decision (config/trader/options_v2_choice.json). The first
plan (options_grid_v1.json) compared strikes; its record stays in options_v1_frozen.json.

When to enter, hold, tighten, reverse and exit is decided on NIFTY by agentic/trader.py. Here a rise means buying
calls, a fall buying puts. The number of lots follows from the money the account may spend. The first stop stays a level on NIFTY.
"""
from __future__ import annotations

import copy
import gzip
import json
import os
import sys
import time as _time
import urllib.parse
import urllib.request
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from smc_engine.locked_window import keep_out

from . import trader as T
from .broker import PaperBroker
from .data import Instrument, OptionChain, data_path
from .types import Proposal, file_hash

INST = "config/instruments/nifty50_options_v3.json"
CORE = "config/trader/options_v4_frozen.json"      # target, chosen by plans options_grid_v2.json and options_grid_v3.json
GRID4 = "config/trader/options_grid_v4.json"
FROZEN4 = "config/trader/options_v5_frozen.json"
ATM = dict(itm_steps=0, expiry_min_days=1)      # the owner's decision: config/trader/options_v2_choice.json
OPTIONS_ACCOUNT = "options"


def instrument(**buy) -> Instrument:
    inst = Instrument.load(INST)
    inst.vehicle.update(buy)
    if buy.get("spend"):              # the owner's decision: it replaces the usual cap on premium
        inst.vehicle["freeze_quantity"] = 1755
        inst.account["max_premium_outlay"] = buy["spend"]
    return inst


def load_choice() -> dict:
    """What the account does: `buy` (strike, expiry, size) and `rules` (stop and target)."""
    with open(FROZEN4, encoding="utf-8") as f:
        fz = json.load(f)
    if fz["grid_hash"] != file_hash(GRID4):
        raise SystemExit("the plan changed after the choice was frozen")
    return fz["choice"]


def config() -> T.Config:
    return replace(T.load_frozen()[0], **load_choice()["rules"])


def options_broker(chain, booked: float = 0.0) -> PaperBroker:
    """`booked`: the account's profit or loss so far; it sets the size of the next trade."""
    b = PaperBroker(instrument(**load_choice()["buy"]), chain)
    b.balance += booked
    return b


# ------------------------------------------------------------------ recent and live prices
class LiveChain:
    """1-minute candles of the listed NIFTY options from Upstox's public market-data pages (no account, read only).
    Only candles closed by `now` are handed out. Expired contracts are no longer served."""
    HOME = "data/live/options"

    def __init__(self, now: datetime | None = None, get=None):
        self.now, self._get = now, get or self._http
        self._master, self._past = None, {}

    @staticmethod
    def _http(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()

    def contracts(self) -> dict:
        """{(expiry, strike, right): feed key}, read once a day."""
        today = pd.Timestamp.now(tz="Asia/Kolkata").date()
        if self._master is None or self._master[0] != today:
            rows = json.loads(gzip.decompress(self._get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz")))
            out = {}
            for x in rows:
                if x.get("segment") == "NSE_FO" and x.get("underlying_symbol") == "NIFTY" and x.get("instrument_type") in ("CE", "PE"):
                    e = pd.Timestamp(x["expiry"], unit="ms", tz="UTC").tz_convert("Asia/Kolkata").date()
                    out[(e, int(x["strike_price"]), x["instrument_type"])] = x["instrument_key"]
            if not out:
                raise RuntimeError("no NIFTY options in the contract list")
            self._master = (today, out)
        return self._master[1]

    def expiry_for(self, day: date, max_days: int, min_days: int = 1) -> date | None:
        exps = sorted({k[0] for k in self.contracts()})
        if day < exps[0] - timedelta(days=7):       # a nearer contract existed then and has expired since
            return None
        e = next((e for e in exps if e >= day + timedelta(days=min_days)), None)
        return e if e is not None and (e - day).days <= max_days else None

    def _candles(self, path: str) -> pd.DataFrame:
        d = json.loads(self._get("https://api.upstox.com/v2/historical-candle/" + path))
        rows = [r[:5] for r in (d.get("data") or {}).get("candles") or []]
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])
        df["ts"] = pd.to_datetime(df.ts).dt.tz_localize(None) if len(df) else pd.to_datetime(df.ts)
        return df.drop_duplicates("ts").set_index("ts").sort_index().astype(float)

    def contract_day(self, expiry: date, day: date, strike: int, right: str) -> pd.DataFrame | None:
        key = self.contracts().get((expiry, strike, right))
        if key is None:
            return None
        name = os.path.join(self.HOME, f"{day}_{expiry}_{strike}{right}.parquet")
        k = (expiry, day, strike, right)
        if k in self._past:
            df = self._past[k]
        elif os.path.exists(name):
            df = self._past[k] = pd.read_parquet(name)
        else:
            q = urllib.parse.quote(key, safe="")
            over = day < pd.Timestamp.now(tz="Asia/Kolkata").date()
            # the archive receives a new day unevenly: a longer range may hold it before a short one does
            paths = [f"intraday/{q}/1minute"]
            if over:
                paths = [f"{q}/1minute/{day}/{day}", f"{q}/1minute/{day}/{day - timedelta(days=23)}"] + paths
            for path in paths:
                df = self._candles(path)
                df = df[df.index.date == day] if len(df) else df
                if len(df):
                    break
            if not len(df):
                raise RuntimeError(f"no candles for {strike}{right} of {expiry} on {day}")
            if over:
                os.makedirs(self.HOME, exist_ok=True)
                df.to_parquet(name)
                self._past[k] = df
            elif self.now and self.now.time() < T.t_("15:30") and df.index[-1] < self.now - timedelta(minutes=5):
                raise RuntimeError(f"option prices are late: last candle {df.index[-1]:%H:%M}")
        return df if self.now is None else df[df.index + pd.Timedelta(minutes=1) <= self.now]


# ------------------------------------------------------------------ research
def _setup(window: str):
    g, _ = T.load_grid()
    cfg, _ = T.load_frozen()
    market, v = T.history([cfg])
    d0, d1 = (date.fromisoformat(x) for x in g["data"][window])
    if window == "dev":
        d0 = date.fromisoformat(g["data"]["dev_trade_from"])
    days = [d for d in market.days if d0 <= d <= d1]
    keep_out(days)
    fut = PaperBroker(market.inst)
    view = v[(v.day >= d0) & (v.day <= d1)]
    view = T.add_opinion(view, np.zeros(len(view)), fut)
    chain = OptionChain(data_path(Instrument.load(INST).vehicle["options_path"]))
    chain.files = {e: f for e, f in chain.files.items() if e <= days[-1]}      # a later file would hold later days too
    chain.expiries = sorted(chain.files)
    return cfg, market, view, days, chain, T.run_days(market, view, cfg, fut, days)


def compare(choices: list[dict], cfg, market, view, days, chain, _=None) -> list[dict]:
    """Each choice holds `buy` (instrument settings) and `rules` (changes to the decision settings)."""
    brokers = [PaperBroker(instrument(**c["buy"]), chain) for c in choices]
    cfgs = [replace(cfg, **c["rules"]) for c in choices]
    wanted, fut = [], PaperBroker(market.inst)
    for stop in sorted({c.stop_atr for c in cfgs}):       # entries nearly the same for all: read their contracts in one pass
        for t in T.run_days(market, view, replace(cfg, stop_atr=stop), fut, days):
            p = Proposal("x", "", t["decision_time"], 0, t["direction"], t["spot_ref"], t["spot_stop"], None, T.t_("15:15"))
            wanted += [(t["day"], c) for b in brokers if (c := b.contract_for(t["day"], p))]
    cache = os.path.join(T.OUT, f"contracts_{days[0]:%Y%m%d}_{days[-1]:%Y%m%d}.pkl")       # reading the option files takes a minute
    have = pd.read_pickle(cache) if os.path.exists(cache) else {}
    brokers[0]._contract_cache = have
    new = [(d, c) for d, c in wanted if (d, c["expiry"], c["strike"], c["right"]) not in have]
    if new:
        brokers[0].preload(new)
        pd.to_pickle(have, cache)
    from joblib import Parallel, delayed
    parts = Parallel(n_jobs=min(4, len(choices)))(delayed(_measure)(choices[k::4], cfgs[k::4], cache, chain, market, view, days)
                                                  for k in range(min(4, len(choices))))
    size = len(have)
    for _rows, found in parts:
        have.update(found)
    if len(have) > size:
        pd.to_pickle(have, cache)
    return [parts[k % 4][0][k // 4] for k in range(len(choices))]


def _measure(choices, cfgs, cache, chain, market, view, days) -> tuple[list[dict], dict]:
    out, seen = [], pd.read_pickle(cache)
    known = set(seen)
    for choice, c in zip(choices, cfgs):
        b = PaperBroker(instrument(**choice["buy"]), chain)
        b._contract_cache = seen
        m = copy.copy(market)
        m.inst = b.inst
        missed: dict = {}

        def log(kind, ts, **x):
            if kind == "NOT_FILLED":
                missed[x["reason"]] = missed.get(x["reason"], 0) + 1
        tr = T.run_days(m, view, c, b, days, log=log)
        whole = pd.DataFrame(tr).groupby(["entry_day", "entry_idx"]).agg(net=("net_pnl", "sum"), qty=("qty", "sum"), px=("entry_price", "first"),
                                                                         risk=("planned_loss", "sum"))      # halves joined again
        rs = T.daily(tr, days, "net_pnl")
        halves = [round(float(h.mean() / h.std()), 4) for h in np.array_split(rs, 2)]
        w, l = whole.net[whole.net > 0], whole.net[whole.net <= 0]
        r = T.summary(tr, days)
        out.append(dict(choice=choice, trades=len(whole), win_rate=round(float((whole.net > 0).mean()), 3), net_pnl=r["net_pnl"], costs=r["costs"],
                        rs_day=round(float(rs.mean()), 1), rs_day_95=T.interval(rs), rs_sharpe_day=round(float(rs.mean() / rs.std()), 4), halves=halves,
                        max_drawdown=r["max_drawdown"], avg_win=round(float(w.mean())), avg_loss=round(float(l.mean())),
                        worst_day=round(float(rs.min())), ten_worst_days=round(float(np.sort(rs)[:10].mean())), avg_lots=round(float((whole.qty / [b.contract_lot(d) for d, _ in whole.index]).mean()), 2),
                        without_best_5_days=round(float(np.sort(rs)[:-5].sum())), worst_trade=round(float(whole.net.min())),
                        avg_planned_risk=round(float(whole.risk.mean())), lowest_balance=round(200_000 + float(min(0, np.cumsum(rs).min()))),
                        last_balance=round(200_000 + float(rs.sum())), exits=r["exits"], not_filled=missed))
    return out, {k: v for k, v in seen.items() if k not in known}


KEYS = ("trades", "win_rate", "net_pnl", "rs_sharpe_day", "halves", "max_drawdown", "avg_win", "avg_loss", "worst_trade", "lowest_balance", "last_balance")


def dev():
    if os.path.exists(FROZEN4):
        raise SystemExit("already chosen; a change is a new plan")
    with open(GRID4, encoding="utf-8") as f:
        plan = json.load(f)
    with open(CORE, encoding="utf-8") as f:
        core = json.load(f)["choice"]["rules"]
    fixed, g = dict(ATM, spend=plan["size"]["spend"]), plan["grid"]
    rules = [dict(core, stop_atr=a, **t) for a in g["stop_atr"] for t in g["trail"]]
    x = _setup("dev")
    rows = compare([dict(buy=fixed, rules=q) for q in rules], *x)
    now = next(r for r, q in zip(rows, rules) if q["stop_atr"] == 0.4 and "trail_always" not in q)
    better = [r for r in rows if all(p > q for p, q in zip(r["halves"], now["halves"]))]
    best = max(better, key=lambda r: r["rs_sharpe_day"]) if better else now
    choice = dict(buy=dict(fixed, spend_from_balance=True), rules=best["choice"]["rules"])
    real = compare([choice], *x)[0]
    for r in rows:
        print({k: v for k, v in r["choice"]["rules"].items() if k != "target_r"}, {k: r[k] for k in KEYS[:-2]}, "BETTER" if r in better else "")
    print("real account:", {k: real[k] for k in KEYS})
    with open(FROZEN4, "w", encoding="utf-8") as f:
        json.dump(dict(written=_time.strftime("%Y-%m-%d %H:%M"), grid_hash=file_hash(GRID4), choice=choice, dev=best, dev_real_account=real, all_dev=rows,
                       beat_current_in_both_halves=len(better), configurations_tried=len(rows) + plan["configurations_tried_before"]), f, indent=1)
    print("frozen:", choice)


def check():
    choice = load_choice()
    out = os.path.join(T.OUT, "check_options_v4.json")
    if os.path.exists(out):
        raise SystemExit(f"already done: {out}")
    with open(CORE, encoding="utf-8") as f:
        core = json.load(f)["choice"]["rules"]
    fixed = {k: v for k, v in choice["buy"].items() if k != "spend_from_balance"}
    names = ("new", "old_stop_rules_same_money", "new_real_account")
    r = dict(zip(names, compare([dict(buy=fixed, rules=choice["rules"]), dict(buy=fixed, rules=core), choice], *_setup("validation"))))
    r["pass_mark_met"] = r["new"]["rs_day_95"][0] > 0
    with open(out, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1, default=str)
    print(json.dumps(r, indent=1, default=str))


if __name__ == "__main__":
    {"dev": dev, "check": check}[sys.argv[1]]()
