"""The owner's setup: a rejection at a level on the 5-minute chart, a tight stop, a trailing stop from 3 R. PAPER MONEY ONLY.

    python -m agentic.rejection month 2026-11    # minute by minute through one recent month, real option prices
    python -m agentic.rejection long             # the same rules on both long windows
    python -m agentic.rejection year 2023        # January to December; then `year 2026` for July to December

The rules are in config/trader/rejection_plan_v1.json. They were written before any run and are not tuned.
Each minute sees only candles that have closed; an order is filled in the next minute.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import urllib.parse
from datetime import date, timedelta

import numpy as np
import pandas as pd

from smc_engine.locked_window import keep_out

from . import options as O
from . import trader as T
from .broker import PaperBroker
from .data import Instrument, Market, OptionChain, Session, data_path
from .risk import RiskGuard
from .types import Proposal, file_hash

PLAN = "config/trader/rejection_plan_v1.json"
AGENT = "config/trader/options_v4_frozen.json"


def rules(**change) -> dict:
    with open(PLAN, encoding="utf-8") as f:
        return {**json.load(f)["rules"], **change}


# ------------------------------------------------------------------ what the setup sees
def candles(s: Session, minutes: int, upto: int) -> list[tuple]:
    """(end minute, open, high, low, close) of the candles finished after the session's first `upto` one-minute bars."""
    m = s.minute[:upto]
    if not len(m):
        return []
    done = m[-1] + 1
    out = []
    for a in range(0, done // minutes * minutes, minutes):
        i, j = np.searchsorted(m, (a, a + minutes))
        if j > i:
            out.append((a + minutes, s.o[i], s.h[i:j].max(), s.l[i:j].min(), s.c[j - 1]))
    return out


def pivots(c: list[tuple], side: int) -> list[float]:
    """Swing highs and lows with `side` finished candles on both sides."""
    h, l = np.array([x[2] for x in c]), np.array([x[3] for x in c])
    out = []
    for k in range(side, len(c) - side):
        near = [n for n in range(k - side, k + side + 1) if n != k]
        if h[k] > h[near].max():
            out.append(float(h[k]))
        if l[k] < l[near].min():
            out.append(float(l[k]))
    return out


def zones(p: list[float], width: float, touches: int) -> list[tuple[float, float]]:
    """(bottom, top) around every group of at least `touches` pivots that lie within `width` of each other."""
    p, out, k = sorted(p), [], 0
    while k < len(p):
        j = k
        while j + 1 < len(p) and p[j + 1] - p[k] <= width:
            j += 1
        if j - k + 1 >= touches:
            mid = (p[k] + p[j]) / 2
            out.append((mid - width / 2, mid + width / 2))
            k = j + 1
        else:
            k += 1
    return out


def signal(c5: list[tuple], zs: list, r: dict, atr: float) -> tuple | None:
    """(direction, stop, zone) if the last finished 5-minute candle rejected a zone."""
    if not c5:
        return None
    _, o, h, l, c = c5[-1]
    look = c5[-r["stop_lookback_bars"]:]
    for d in (-1, 1):
        for bottom, top in zs:
            if d == -1:
                hit = h >= bottom and c < bottom and c < o and o <= top
                stop = max(x[2] for x in look) + r["stop_buffer_points"]
            else:
                hit = l <= top and c > top and c > o and o >= bottom
                stop = min(x[3] for x in look) - r["stop_buffer_points"]
            if hit and r["min_risk_points"] <= (c - stop) * d <= r["max_risk_atr"] * atr:
                return d, float(stop), (bottom, top)
    return None


# ------------------------------------------------------------------ one day, minute by minute
def run_day(market: Market, i: int, r: dict, broker: PaperBroker, log=None) -> list[dict]:
    s, atr = market.sessions[i], float(market.daily.atr14.iloc[i])
    if not np.isfinite(atr) or i < r["pivot_days"]:
        return []
    old = []
    for x in market.sessions[i - r["pivot_days"]:i]:
        old += pivots(candles(x, 15, len(x)), r["pivot_side_bars"])
    risk, trades, pos, want, entries, last_exit = RiskGuard(broker.limits()), [], None, None, 0, -10_000
    zs, n15 = zones(old, 2 * r["half_width_atr"] * atr, r["min_touches"]), 0

    def close(j, reason, why):
        nonlocal pos, last_exit
        c = pos["p"]
        tr = broker.close(s, c, j, reason)
        tr.update(why=why, entry_idx=c.entry_idx, entry_day=s.day, best_r=round(pos["best"], 2), entry_spot=pos["spot"],
                  got_r=round((tr["spot_exit"] - pos["spot"]) * c.proposal.direction / pos["R"], 2), zone=pos["zone"])
        trades.append(tr)
        risk.on_close(tr["net_pnl"])
        pos, last_exit = None, int(s.minute[j])
        if log:
            log("EXIT", tr["exit_time"], price=tr["exit_price"], net_pnl=tr["net_pnl"], got_r=tr["got_r"], best_r=tr["best_r"], reason=why)

    for j in range(len(s)):
        if want is not None:
            d, stop, zone, k = want
            want = None
            ref = float(s.c[k])
            p = Proposal("rejection_v1", file_hash(PLAN), s.ts[k] + T.ONE_MIN, k, d, ref, stop, None, T.t_("15:15"))
            R = (float(s.o[j]) - stop) * d
            broker.today = risk.realised
            c, miss = (None, "opened beyond the stop") if R <= 0 else broker.try_enter(s, p, j)
            miss = miss if c is None else risk.check(c, 0)
            if miss:
                if log:
                    log("NOT_FILLED", s.ts[j], reason=miss)
            else:
                pos, entries = dict(p=c, best=0.0, R=R, spot=float(s.o[j]), zone=zone), entries + 1
                if log:
                    log("BUY", s.ts[j], contract="{expiry} {strike}{right}".format(**c.contract) if "strike" in c.contract else "future", price=round(c.entry_price, 2), qty=c.qty,
                        nifty=round(pos["spot"], 1), stop=round(stop, 1), zone=f"{zone[0]:.0f}-{zone[1]:.0f}", risk=round(c.planned_loss))
        if pos is not None:
            c = pos["p"]
            d = c.proposal.direction
            if (s.l[j] <= c.stop) if d == 1 else (s.h[j] >= c.stop):
                close(j, "stop", "first stop hit" if c.stop_level is None else "trailing stop hit")
            elif r["target_r"] and ((s.h[j] if d == 1 else s.l[j]) - pos["spot"]) * d >= r["target_r"] * pos["R"]:
                pos["best"] = max(pos["best"], r["target_r"])
                c.proposal.spot_target = pos["spot"] + d * r["target_r"] * pos["R"]
                close(j, "target", "target reached")
            elif s.minute[j] + 1 >= r["flat_by_min"]:
                close(j, "time", "end of day")
            else:
                pos["best"] = max(pos["best"], (s.c[j] - pos["spot"]) * d / pos["R"])
                if not r["target_r"] and pos["best"] >= r["trail_from_r"]:
                    lvl = pos["spot"] + d * (pos["best"] - r["trail_behind_r"]) * pos["R"]
                    if (lvl - c.stop) * d > 0:
                        c.stop_level = float(lvl)
                        if log:
                            log("TRAIL", s.ts[j] + T.ONE_MIN, stop=round(lvl, 1), locked_r=round(pos["best"] - r["trail_behind_r"], 2))
        now = int(s.minute[j]) + 1
        if pos is not None or now % 5 or not r["first_entry_min"] <= now <= r["last_entry_min"]:
            continue
        if entries >= r["max_entries"] or now - last_exit < r["cooldown_min"]:
            continue
        if now // 15 != n15:
            n15 = now // 15
            zs = zones(old + pivots(candles(s, 15, j + 1), r["pivot_side_bars"]), 2 * r["half_width_atr"] * atr, r["min_touches"])
        x = signal(candles(s, 5, j + 1), zs, r, atr)
        if x:
            want = (*x, j)
    return trades


def run_days(market, days, r, broker, log=None) -> list[dict]:
    out = []
    for d in days:
        t = run_day(market, market.pos[d], r, broker, log)
        out += t
        broker.balance += sum(x["net_pnl"] for x in t)
    return out


def totals(tr: list[dict], days, start: float = 200_000) -> dict:
    if not tr:
        return dict(trades=0, net_pnl=0)
    t = pd.DataFrame(tr)
    rs, n = T.daily(tr, days, "net_pnl"), pd.Series(1, index=range(len(t))).groupby(t.day.to_numpy()).sum().reindex(list(days)).fillna(0).to_numpy()
    t["idx_net_r"] = t.net_pnl / t.planned_loss
    eq = np.cumsum(rs)
    w, l = t.net_pnl[t.net_pnl > 0], t.net_pnl[t.net_pnl <= 0]
    out = dict(days=len(days), trades=len(t), win_rate=round(float((t.net_pnl > 0).mean()), 3), net_pnl=round(float(rs.sum())), costs=round(float(t.costs.sum())),
               avg_win=round(float(w.mean())) if len(w) else 0, avg_loss=round(float(l.mean())) if len(l) else 0,
               best_day=round(float(rs.max())), worst_day=round(float(rs.min())),
               worst_fall=round(float((eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min())),
               last_balance=round(start + float(rs.sum())), lowest_balance=round(start + min(0.0, float(eq.min()))),
               net_r_trade=round(float(t.net_r.mean()), 3), net_r_trade_95=T.interval(T.daily(tr, days), n), without_best_5_days=round(float(np.sort(rs)[:-5].sum())),
               exits=t.why.value_counts().to_dict())
    if "got_r" in t:
        out.update(nifty_r_trade=round(float(t.got_r.mean()), 3), nifty_r_trade_95=T.interval(T.daily(tr, days, "got_r"), n), reached_3r=int((t.best_r >= 3).sum()), kept_3r=int((t.got_r >= 3).sum()), kept_5r=int((t.got_r >= 5).sum()))
    return out


# ------------------------------------------------------------------ one recent month with real prices
class MonthChain(O.LiveChain):
    """The nearest contract that is still listed, read a month at a time."""
    def __init__(self, first: date, last: date):
        super().__init__()
        self.first, self.last, self._month = first, last, {}

    def expiry_for(self, day, max_days, min_days=1):
        return min(k[0] for k in self.contracts() if (k[0] - day).days >= min_days)

    def contract_day(self, expiry, day, strike, right):
        k = (expiry, strike, right)
        if k not in self._month:
            key = self.contracts().get(k)
            name = os.path.join(self.HOME, f"month_{self.first:%Y%m}_{expiry}_{strike}{right}.parquet")
            if key is None:
                self._month[k] = None
            elif os.path.exists(name):
                self._month[k] = pd.read_parquet(name)
            else:
                df = self._candles(f"{urllib.parse.quote(key, safe='')}/1minute/{self.last}/{self.first}")
                os.makedirs(self.HOME, exist_ok=True)
                if len(df):
                    df.to_parquet(name)
                self._month[k] = df
        df = self._month[k]
        if df is None or not len(df):
            return None
        df = df[df.index.date == day]
        return df if len(df) else None


class ModelWeekly:
    """The nearest weekly option at its Black-76 value on NIFTY itself, at one fixed volatility. An estimate, not real prices:
    it stands in for contracts whose prices are gone. NSE weeklies expire on Tuesday, or the trading day before a holiday."""
    def __init__(self, market: Market, iv):
        self.m, self.iv = market, iv if callable(iv) else (lambda day: iv)      # a function sees the day, for a volatility known before it

    def expiry_for(self, day, max_days, min_days=1):
        from .desk import holidays
        shut, e = holidays(), day - timedelta(days=(day.weekday() - 1) % 7)
        while True:
            real = e
            while real in shut or real.weekday() > 4:
                real -= timedelta(days=1)
            if (real - day).days >= min_days:
                return real
            e += timedelta(days=7)

    def contract_day(self, expiry, day, strike, right):
        from algo.pricing import black76, year_frac
        s, iv = self.m.sessions[self.m.pos[day]], self.iv(day)
        px = {n: np.array([max(black76(v, strike, year_frac(t, expiry), 0.0, iv, right), 0.05) for v, t in zip(x, s.ts)])
              for n, x in (("open", s.o), ("a", s.h), ("b", s.l), ("close", s.c))}
        return pd.DataFrame(dict(open=px["open"], high=np.maximum(px["a"], px["b"]), low=np.minimum(px["a"], px["b"]), close=px["close"]),
                            index=pd.DatetimeIndex(s.ts))


def index_bars(first: date, last: date) -> pd.DataFrame:
    """NIFTY 1-minute candles from the same public pages as the options."""
    name = f"data/live/NIFTY_upstox_{first}_{last}.parquet"
    if not os.path.exists(name):
        c, out, a = O.LiveChain(), [], first
        while a <= last:
            b = min(a + timedelta(days=13), last)
            out.append(c._candles(f"{urllib.parse.quote('NSE_INDEX|Nifty 50', safe='')}/1minute/{b}/{a}"))
            a = b + timedelta(days=1)
        os.makedirs("data/live", exist_ok=True)
        pd.concat(out).sort_index().rename_axis("ts").reset_index().assign(volume=0.0).to_parquet(name)
    return pd.read_parquet(name)


def vehicle(size: dict) -> Instrument:
    inst = O.instrument(**O.ATM, **size)
    inst.vehicle["max_premium"] = 1500        # a contract weeks from expiry costs more than a weekly one
    if not size:
        inst.account.update(max_premium_outlay=200_000, daily_loss_limit=1e12)      # one lot of every signal, to judge the setup itself
    return inst


SIZES = {"one lot": {}, "full Rs 2,00,000": dict(spend=200_000, spend_from_balance=True)}


def agent_run(market, view, days, chain, size) -> list[dict]:
    with open(AGENT, encoding="utf-8") as f:
        change = json.load(f)["choice"]["rules"]
    m = copy.copy(market)
    m.inst = vehicle(size)
    return T.run_days(m, view, T.replace_rules(change), PaperBroker(m.inst, chain), days)


def month(first: date):
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    bars = index_bars(first - timedelta(days=45), last)
    market = Market(bars, Instrument.load(T.RECENT))
    days = [d for d in market.days if first <= d <= last]
    keep_out(days)
    chain = MonthChain(first, last)      # its name and dates are written into the result
    lines, res = [], {}

    def log(kind, ts, **x):
        lines.append(f"{ts:%d %b %H:%M}  {kind:10s} " + "  ".join(f"{k}={v}" for k, v in x.items()))
    cfg, _ = T.load_frozen()
    view = T.build_views(market, cfg.slots, T.load_overnight(), days)
    view = T.add_opinion(view, np.zeros(len(view)), PaperBroker(market.inst))
    sources = {"real price, 29 Dec contract": chain} | {f"estimated weekly, volatility {v:.1%}": ModelWeekly(market, v) for v in (0.135, 0.12, 0.15)}
    for src, ch in sources.items():
        for size, how in SIZES.items():
            note = log if src.startswith("real") or "13.5" in src else None
            lines.append(f"===== {src} | {size}")
            runs = {"setup, trailing stop": run_days(market, days, rules(), PaperBroker(vehicle(how), ch), note),
                    "setup, fixed 3R target": run_days(market, days, rules(target_r=3.0), PaperBroker(vehicle(how), ch)),
                    "trader agent": agent_run(market, view, days, ch, how)}
            for n, t in runs.items():
                res[f"{n} | {src} | {size}"] = dict(totals(t, days), list=[{k: str(x[k]) if k in ("day", "entry_time", "exit_time") else x.get(k) for k in (
                    "day", "entry_time", "exit_time", "contract", "qty", "entry_price", "exit_price", "spot_ref", "entry_spot", "spot_stop", "spot_exit", "got_r",
                    "best_r", "planned_loss", "costs", "net_pnl", "why")} for x in t])
    home = os.path.join("research", "rejection")
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, f"{first:%Y-%m}.json"), "w", encoding="utf-8") as f:
        json.dump(dict(plan=file_hash(PLAN), days=[str(d) for d in days], results=res), f, indent=1, default=str)
    with open(os.path.join(home, f"{first:%Y-%m}.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return res, lines, market, days


def one_window(w: str) -> dict:
    _, market, _, days, chain, _ = O._setup(w)
    ways = {"trailing stop": rules(), "fixed 3R target": rules(target_r=3.0)}
    cache = os.path.join(T.OUT, f"rejection_contracts_{w}.pkl")
    have = pd.read_pickle(cache) if os.path.exists(cache) else {}
    first = PaperBroker(vehicle({}), chain)
    first._contract_cache = have
    if not have:            # entries on the index alone tell which contracts to read; then one pass through the files
        inst = copy.deepcopy(market.inst)
        inst.account.update(daily_loss_limit=1e12)
        wanted = []
        for r in ways.values():
            for t in run_days(market, days, r, PaperBroker(inst)):
                p = Proposal("x", "", t["decision_time"], 0, t["direction"], t["spot_ref"], t["spot_stop"], None, T.t_("15:15"))
                c = first.contract_for(t["day"], p)
                if c:
                    wanted.append((t["day"], c))
        first.preload(wanted)
        pd.to_pickle(have, cache)
    res = {}
    for n, r in ways.items():
        for size, how in SIZES.items():
            b = PaperBroker(vehicle(how), chain)
            b._contract_cache = have
            res[f"{w} | {n} | {size}"] = totals(run_days(market, days, r, b), days)
    pd.to_pickle(have, cache)
    return res


def long_windows() -> dict:
    from joblib import Parallel, delayed
    res = {k: v for x in Parallel(n_jobs=2)(delayed(one_window)(w) for w in ("dev", "validation")) for k, v in x.items()}
    os.makedirs(os.path.join("research", "rejection"), exist_ok=True)
    with open(os.path.join("research", "rejection", "long.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)
    return res


def vix_before(ratio: float):
    """Yesterday's India VIX close times `ratio`."""
    v = T.load_overnight().vix.dropna()
    return lambda day: float(v[v.index < day].iloc[-1]) / 100 * ratio


YEAR_SIZES = {"everything in the account": dict(spend=1e12, spend_from_balance=True), "up to Rs 2,00,000": dict(spend=200_000, spend_from_balance=True)}


# first day, last day, last option file. The file of 12 December 2024 also holds sealed days, so it is not opened.
FULL_YEARS = {"2023": (date(2023, 1, 1), date(2023, 12, 31), date(2024, 1, 11)), "2024": (date(2024, 1, 1), date(2024, 12, 9), date(2024, 12, 9))}


def year(which: str) -> dict:
    """2023: January to December, 2024: to 9 December, both with real weekly option prices. 2025 is sealed. 2026: from the first unsealed day with enough history to
    24 December, estimated weekly prices. 3 July 2026 is the first day outside the sealed window."""
    cfg, _ = T.load_frozen()
    if which in FULL_YEARS:
        market, v = T.history([cfg])
        first, last, last_file = FULL_YEARS[which]
        days = [d for d in market.days if first <= d <= last]
        chain = OptionChain(data_path(Instrument.load(O.INST).vehicle["options_path"]))
        chain.files = {e: f for e, f in chain.files.items() if first <= e <= last_file}
        chain.expiries = sorted(chain.files)
        view = v[(v.day >= first) & (v.day <= last)]
    else:
        market = Market(index_bars(date(2026, 7, 3), date(2026, 12, 24)), Instrument.load(T.RECENT))
        days = [d for d in market.days if np.isfinite(market.daily.atr14[d])]
        view, chain = T.build_views(market, cfg.slots, T.load_overnight(), days), None
    keep_out(days if which in FULL_YEARS else market.days)
    view = T.add_opinion(view, np.zeros(len(view)), PaperBroker(market.inst))
    cache, have = os.path.join(T.OUT, f"year_{which}_contracts.pkl"), {}
    if chain is not None:
        for f in (cache, *(os.path.join(T.OUT, n) for n in ("contracts_20220601_20231201.pkl", "contracts_20231204_20241209.pkl",
                                                           "rejection_contracts_dev.pkl", "rejection_contracts_validation.pkl"))):
            if os.path.exists(f):
                have.update({k: x for k, x in pd.read_pickle(f).items() if str(k[0].year) == which and x is not None})
    ratio = 1.0
    res = {}
    if which == "2024":
        sources = {"real prices": chain}
    elif chain is not None:         # how does the real option's volatility compare with yesterday's VIX? Used for the 2026 estimate.
        from algo.pricing import implied_vol, year_frac
        b = PaperBroker(vehicle({}), chain)
        b._contract_cache = have
        t, near = run_days(market, days, rules(), b), vix_before(1.0)
        q = [implied_vol(x["entry_price"], x["entry_spot"], int(x["contract"].split()[1][:-2]), year_frac(x["entry_time"], date.fromisoformat(x["contract"][:10])),
                         0.0, x["contract"][-2:]) for x in t]
        ratio = float(np.median([i / near(x["day"]) for i, x in zip(q, t) if i]))
        with open(os.path.join("research", "rejection", "iv_ratio.json"), "w", encoding="utf-8") as f:
            json.dump(dict(ratio=ratio, trades=len(t)), f)
        sources = {"real prices": chain, "estimated prices": ModelWeekly(market, vix_before(ratio))}
    else:
        with open(os.path.join("research", "rejection", "iv_ratio.json"), encoding="utf-8") as f:
            ratio = json.load(f)["ratio"]
        sources = {"estimated prices": ModelWeekly(market, vix_before(ratio))}
    for src, ch in sources.items():
        for size, how in {"one lot": {}, **YEAR_SIZES}.items():
            def broker():
                b = PaperBroker(vehicle(how), ch)
                if ch is chain:
                    b._contract_cache = have
                return b
            m = copy.copy(market)
            m.inst = vehicle(how)
            with open(AGENT, encoding="utf-8") as f:
                change = json.load(f)["choice"]
            for n, t in {"setup": run_days(market, days, rules(), broker()),
                         "agent": T.run_days(m, view, T.replace_rules(change["rules"]), broker(), days)}.items():
                rs = T.daily(t, days, "net_pnl")
                k = pd.Series([x["day"] for x in t]).value_counts() if t else {}
                table = pd.DataFrame(dict(day=days, trades=[int(k.get(d, 0)) for d in days], net=rs.round(), balance=(200_000 + np.cumsum(rs)).round()))
                res[f"{n} | {src} | {size}"] = dict(totals(t, days), days_table=table.astype({"day": str}).to_dict("records"),
                                                    list=[{a: (str(b) if not isinstance(b, (int, float)) else b) for a, b in x.items() if not a.startswith("tag_")} for x in t])
    if chain is not None:
        pd.to_pickle(have, cache)
    with open(os.path.join("research", "rejection", f"year_{which}.json"), "w", encoding="utf-8") as f:
        json.dump(dict(plan=file_hash(PLAN), iv_to_vix=ratio, first=str(days[0]), last=str(days[-1]), results=res), f, default=str)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agentic.rejection")
    ap.add_argument("command", choices=["month", "long", "year"])
    ap.add_argument("month", nargs="?", default="2026-11")
    a = ap.parse_args(argv)
    if a.command == "year":
        res = year(a.month)
    elif a.command == "long":
        res = long_windows()
    else:
        res, lines, *_ = month(date.fromisoformat(a.month + "-01"))
        print("\n".join(lines))
    for n, r in res.items():
        print(n, {k: v for k, v in r.items() if k not in ("list", "days_table")})


if __name__ == "__main__":
    main()
