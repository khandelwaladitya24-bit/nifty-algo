"""The trader agent: it looks at the market again every 5 minutes and may change its mind. PAPER MONEY ONLY.

    python -m agentic.trader dev                 # choose one configuration on 2021-2023 and freeze it
    python -m agentic.trader exam validation     # Dec 2023 - Dec 2024, once
    python -m agentic.trader exam forward        # Sep - Dec 2026, once
    python -m agentic.trader day [2026-12-24]    # what it did on a recent day, decision by decision
    python -m agentic.trader live                # follow today's session from 09:15 to 15:30 IST

At each decision the agent only has bars that have closed. It cannot know what comes next; it can
react as soon as it shows. Without a position it stands aside or enters. With one it holds, tightens
the stop, exits, or reverses. Between decisions a hard stop protects the trade every minute.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import time as _time
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from algo.stats import mean_ci
from smc_engine.locked_window import keep_out

from .audit import AuditLog
from .broker import PaperBroker
from .data import Instrument, Market, OptionChain, data_path, load_bars, t_
from .risk import RiskGuard
from .types import Proposal, canonical_hash, file_hash
from .views import Forecaster, add_targets, build_views, day_view, fetch_overnight, load_overnight, price_agents, walk_forward

GRID = "config/trader/trader_grid_v2.json"
FROZEN = "config/trader/trader_v2_frozen.json"
OUT = "research/trader"
FUTURES = "config/instruments/nifty50_futures.json"
RECENT = "config/instruments/nifty50_futures_recent.json"
OPTIONS = "config/instruments/nifty50_atm_options_v2.json"
ONE_MIN = timedelta(minutes=1)


@dataclass(frozen=True)
class Config:
    brain: str
    stop_atr: float
    horizon_min: int
    first_decision_min: int
    every_min: int
    last_entry_min: int
    flat_by_min: int
    enter_trend: float
    enter_edge_x_cost: float
    exit_trend: float      # how clearly the trend must point against the trade ...
    exit_reads: int        # ... and at how many decisions in a row, before the agent gives it up
    fade_trend: float
    lock_after_r: float
    trail_r: float
    cooldown_min: int
    max_entries: int
    carry: str = "never"           # hold past 15:15: never | trend | trend_long
    at_open: str = "manage"        # a carried trade at the next open: exit | manage | night
    carry_trend: float = 0.55
    night_cut_pct: float = 0.3
    target_r: float | None = None  # sell everything at this many times the first risk
    half_r: float | None = None    # sell half there, and move the stop of the rest to break-even
    trail_always: bool = False     # let the stop follow the best close at every decision, not only when the push fades
    with_days: int | None = None   # trade only on the side of this many days' mean close
    premium_stop: float | None = None      # options: also sell once the option's own price has fallen by this share
    premium_trail: bool = False            # measure that fall from the option's best close, not from the buy price

    @property
    def slots(self) -> range:
        return range(self.first_decision_min, self.flat_by_min, self.every_min)

    def key(self) -> str:
        d = asdict(self)
        if self.carry == "never":      # the same agent as v2: same key, so its exams stay used up
            for k in ("carry", "at_open", "carry_trend", "night_cut_pct"):
                d.pop(k)
        for k in ("target_r", "half_r", "with_days", "premium_stop"):
            if d[k] is None:
                d.pop(k)
        if not self.trail_always:
            d.pop("trail_always")
        if not self.premium_trail:
            d.pop("premium_trail")
        return canonical_hash(d)


def load_grid() -> tuple[dict, list[Config]]:
    with open(GRID, encoding="utf-8") as f:
        g = json.load(f)
    return g, [Config(b, s, h, **x, **g["fixed"]) for b in g["grid"]["brain"] for s in g["grid"]["stop_atr"]
               for h in g["grid"]["horizon_min"] for x in g["grid"]["exit_rule"]]


# ------------------------------------------------------------------ the decision
def wants_entry(cfg: Config, trend: float, edge: float, cost: float) -> int:
    """+1 long, -1 short, 0 stand aside. `edge` and `cost` in index points."""
    by_trend = int(np.sign(trend)) if abs(trend) >= cfg.enter_trend else 0
    by_model = int(np.sign(edge)) if abs(edge) >= cfg.enter_edge_x_cost * cost else 0
    if cfg.brain == "trend":
        return by_trend
    if cfg.brain == "trend+ridge":     # a clear trend that the model does not argue against
        return by_trend if by_trend * edge > 0 else 0
    return by_model


def decide(cfg: Config, view: dict, pos: dict | None, entries: int, idle_min: float, cost: float) -> tuple[str, int, str]:
    """(action, direction, reason) from this moment's view. The only place where the agent makes up its mind."""
    m, trend, edge = view["minute"], view["trend"], view["edge"]
    want = wants_entry(cfg, trend, edge, cost)
    may_enter = m <= cfg.last_entry_min and entries < cfg.max_entries
    if pos is None:
        if want == 0:
            return "STAND_ASIDE", 0, "no clear trend" if cfg.brain.startswith("trend") else "expected move smaller than costs"
        if not may_enter:
            return "STAND_ASIDE", 0, "too late for a new trade" if m > cfg.last_entry_min else "enough trades today"
        if idle_min < cfg.cooldown_min:
            return "STAND_ASIDE", 0, "just closed a trade"
        return "ENTER", want, "trend up" if want == 1 else "trend down"
    d = pos["direction"]
    if pos["against"] >= cfg.exit_reads:       # clear and repeated; mild doubt is noise and costs winners (see docs/TRADER.md)
        if want == -d and may_enter:
            return "REVERSE", -d, "the market now clearly points the other way"
        return "EXIT", 0, "the trend has turned against the trade"
    if cfg.trail_always:
        if pos["best"] >= cfg.lock_after_r and max(pos["best"] - cfg.trail_r, 0.0) > pos["stop_r"]:
            return "TIGHTEN", d, "the stop follows the profit"
    elif d * trend < cfg.fade_trend and pos["open_r"] >= cfg.lock_after_r:
        return "TIGHTEN", d, "push is fading, protect the profit"
    return "HOLD", d, "trend still with the trade" if d * trend > 0 else "doubt, but no clear reversal"


