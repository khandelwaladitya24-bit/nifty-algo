"""The trading desk: one process that never clocks off. PAPER MONEY ONLY.

    python -m agentic.desk run          # leave it on, day and night, weekends too
    python -m agentic.desk run --ai     # the same, and an AI reads the news (paid API calls)
    python -m agentic.desk once         # one look at the world now
    python -m agentic.desk status       # accounts, open trades, active warnings

While NIFTY trades it follows every minute and decides every 5. When NIFTY is shut it watches world
markets and headlines, keeps an up-to-date view of the next open, and may decide to close a carried trade.
Orders can only be filled when NIFTY trades, so a decision made at night is carried out at the open.

Three paper accounts run side by side on the same information:
  main     NIFTY futures, the rules that did best in research
  free     futures with more freedom: carries longs and shorts, and decides at the open from what happened overnight
  options  buys a call for a rise and a put for a fall, always flat at 15:15 (agentic/options.py)
A file named KILL in the project folder closes everything and stops new trades.
"""
from __future__ import annotations

import argparse
import json
import os
import time as _time
from dataclasses import asdict, fields, replace
from datetime import date, datetime, time, timedelta

import pandas as pd

from .audit import AuditLog
from .broker import Position
from .options import OPTIONS_ACCOUNT, LiveChain, options_broker
from .options import config as options_config
from .news import NewsReader, fetch_headlines
from .overnight import gaps, load_frozen
from .trader import Guard, LiveTrader, decide_open, fetch_recent, history, recent_market, show
from .types import Proposal, to_jsonable
from .views import fetch_overnight
from .world import FACTORS, IST, NightModel, fetch_history, live_changes, night_changes, shocks, snapshot

HOME = "research/desk"
OPEN, CLOSE = time(9, 15), time(15, 30)


def accounts() -> dict:
    main = load_frozen()
    return {"main": main, "free": replace(main, carry="trend", at_open="night"), OPTIONS_ACCOUNT: options_config()}


def holidays(path: str = "config/nse_holidays.csv") -> set:
    out = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                out.add(date.fromisoformat(line[:10]))
            except ValueError:
                pass
    return out


def next_session(now: datetime, shut: set) -> date:
    """Today until 15:30 on a trading day, otherwise the next trading day."""
    d = now.date() if now.time() < CLOSE else now.date() + timedelta(days=1)
    while d.weekday() > 4 or d in shut:
        d += timedelta(days=1)
    return d


# ------------------------------------------------------------------ memory across restarts
def pack(pos: dict) -> dict:
    p = pos["p"]
    x = {f.name: getattr(p, f.name) for f in fields(Position) if f.name not in ("proposal", "candles")}
    return to_jsonable(dict(best=pos["best"], position=x, proposal=asdict(p.proposal)))


def unpack(x: dict) -> dict:
    q, p = dict(x["proposal"]), dict(x["position"])
    q["ts"], q["time_exit"] = datetime.fromisoformat(q["ts"]), time.fromisoformat(q["time_exit"])
    p["entry_time"] = datetime.fromisoformat(p["entry_time"])
    if "expiry" in p["contract"]:
        p["contract"] = dict(p["contract"], expiry=date.fromisoformat(str(p["contract"]["expiry"])))
    return dict(best=x["best"], p=Position(proposal=Proposal(**q), **p))