def decide_close(cfg: Config, direction: int, trend: float) -> tuple[bool, str]:
    """15:15 with a trade open: hold it overnight?"""
    if cfg.carry == "never" or (cfg.carry == "trend_long" and direction < 0):
        return False, "end of day"
    if direction * trend < cfg.carry_trend:
        return False, "end of day, trend too weak to hold overnight"
    return True, "strong trend into the close, hold overnight"


def decide_open(cfg: Config, direction: int, night: float | None) -> tuple[bool, str]:
    """Before the next open, knowing the night (`night` = expected gap in %): keep the carried trade?"""
    if cfg.at_open == "exit":
        return False, "overnight trade closed at the open"
    if cfg.at_open == "night" and night is not None and direction * night <= -cfg.night_cut_pct:
        return False, "world markets turned against the trade overnight"
    return True, "nothing overnight speaks against the trade"


@dataclass(frozen=True)
class Guard:
    """A protective order raised by a watcher (market shock, news, KILL file) at a known time.
    It can close trades and stop new ones in the given directions. It can never open one."""
    start: datetime
    until: datetime
    directions: tuple
    close: bool
    reason: str


# ------------------------------------------------------------------ one session
def run_day(market: Market, i: int, views: pd.DataFrame, cfg: Config, broker: PaperBroker, managed: bool = True,
            log=None, only_first: bool = False, carried: dict | None = None, night: float | None = None,
            guards: tuple = ()) -> tuple[list[dict], dict | None]:
    """Trades of one session, and the position still open at the last bar (only when the session is unfinished).

    A decision at a bar's close is filled at the next bar's open. managed=False enters by the same rule and
    then waits for the stop or 15:15: what the agents did before."""
    s = market.sessions[i]
    risk = RiskGuard(broker.limits())
    closes = np.array([x.c[-1] for x in market.sessions[max(0, i - 21):i]])      # earlier days only
    side = int(np.sign(closes[-1] - closes[-cfg.with_days:].mean())) if cfg.with_days and len(closes) >= cfg.with_days else 0
    rv = float(np.diff(np.log(closes)).std(ddof=1) * np.sqrt(250)) if len(closes) == 21 else None
    by_k = {int(r["k"]): r for r in views.to_dict("records")}
    trades, pos, pending = [], None, None
    entries, last_exit = 0, -10_000
    trend = 0.0
    if carried is not None:
        pos = dict(carried, against=0, held=False)
        broker.new_day(s, pos["p"])

    def guard(direction, now, closing=False):
        return next((g for g in guards if g.start <= now < g.until and direction in g.directions and (g.close or not closing)), None)

    def close(j, reason, why):
        nonlocal pos, last_exit
        tr = broker.close(s, pos["p"], j, reason)
        tr.update(why=why, entry_idx=pos["p"].entry_idx, entry_day=pos["p"].entry_time.date())
        trades.append(tr)
        risk.on_close(tr["net_pnl"])
        pos, last_exit = None, int(s.minute[j])
        if log:
            log("EXIT", tr["exit_time"], price=tr["exit_price"], net_pnl=tr["net_pnl"], net_r=round(tr["net_r"], 2), reason=why,
                **(dict(contract=tr["contract"]) if tr["contract"] else {}))

    def take_half(j):
        half = broker.split(pos["p"])
        if half is None:
            return
        tr = broker.close(s, half, j, "target")
        tr.update(why="half sold at the target", entry_idx=half.entry_idx, entry_day=half.entry_time.date())
        trades.append(tr)
        risk.on_close(tr["net_pnl"])
        c = pos["p"]
        if (c.proposal.spot_ref - c.stop) * c.proposal.direction > 0:
            c.stop_level = c.proposal.spot_ref
        if log:
            log("TAKE_HALF", tr["exit_time"], price=tr["exit_price"], qty=tr["qty"], net_pnl=tr["net_pnl"], stop=round(c.stop, 1), reason=tr["why"])

    for j in range(len(s)):
        if j == 0 and pos is not None:
            d = pos["p"].proposal.direction
            keep, why = decide_open(cfg, d, night)
            g = guard(d, s.ts[0], closing=True)
            if g is not None:
                keep, why = False, g.reason
            if log:
                log("KEEP_CARRIED" if keep else "CUT_CARRIED", s.ts[0], expected_gap_pct=None if night is None else round(night, 2), reason=why)
            if not keep:
                close(0, "agent", why)
        if pending is not None:
            action, d, why, v = pending
            pending = None
            if pos is not None and action in ("EXIT", "REVERSE"):
                close(j, "agent", why)
            if action in ("ENTER", "REVERSE"):
                ref, r = float(s.c[v["k"]]), cfg.stop_atr * v["atr"]
                goal = cfg.target_r or cfg.half_r
                p = Proposal("trader_v2", cfg.key(), s.ts[v["k"]] + ONE_MIN, int(v["k"]), d, ref, ref - d * r,
                             ref + d * goal * r if goal else None, t_("15:15"),
                             tags=dict(rv=rv) if broker.v.get("max_iv_to_rv") else {})
                broker.today = risk.realised
                cand, miss = broker.try_enter(s, p, j)
                miss = miss if cand is None else risk.check(cand, 0)
                if miss:
                    if log:
                        log("NOT_FILLED", s.ts[j], reason=miss)
                else:
                    pos = dict(p=cand, best=0.0, against=0, held=False)
                    if cfg.premium_stop and broker.kind == "atm_option":
                        pos["floor"] = cand.entry_price * (1 - cfg.premium_stop)
                    entries += 1
                    if log:
                        opt = {} if broker.kind != "atm_option" else dict(
                            contract="{expiry} {strike}{right}".format(**cand.contract), risk=round(cand.planned_loss))
                        log("FILL", s.ts[j], side="BUY" if d == 1 or opt else "SELL", price=round(cand.entry_price, 2),
                            qty=cand.qty, stop=round(cand.stop, 1), **opt)
        if pos is not None:
            c = pos["p"]
            d, R = c.proposal.direction, c.proposal.r_points
            bar = broker.option_bar(s, c, j) if "floor" in pos else None
            if (s.l[j] <= c.stop) if d == 1 else (s.h[j] >= c.stop):
                close(j, "stop", "stop hit" if c.stop_level is None else "tightened stop hit")
            elif bar is not None and bar.low <= pos["floor"]:
                close(j, "premium", "option price stop hit")
            elif cfg.target_r and (s.h[j] >= c.proposal.spot_target if d == 1 else s.l[j] <= c.proposal.spot_target):
                close(j, "target", "target reached")
            elif s.minute[j] + 1 >= cfg.flat_by_min and not pos["held"]:
                pos["held"], why = decide_close(cfg, d, trend) if managed else (False, "end of day")
                g = guard(d, s.ts[j] + ONE_MIN)
                if g is not None:
                    pos["held"], why = False, g.reason
                if not pos["held"]:
                    close(j, "time", why)
                elif log:
                    log("CARRY", s.ts[j] + ONE_MIN, reason=why)
            else:
                if cfg.half_r and not pos.get("halved") and (
                        s.h[j] >= c.proposal.spot_target if d == 1 else s.l[j] <= c.proposal.spot_target):
                    pos["halved"] = True
                    take_half(j)
                pos["best"] = max(pos["best"], (s.c[j] - c.proposal.spot_ref) * d / R)
                if bar is not None and cfg.premium_trail:
                    pos["floor"] = max(pos["floor"], float(bar.close) * (1 - cfg.premium_stop))
        if j not in by_k or (only_first and entries):
            continue
        v = by_k[j]
        trend = v["trend"]
        state = None
        if pos is not None:
            c = pos["p"]
            d, R = c.proposal.direction, c.proposal.r_points
            pos["against"] = pos["against"] + 1 if d * v["trend"] <= cfg.exit_trend else 0
            state = dict(direction=d, against=pos["against"], open_r=(s.c[j] - c.proposal.spot_ref) * d / R,
                         best=pos["best"], stop_r=(c.stop - c.proposal.spot_ref) * d / R)
        if state is not None and not managed:
            continue
        action, d, why = decide(cfg, v, state, entries, s.minute[j] - last_exit, v["cost"])
        if side and action in ("ENTER", "REVERSE") and d != side:
            action, d, why = ("EXIT" if state is not None else "STAND_ASIDE"), 0, "against the trend of the last days"
        now = s.ts[j] + ONE_MIN
        g = guard(state["direction"], now, closing=True) if state is not None else None
        if g is not None:
            action, d, why = "EXIT", 0, g.reason
        elif action in ("ENTER", "REVERSE") and (g := guard(d, now)) is not None:
            action, d, why = ("EXIT" if state is not None else "STAND_ASIDE"), 0, g.reason
        if action == "TIGHTEN":
            c = pos["p"]
            # give back at most trail_r from the best close, and never less than break-even
            lvl = c.proposal.spot_ref + d * max(pos["best"] - cfg.trail_r, 0.0) * c.proposal.r_points
            if (lvl - c.stop) * d > 0:
                c.stop_level = float(lvl)
            if log and broker.kind == "atm_option":
                why += f"; stop now {c.stop:,.1f}"
        if log:
            log(action, s.ts[j] + ONE_MIN, spot=round(float(s.c[j]), 1), trend=round(float(v["trend"]), 2),
                expected_points=None if not np.isfinite(v["edge"]) else round(float(v["edge"]), 1), reason=why,
                **({} if state is None else dict(open_r=round(state["open_r"], 2))))
        if action in ("ENTER", "EXIT", "REVERSE"):
            pending = (action, d, why, v)
    still = None
    if pos is not None:
        c = pos["p"]
        still = dict(direction=c.proposal.direction, entry_price=c.entry_price, stop=c.stop, qty=c.qty, carry=pos["held"], pos=pos,
                     mark=broker.close(s, c, len(s) - 1, "session_end")["net_pnl"])
    return trades, still


def left_alone(market: Market, tr: dict, cfg: Config, broker: PaperBroker) -> float:
    """R of the same entry if nobody touches it again: stop or 15:15."""
    s = market.sessions[market.pos[tr["entry_day"]]]
    e, d = tr["entry_idx"], tr["direction"]
    p = Proposal("left_alone", "", tr["decision_time"], e - 1, d, tr["spot_ref"], tr["spot_stop"], None, t_("15:15"))
    pos, _ = broker.try_enter(s, p, e)
    end = s.last_idx_before(cfg.flat_by_min)
    hit = np.nonzero(s.l[e:end + 1] <= pos.stop if d == 1 else s.h[e:end + 1] >= pos.stop)[0]
    return broker.close(s, pos, e + int(hit[0]) if len(hit) else end, "stop" if len(hit) else "time")["net_r"]


def cost_points(broker: PaperBroker, price: float, day: date) -> float:
    """Round trip in index points: charges both ways plus slippage."""
    if broker.kind != "futures":
        return 6.0        # futures-like figure for tests and options; the broker charges the real cost
    q = broker.futures_qty(day)
    return sum(broker.futures_fill_cost(x, price, q, day) for x in (1, -1)) / q + 2 * broker.v["slippage_points"]


def add_opinion(v: pd.DataFrame, forecast: np.ndarray, broker: PaperBroker) -> pd.DataFrame:
    v = v.copy()
    v["edge"] = forecast * v.atr
    px = v.groupby("day").close.first()
    v["cost"] = v.day.map({d: cost_points(broker, p, d) for d, p in px.items()})
    return v