class Desk:
    def __init__(self, home: str = HOME, reader: NewsReader | None = None, kill: str = "KILL"):
        self.home, self.reader, self.kill = home, reader, kill
        self.cfgs = accounts()
        self.path = os.path.join(home, "state.json")
        self.state = dict(last_done=None, night={}, guards=[], accounts={n: dict(carried=None, trades=[]) for n in self.cfgs})
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.state = json.load(f)
        for n in self.cfgs:                 # an account added since the last run starts flat
            self.state["accounts"].setdefault(n, dict(carried=None, trades=[]))
        self.chain = LiveChain()
        self.trader, self.seen, self.model, self.plan = None, {}, None, None
        os.makedirs(home, exist_ok=True)
        self.audit = AuditLog(os.path.join(home, f"log_{datetime.now():%Y-%m-%d_%H%M%S}.jsonl"))
        self.audit.write("start", real_money=False, accounts={n: asdict(c) for n, c in self.cfgs.items()}, ai=reader is not None)

    def save(self):
        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=1, default=str)
        os.replace(self.path + ".tmp", self.path)

    def say(self, now: datetime, who: str, text: str, **data):
        print(f"{now:%d %b %H:%M}  {who:6s} {text}", flush=True)
        self.audit.write("note", time=now, who=who, text=text, **data)

    # -------------------------------------------------------------- warnings
    def guards(self) -> tuple:
        return tuple(Guard(datetime.fromisoformat(g["start"]), datetime.fromisoformat(g["until"]), tuple(g["directions"]),
                           g["close"], g["reason"]) for g in self.state["guards"])

    def warn(self, now: datetime, g: Guard):
        """Keep a new warning. One that is already active for the same cause is not repeated."""
        cause = g.reason[:25]
        if any(o.reason[:25] == cause and o.directions == g.directions and o.until > now and o.close >= g.close for o in self.guards()):
            return
        self.state["guards"].append(to_jsonable(asdict(g)))
        side = " and ".join("longs" if d == 1 else "shorts" for d in g.directions)
        self.say(now, "guard", f"{'close' if g.close else 'no new'} {side} until {g.until:%d %b %H:%M}: {g.reason}")

    def carried(self) -> dict:
        return {n: unpack(a["carried"]) for n, a in self.state["accounts"].items() if a["carried"]}

    # -------------------------------------------------------------- the world
    def look_around(self, now: datetime, prev: date, session: date, snap: dict, headlines: list, table: pd.DataFrame):
        """World markets and news, at any hour. Updates warnings and the plan for the next open."""
        if os.path.exists(self.kill):
            self.warn(now, Guard(now, now + timedelta(days=1), (1, -1), True, "KILL file: stop everything"))
        for side, why in shocks(snap, now):
            self.warn(now, Guard(now, now + timedelta(hours=2), (side,), True, why))
        if self.reader is not None:
            found, note = self.reader.read(now, headlines, self.positions())
            for g in found:
                self.warn(now, g)
            self.audit.write("news", time=now, note=note, headlines=len(headlines))
        if now >= datetime.combine(session, OPEN) or self.model is None:
            return
        x = live_changes(table, snap, prev)
        known = int(x.notna().sum())
        if known < 6:
            self.say(now, "night", f"only {known} of {len(x)} world markets answered; no view of the open")
            self.state["night"].pop(str(session), None)
            return
        gap = float(self.model.predict(x.to_frame().T).iloc[0])
        self.state["night"][str(session)] = gap
        why = ", ".join(f"{FACTORS[n][1]} {x[n]:+.1f}%" for n in self.model.parts(x).index[:3])
        plan = []
        for name, pos in self.carried().items():
            d = pos["p"].proposal.direction
            keep, reason = decide_open(self.cfgs[name], d, gap)
            g = next((g for g in self.guards() if g.close and d in g.directions and g.start <= datetime.combine(session, OPEN) < g.until), None)
            if g:
                keep, reason = False, g.reason
            plan.append(f"{name}: {'keep' if keep else 'close'} the {'long' if d == 1 else 'short'} ({reason})")
        plan = "; ".join(plan) or "no trade is being carried"
        if self.plan is None or self.plan[0] != plan or abs(self.plan[1] - gap) >= 0.15:
            self.say(now, "night", f"NIFTY expected to open {gap:+.2f}% on {session:%a %d %b} ({why}). Plan: {plan}", changes=x.round(3).to_dict())
        self.plan = (plan, gap)

    def positions(self) -> list[str]:
        return ["long" if p["p"].proposal.direction == 1 else "short" for p in self.carried().values()] + list(getattr(self, "open_now", []))

    # -------------------------------------------------------------- a NIFTY session
    def trade(self, day: date, bars: pd.DataFrame, overnight, now: datetime, final: bool, late: bool = False):
        if self.trader is None or self.trader.day != day:
            self.trader, self.seen = LiveTrader(day, bars[bars.ts.dt.date <= day], overnight), {}
        self.open_now, self.last, done = [], {}, {}
        for name, cfg in self.cfgs.items():
            acc, seen, kw = self.state["accounts"][name], bars[bars.ts.dt.date <= day], {}
            if name == OPTIONS_ACCOUNT:
                self.chain.now = now
                if day == clock().date() and not final:      # let the option feed catch up with the index feed
                    seen = seen[seen.ts + timedelta(minutes=2) <= now]
                kw = dict(options=options_broker(self.chain, sum(t["net_pnl"] for t in acc["trades"])))
            try:
                done[name] = self.trader.step(seen, cfg, carried=unpack(acc["carried"]) if acc["carried"] else None,
                                              night=self.state["night"].get(str(day)), guards=self.guards(), **kw)
            except Exception as e:           # the option feed is separate: its failure must not stop the futures accounts
                if name != OPTIONS_ACCOUNT:
                    raise
                text = f"no option prices ({repr(e)[:150]})" + ("; this day is missing from the account" if final else "")
                if text != getattr(self, "_option_error", None):
                    self.say(now, name, text)
                self._option_error = text
                if final:
                    acc.setdefault("missing", []).append(str(day))
        for name, r in done.items():
            acc = self.state["accounts"][name]
            events, self.last[name] = r["events"], r
            for e in events[self.seen.get(name, 0):]:
                self.audit.write(e[0], account=name, time=e[1], late=late, **e[2])
                if e[0] not in ("HOLD", "STAND_ASIDE"):
                    print(f"{day:%d %b} {show(e)[:6]} {name:6s} {show(e)[7:]}", flush=True)
            self.seen[name] = len(events)
            if r["open"]:
                self.open_now.append("long" if r["open"]["direction"] == 1 else "short")
            if final:
                acc["trades"] += [dict(entry_day=str(t["entry_day"]), day=str(t["day"]), direction=t["direction"], entry=t["entry_price"],
                                       exit=t["exit_price"], net_pnl=t["net_pnl"], net_r=round(t["net_r"], 3), why=t["why"], late=late,
                                       **(dict(contract=t["contract"], qty=t["qty"], planned_loss=t["planned_loss"], costs=t["costs"])
                                          if t["contract"] else {}))
                                  for t in r["trades"]]
                acc["carried"] = pack(r["open"]["pos"]) if r["open"] else None      # also when the day's data ended early
                self.say(now, name, f"{day:%d %b} done: {len(r['trades'])} trades, Rs {sum(t['net_pnl'] for t in r['trades']):,.0f} on paper"
                         + (", one trade carried overnight" if acc["carried"] else ""))
        if final:
            self.state["last_done"], self.open_now = str(day), []
            self.state["guards"] = [g for g in self.state["guards"] if datetime.fromisoformat(g["until"]) > now]
            self.save()

    def catch_up(self, bars: pd.DataFrame, overnight, now: datetime):
        """Finish sessions that ended while the desk was off. They are marked late: nobody watched the news then."""
        n = bars.groupby(bars.ts.dt.date).size()
        done = [d for d, k in n.items() if k >= 300 and datetime.combine(d, CLOSE) < now]
        if self.state["last_done"] is None and done:
            self.state["last_done"] = str(done[-1])        # a new desk starts now, not in the past
            self.save()
        for d in done:
            if str(d) > self.state["last_done"]:
                self.trade(d, bars, overnight, now, final=True, late=now - datetime.combine(d, CLOSE) > timedelta(minutes=30))

    def learn_nights(self, table: pd.DataFrame, bars: pd.DataFrame):
        old, _ = history([self.cfgs["main"]])
        new = recent_market(bars)
        X = pd.concat([night_changes(table, m.days) for m in (old, new)])
        y = pd.concat([gaps(m) for m in (old, new)])
        self.model = NightModel().fit(X, y.reindex(X.index))