def run_days(market, v, cfg, broker, days, night: dict | None = None, **kw) -> list[dict]:
    groups, night = dict(tuple(v.groupby("day"))), night or {}
    out, still, none = [], None, v.iloc[:0]
    for d in days:
        if d not in groups and still is None:
            continue
        trades, still = run_day(market, market.pos[d], groups.get(d, none), cfg, broker,
                                carried=still["pos"] if still else None, night=night.get(d), **kw)
        out += trades
        broker.balance += sum(t["net_pnl"] for t in trades)
    if still:       # the sample ends with a trade open: value it at the last close
        s = market.sessions[market.pos[days[-1]]]
        c = still["pos"]["p"]
        out.append({**broker.close(s, c, len(s) - 1, "session_end"), "why": "sample ended", "entry_idx": c.entry_idx,
                    "entry_day": c.entry_time.date()})
    return out


# ------------------------------------------------------------------ measuring
def daily(trades: list[dict], days, col="net_r") -> np.ndarray:
    x = pd.Series(0.0, index=list(days))
    for t in trades:
        x[t["day"]] += t[col]
    return x.to_numpy()


def interval(sums, counts=None) -> list[float]:
    """95% interval of the mean per day (or per trade, given each day's number of trades), in blocks of about 5 days."""
    ci = mean_ci(sums, np.ones(len(sums)) if counts is None else counts, n_boot=5000)
    return [round(ci["lo"], 4), round(ci["hi"], 4)]


def summary(trades: list[dict], days) -> dict:
    if not trades:
        return dict(days=len(days), trades=0, net_pnl=0.0)
    t = pd.DataFrame(trades)
    r, rs = daily(trades, days), daily(trades, days, "net_pnl")
    eq = np.cumsum(rs)
    return dict(days=len(days), trades=len(t), days_traded=int(t.day.nunique()), win_rate=round(float((t.net_pnl > 0).mean()), 3),
                gross_pnl=round(float(t.gross_pnl.sum())), costs=round(float(t.costs.sum())), net_pnl=round(float(t.net_pnl.sum())),
                mean_r_trade=round(float(t.net_r.mean()), 4), mean_r_day=round(float(r.mean()), 4), r_day_95=interval(r),
                sharpe_day=round(float(r.mean() / r.std()), 4) if r.std() > 0 else 0.0,
                max_drawdown=round(float((eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min())),
                exits=t.why.value_counts().to_dict())


# ------------------------------------------------------------------ data
def history(cfgs: list[Config]) -> tuple[Market, pd.DataFrame]:
    """NIFTY up to 9 Dec 2024 with every slot's view. The sealed days are cut off before anything is computed."""
    g, _ = load_grid()
    inst = Instrument.load(FUTURES)
    last = date.fromisoformat(g["data"]["validation"][1])
    bars = load_bars(inst)
    bars = bars[bars.ts < pd.Timestamp(last) + pd.Timedelta(days=1)].reset_index(drop=True)
    market = Market(bars, inst)
    keep_out(market.days)
    with open(os.path.join(os.path.dirname(__file__), "views.py"), "rb") as f:
        code = f.read()
    key = canonical_hash([code.hex(), len(bars), list(cfgs[0].slots), g["grid"]["horizon_min"]])
    cache = os.path.join(OUT, f"views_{key}.pkl")
    if os.path.exists(cache):
        return market, pd.read_pickle(cache)
    v = build_views(market, cfgs[0].slots, load_overnight())
    v = add_targets(v, market, g["grid"]["horizon_min"], cfgs[0].flat_by_min)
    os.makedirs(OUT, exist_ok=True)
    v.to_pickle(cache)
    return market, v


def model_of(brain: str) -> str:
    return "gbm" if brain == "gbm" else "ridge"


def load_frozen() -> tuple[Config, dict]:
    with open(FROZEN, encoding="utf-8") as f:
        fz = json.load(f)
    if fz["grid_hash"] != file_hash(GRID):
        raise SystemExit("the plan changed after the configuration was frozen")
    return Config(**fz["config"]), fz


def replace_rules(change: dict) -> Config:
    return replace(load_frozen()[0], **change)


# ------------------------------------------------------------------ dev: choose once
def dev(_):
    if os.path.exists(FROZEN):
        raise SystemExit(f"{FROZEN} exists: the choice is made. A change is a new version with a new plan.")
    from joblib import Parallel, delayed
    g, cfgs = load_grid()
    market, v = history(cfgs)
    broker = PaperBroker(market.inst)
    d0, d1 = date.fromisoformat(g["data"]["dev_trade_from"]), date.fromisoformat(g["data"]["dev"][1])
    pool = v[v.day <= d1]
    target = pool[pool.day >= d0]
    days = [d for d in market.days if d0 <= d <= d1]
    jobs = sorted({(model_of(c.brain), c.horizon_min) for c in cfgs})
    fc = dict(zip(jobs, Parallel(n_jobs=4)(delayed(walk_forward)(pool, target, k, h) for k, h in jobs)))
    rows = []
    for c in cfgs:
        view = add_opinion(target, fc[(model_of(c.brain), c.horizon_min)], broker)
        tr = run_days(market, view, c, broker, days)
        once = run_days(market, view, c, broker, days, managed=False, only_first=True)
        gain = [t["net_r"] - left_alone(market, t, c, broker) for t in tr]
        rows.append(dict(config=c, res=summary(tr, days), once=summary(once, days), gain=float(np.mean(gain)) if gain else 0.0))
        r, o = rows[-1]["res"], rows[-1]["once"]
        print(f"{c.brain:12s} stop {c.stop_atr:.2f} exit at {c.exit_trend} x{c.exit_reads} | managed {r['trades']:4d} trades Rs {r['net_pnl']:>9,.0f} "
              f"R/trade {r.get('mean_r_trade', 0):+.3f} | decide once {o['trades']:4d} Rs {o['net_pnl']:>9,.0f} "
              f"{o.get('mean_r_trade', 0):+.3f} | managing adds {rows[-1]['gain']:+.3f} R")
    ok = [r for r in rows if r["res"]["trades"] >= 60]
    if not ok:
        raise SystemExit("no configuration made 60 trades; nothing frozen")
    best = max(ok, key=lambda r: r["res"]["sharpe_day"])
    with open(FROZEN, "w", encoding="utf-8") as f:
        json.dump(dict(written=_time.strftime("%Y-%m-%d %H:%M"), grid_hash=file_hash(GRID), configurations_tried=len(cfgs) + g["configurations_tried_before"],
                       config=asdict(best["config"]), dev=best["res"], dev_decide_once=best["once"], dev_managing_adds_r=best["gain"],
                       all_dev=[dict(brain=r["config"].brain, stop_atr=r["config"].stop_atr, exit_trend=r["config"].exit_trend, exit_reads=r["config"].exit_reads,
                                     trades=r["res"]["trades"], net_pnl=r["res"]["net_pnl"], sharpe_day=r["res"].get("sharpe_day"),
                                     managing_adds_r=r["gain"]) for r in rows]), f, indent=1)
    print("frozen:", best["config"].brain, best["config"].stop_atr, best["config"].exit_trend, best["config"].exit_reads)


# ------------------------------------------------------------------ exams: once each
def _shuffled(seeds, market, view, cfg, broker, days) -> np.ndarray:
    """The same agent with another day's opinions: right time of day, wrong information."""
    have = view.day.unique()
    donor = view.set_index(["day", "minute"])[["trend", "edge", "atr"]]
    out = []
    for seed in seeds:
        swap = dict(zip(have, np.random.default_rng(int(seed)).permutation(have)))
        x = donor.reindex(pd.MultiIndex.from_arrays([view.day.map(swap), view.minute]))
        v = view.assign(trend=np.nan_to_num(x.trend.to_numpy()),
                        edge=np.nan_to_num((x.edge / x.atr).to_numpy()) * view.atr.to_numpy())
        out.append(float(daily(run_days(market, v, cfg, broker, days), days).sum()))
    return np.array(out)


def recent_market(bars: pd.DataFrame | None = None, min_bars: int | None = None) -> Market:
    inst = Instrument.load(RECENT)
    return Market(load_bars(inst) if bars is None else bars, inst, min_bars)


def exam(args):
    from joblib import Parallel, delayed
    cfg, fz = load_frozen()
    g, _ = load_grid()
    d0, d1 = (date.fromisoformat(x) for x in g["data"][args.window])
    path = os.path.join(OUT, f"exam_{args.window}_{cfg.key()}.json")
    if os.path.exists(path):
        raise SystemExit(f"{args.window} was already opened for this configuration: {path}")
    market, pool = history([cfg])
    target = pool
    if args.window == "forward":
        bars = fetch_recent()
        market = recent_market(bars)
        target = add_targets(build_views(market, cfg.slots, fetch_overnight()), market, [cfg.horizon_min], cfg.flat_by_min)
        pool = pd.concat([pool, target], ignore_index=True)
    keep_out([d for d in market.days if d0 <= d <= d1])
    target = target[(target.day >= d0) & (target.day <= d1)]
    days = [d for d in market.days if target.day.min() <= d <= d1]
    broker = PaperBroker(market.inst)
    view = add_opinion(target, walk_forward(pool, target, model_of(cfg.brain), cfg.horizon_min), broker)
    tr = run_days(market, view, cfg, broker, days)
    gain = pd.Series(0.0, index=days)
    count = pd.Series(0, index=days)
    for t in tr:
        gain[t["day"]] += t["net_r"] - left_alone(market, t, cfg, broker)
        count[t["day"]] += 1
    seeds = np.array_split(np.arange(300), 8)
    null = np.concatenate(Parallel(n_jobs=8)(delayed(_shuffled)(x, market, view, cfg, broker, days) for x in seeds))
    total = float(daily(tr, days).sum())
    res = dict(window=args.window, days=[str(days[0]), str(days[-1])], config=fz["config"],
               managed=summary(tr, days),
               decide_once=summary(run_days(market, view, cfg, broker, days, managed=False, only_first=True), days),
               managing_adds=dict(r_per_trade=float(gain.sum() / max(count.sum(), 1)),
                                  r_per_trade_95=interval(gain.to_numpy(), count.to_numpy())),
               shuffled=dict(mean_total_r=float(null.mean()), total_r=total, p=float((1 + (null >= total).sum()) / (1 + len(null)))))
    if args.window == "validation":
        res["options"] = on_options(market, view, cfg, days)
    os.makedirs(OUT, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def on_options(market: Market, view: pd.DataFrame, cfg: Config, days) -> dict:
    """The same decisions, buying one at-the-money weekly option instead of the future."""
    inst = Instrument.load(OPTIONS)
    chain = OptionChain(data_path(inst.vehicle["options_path"]))
    chain.files = {e: f for e, f in chain.files.items() if e <= days[-1]}
    chain.expiries = sorted(chain.files)
    broker = PaperBroker(inst, chain)
    m2 = Market.__new__(Market)
    m2.__dict__.update(market.__dict__, inst=inst)
    return summary(run_days(m2, view, cfg, broker, days), days)


# ------------------------------------------------------------------ recent days and live
def _yahoo(interval_: str, rng: str) -> pd.DataFrame:
    import urllib.request
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/%5ENSEI?interval={interval_}&range={rng}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
        d = json.load(r)["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    ts = pd.to_datetime(d["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None)
    return pd.DataFrame({"ts": ts, "open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"]}).dropna()


def fetch_recent() -> pd.DataFrame:
    """Saved days from the older project plus Yahoo's last 7 days of 1-minute bars. New bars are kept for later."""
    new = _yahoo("1m", "7d").assign(volume=0.0)
    now = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).floor("min")
    new = new[(new.ts == new.ts.dt.floor("min")) & (new.ts < now)]
    keep = "data/live/NIFTY_1m.parquet"
    old = [load_bars(Instrument.load(RECENT))]
    if os.path.exists(keep):
        old.append(pd.read_parquet(keep))
    os.makedirs("data/live", exist_ok=True)
    mine = pd.concat(old[1:] + [new]).drop_duplicates("ts", keep="last").sort_values("ts")
    mine.to_parquet(keep)
    return pd.concat([old[0], mine]).drop_duplicates("ts", keep="last").sort_values("ts").reset_index(drop=True)