# ------------------------------------------------------------------ the loop
def clock() -> datetime:
    return pd.Timestamp.now(tz=IST).tz_localize(None).to_pydatetime()


def run(args, once: bool = False):
    desk = Desk(reader=NewsReader(os.path.join(HOME, "ai_news.jsonl")) if args.ai else None)
    shut = holidays()
    looked, learned = None, None
    print("Paper desk running. Ctrl+C stops it; it picks up where it left off." if not once else "One look at the world (paper desk).")
    while True:
        now = clock()
        try:
            session = next_session(now, shut)
            trading = now.date() == session and OPEN <= now.time() < CLOSE
            if learned != now.date():
                overnight, table, bars = fetch_overnight(), fetch_history(), fetch_recent()
                desk.learn_nights(table, bars)
                learned = now.date()
            else:
                bars = fetch_recent() if trading or looked is None or now - looked >= timedelta(minutes=30) else bars
            desk.catch_up(bars, overnight, now)
            if looked is None or now - looked >= timedelta(minutes=10 if trading else 30):
                looked = now
                headlines, dead = fetch_headlines(now)
                if dead:
                    desk.say(now, "news", f"no answer from {', '.join(dead)}")
                prev = date.fromisoformat(desk.state["last_done"])
                snap = snapshot(now, prev)
                desk.look_around(now, prev, session, snap, headlines, table)
                if once:
                    for n, x in snap.items():
                        print(f"   {FACTORS[n][1]:28s} {x['price']:>12,.2f}   last hour {x['hour_pct']:+.2f}%   at {x['time']:%d %b %H:%M}")
                    print(f"   {len(headlines)} headlines in 18 hours, latest: {headlines[0]['title'] if headlines else '-'}")
                desk.save()
            if trading and (bars.ts.dt.date == session).any():
                desk.trade(session, bars, overnight, now, final=False)
        except Exception as e:      # a dead feed must not end the watch; nothing real is at stake
            desk.say(now, "error", repr(e)[:300])
            if once:
                raise
        if once:
            break
        _time.sleep(62 - datetime.now().second if OPEN <= now.time() <= time(15, 45) else 300)