class LiveTrader:
    """Fits the frozen configuration once, then replays today's bars so far each time new ones arrive.
    The agent is deterministic and never reads ahead, so this equals having traded minute by minute."""

    def __init__(self, day: date, bars: pd.DataFrame, overnight):
        self.cfg, _ = load_frozen()
        self.day, self.overnight = day, overnight
        _, pool = history([self.cfg])
        market = recent_market(bars[bars.ts.dt.date < day])
        rv = build_views(market, self.cfg.slots, overnight)
        if len(rv):
            pool = pd.concat([pool, add_targets(rv, market, [self.cfg.horizon_min], self.cfg.flat_by_min)], ignore_index=True)
        pool = pool[pool.day < date(day.year, day.month, 1)]
        self.model = Forecaster(model_of(self.cfg.brain)).fit(pool, pool[f"y{self.cfg.horizon_min}"].to_numpy())

    def look(self, bars: pd.DataFrame) -> tuple:
        """Market and views from exactly these bars. Earlier days are built once. Views are rebuilt when a new decision
        time has come: a later candle cannot change an earlier view (tests/test_trader.py)."""
        is_today = (bars.ts >= pd.Timestamp(self.day)).to_numpy()
        past, today = bars[~is_today], bars[is_today]
        if getattr(self, "_past_n", None) != len(past):
            n = past.groupby(past.ts.dt.date).size()
            self._past, self._past_n = recent_market(past[past.ts.dt.date.isin(n[n >= 300].index)], 0), len(past)
            self._view_key = None
        one = recent_market(today, 0)
        market = copy.copy(self._past)
        market.sessions = self._past.sessions + one.sessions
        market.days = self._past.days + one.days
        market.pos = {d: k for k, d in enumerate(market.days)}
        i = market.pos[self.day]
        s = market.sessions[i]
        ready = tuple(k for m in self.cfg.slots if (k := s.idx_at(m - 1)) is not None)
        if self._view_key != ready:
            market.daily = market._daily()
            self._view = day_view(market, i, self.cfg.slots, price_agents(market), self.overnight) if ready else pd.DataFrame()
            self._view_key = ready
        return market, i, self._view

    def step(self, bars: pd.DataFrame, cfg: Config | None = None, options: PaperBroker | None = None, **kw) -> dict:
        """kw: carried, night and guards, as in run_day. options: a broker that buys options instead of the future."""
        cfg = cfg or self.cfg
        if kw.get("carried"):
            kw["carried"] = copy.deepcopy(kw["carried"])       # each replay starts from the same trade
        market, i, view = self.look(bars)
        events: list = []
        trades, still = [], None
        if len(view) or kw.get("carried"):
            broker = PaperBroker(market.inst)
            if len(view):
                view = add_opinion(view, self.model.predict(view), broker)
            else:
                view = pd.DataFrame(columns=["k"])
            if options is not None:
                broker, market.inst = options, options.inst
            trades, still = run_day(market, i, view, cfg, broker, log=lambda kind, ts, **x: events.append((kind, ts, x)), **kw)
        return dict(events=events, trades=trades, open=still, last=float(market.sessions[i].c[-1]))


def show(e) -> str:
    kind, ts, kw = e
    return f"{ts:%H:%M}  {kind:12s} " + "  ".join(f"{k}={v}" for k, v in kw.items() if v is not None)


def day_cmd(args):
    bars = fetch_recent()
    day = date.fromisoformat(args.date) if args.date else bars.ts.iloc[-1].date()
    bars = bars[bars.ts.dt.date <= day]
    r = LiveTrader(day, bars, fetch_overnight()).step(bars)
    for e in r["events"]:
        print(show(e))
    print(f"{day}: {len(r['trades'])} trades, net Rs {sum(t['net_pnl'] for t in r['trades']):,.0f} (paper)"
          + (f", still open: {r['open']}" if r["open"] else ""))


def live(_):
    trader, audit, seen = None, None, 0
    while True:
        now = datetime.now(tz=pd.Timestamp.now(tz="Asia/Kolkata").tzinfo)
        hm = (now.hour, now.minute)
        if now.weekday() > 4 or hm > (15, 31):
            print("market closed")
            break
        if hm >= (9, 16):
            try:
                bars = fetch_recent()
                if bars.ts.iloc[-1].date() == now.date():
                    if trader is None:
                        trader = LiveTrader(now.date(), bars, fetch_overnight())
                        os.makedirs(os.path.join(OUT, "live"), exist_ok=True)
                        audit = AuditLog(os.path.join(OUT, "live", f"{now:%Y-%m-%d_%H%M}.jsonl"))
                        audit.write("start", config=asdict(trader.cfg), real_money=False)
                    r = trader.step(bars)
                    for e in r["events"][seen:]:
                        print(show(e))
                        audit.write(e[0], time=e[1], **e[2])
                    seen = len(r["events"])
            except Exception as err:      # a feed hiccup must not end the session; nothing real is at stake
                print("feed or processing error:", repr(err))
        _time.sleep(62 - datetime.now().second)
    if audit:
        audit.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agentic.trader")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dev").set_defaults(f=dev)
    e = sub.add_parser("exam")
    e.add_argument("window", choices=["validation", "forward"])
    e.set_defaults(f=exam)
    d = sub.add_parser("day")
    d.add_argument("date", nargs="?")
    d.set_defaults(f=day_cmd)
    sub.add_parser("live").set_defaults(f=live)
    a = ap.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main()