def status(_):
    path = os.path.join(HOME, "state.json")
    if not os.path.exists(path):
        raise SystemExit("the desk has not run yet")
    with open(path, encoding="utf-8") as f:
        s = json.load(f)
    print(f"Paper money. Last finished session: {s['last_done']}")
    for n, a in s["accounts"].items():
        print(f"{n}: {len(a['trades'])} trades, Rs {sum(t['net_pnl'] for t in a['trades']):,.0f}"
              + (f"; no option prices on {', '.join(a['missing'])}" if a.get("missing") else ""))
        if a["carried"]:
            p = a["carried"]
            print(f"   carrying a {'long' if p['proposal']['direction'] == 1 else 'short'} from {p['position']['entry_price']:,.1f}")
        for t in a["trades"][-5:]:
            print(f"   {t['entry_day']} to {t['day']}  {'long ' if t['direction'] == 1 else 'short'} Rs {t['net_pnl']:>9,.0f}  {t['why']}")
    for g in s["guards"]:
        print(f"warning until {g['until']}: {g['reason']}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m agentic.desk")
    ap.add_argument("command", choices=["run", "once", "status"])
    ap.add_argument("--ai", action="store_true", help="let an AI read the headlines (paid API calls)")
    a = ap.parse_args(argv)
    status(a) if a.command == "status" else run(a, once=a.command == "once")


if __name__ == "__main__":
    main()
