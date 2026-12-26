"""Tests of the option account: what is bought, the planned risk, the feed, and that its failure harms nobody else."""
import gzip
import json
import os
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from agentic import desk as D
from agentic import options as O
from agentic.data import Market, t_
from agentic.trader import add_opinion, day_view, price_agents, run_day
from agentic.types import Proposal
from algo.pricing import black76, year_frac
from test_trader import CFG, ROOT, _inst, _shape_day, bars  # noqa: F401


@pytest.fixture(autouse=True)
def _root(monkeypatch):
    monkeypatch.chdir(ROOT)


class ModelChain:
    """Option prices computed from the index path, one weekly expiry."""
    def __init__(self, m, cut=None): self.m, self.cut = m, cut
    def expiry_for(self, day, max_days, min_days=1): return day + timedelta(days=5)
    def contract_day(self, e, day, k, right):
        s = self.m.sessions[self.m.pos[day]]
        f = lambda x: np.array([black76(v, k, year_frac(t, e), 0, 0.13, right) for v, t in zip(x, s.ts)])
        o, c = f(s.o), f(s.c)
        df = pd.DataFrame(dict(open=o, high=np.maximum(o, c), low=np.minimum(o, c), close=c), index=pd.DatetimeIndex(s.ts))
        return df if self.cut is None else df.iloc[:self.cut]


def _day(bars, moves, itm=2, **buy):
    df, day = _shape_day(bars, moves)
    m = Market(df, O.instrument(itm_steps=itm, expiry_min_days=1, **buy), 0)
    v = day_view(m, m.pos[day], CFG.slots, price_agents(m), None)
    return m, day, add_opinion(v, np.zeros(len(v)), O.PaperBroker(_inst()))


def test_the_account_buys_at_the_money_only():
    c = O.load_choice()["buy"]
    b = O.PaperBroker(O.instrument(**c), ModelChain(None))
    for d, right in ((1, "CE"), (-1, "PE")):
        p = Proposal("x", "", datetime(2026, 12, 24, 9, 45), 29, d, 25414.25, 25414.25 - d * 110, None, t_("15:15"))
        got = b.contract_for(date(2026, 12, 24), p)
        assert (got["strike"], got["right"]) == (25400, right)


def _b(m, itm=2, cut=None, **buy):
    return O.PaperBroker(O.instrument(itm_steps=itm, expiry_min_days=1, **buy), ModelChain(m, cut))


@pytest.mark.parametrize("end,right,sign", [(350, "CE", 1), (-350, "PE", -1)])
def test_it_always_buys_and_gains_when_right(bars, end, right, sign):
    m, day, v = _day(bars, [(0, 0), (375, end)])
    log = []
    tr, _ = run_day(m, m.pos[day], v, CFG, _b(m), log=lambda k, t, **x: log.append((k, x)))
    t = tr[0]
    fill = next(x for k, x in log if k == "FILL")
    assert fill["side"] == "BUY" and t["contract"].endswith(right) and t["net_pnl"] > 0
    strike = int(t["contract"].split()[1][:-2])
    assert strike == round(t["spot_ref"] / 50) * 50 - sign * 100          # 100 points in the money
    assert t["gross_pnl"] == pytest.approx((t["exit_price"] - t["entry_price"]) * t["qty"], abs=1)
    assert t["exit_time"].time() <= t_("15:16")


def test_planned_risk_is_what_a_fast_stop_costs(bars):
    m, day, _ = _day(bars, [(0, 0), (30, 0), (31, -130), (375, -130)])
    s, b = m.sessions[m.pos[day]], _b(m)
    p = Proposal("x", "", s.ts[29], 29, 1, float(s.c[29]), float(s.c[29]) - 100, None, t_("15:15"))
    pos, _ = b.try_enter(s, p, 30)
    r = b.close(s, pos, 30, "stop")
    assert -1.45 < r["net_r"] < -0.95                 # the minute's low lies 30 points beyond the stop
    assert pos.planned_loss < pos.entry_price * pos.qty + 100


def test_cutting_the_option_prices_changes_nothing_earlier(bars):
    m, day, v = _day(bars, [(0, 0), (150, 300), (375, -350)])
    def events(cut):
        log = []
        run_day(m, m.pos[day], v, CFG, _b(m, cut=cut), log=lambda k, t, **x: log.append((k, t, x)))
        return log
    full, part = events(None), events(120)
    edge = m.sessions[m.pos[day]].ts[119]
    assert [e for e in full if e[1] <= edge] == [e for e in part if e[1] <= edge]


def test_a_day_without_a_single_print_is_worth_its_exercise_value(bars):
    m, day, _ = _day(bars, [(0, 0), (375, 0)])
    s, b = m.sessions[m.pos[day]], _b(m)
    p = Proposal("x", "", s.ts[29], 29, 1, float(s.c[29]), float(s.c[29]) - 100, None, t_("15:15"))
    pos, _ = b.try_enter(s, p, 30)
    pos.candles = None
    assert b.exit_price(s, pos, 200, "time") == pytest.approx(max(s.c[200] - pos.contract["strike"], 0.05))


def _feed(day, candles):
    exp = pd.Timestamp("2026-12-29 23:59", tz="Asia/Kolkata").value // 10**6
    master = gzip.compress(json.dumps([dict(segment="NSE_FO", underlying_symbol="NIFTY", instrument_type="PE", strike_price=25400.0,
                                            expiry=exp, instrument_key="NSE_FO|1")]).encode())
    return lambda url: master if url.endswith(".gz") else json.dumps(dict(data=dict(candles=candles if "intraday" not in url else []))).encode()


def test_the_feed_never_hands_out_an_open_candle(tmp_path, monkeypatch):
    monkeypatch.setattr(O.LiveChain, "HOME", str(tmp_path))
    day = date(2026, 12, 23)
    rows = [[f"2026-12-23T{h:02d}:{m:02d}:00+05:30", 10 + m, 11 + m, 9 + m, 10 + m, 5, 5] for h, m in ((9, 17), (9, 16), (9, 15))]
    c = O.LiveChain(datetime(2026, 12, 23, 9, 17), _feed(day, rows))
    e = date(2026, 12, 29)
    assert list(c.contract_day(e, day, 25400, "PE").open) == [25, 26]
    c.now = datetime(2026, 12, 23, 9, 18)
    assert len(c.contract_day(e, day, 25400, "PE")) == 3 and len(os.listdir(tmp_path)) == 1
    assert c.contract_day(e, day, 99999, "PE") is None
    assert c.expiry_for(day, 12) == e
    assert c.expiry_for(date(2026, 12, 21), 12) is None            # the 22 December contract has expired and is not listed
    with pytest.raises(RuntimeError, match="no candles"):
        O.LiveChain(None, _feed(day, [])).contract_day(e, date(2026, 12, 22), 25400, "PE")


@pytest.mark.parametrize("final", [False, True])
def test_a_dead_option_feed_does_not_stop_the_other_accounts(bars, tmp_path, monkeypatch, final):
    m, day, v = _day(bars, [(0, 0), (375, 350)])
    m.inst = _inst()

    class Trader:
        def __init__(self, d, b, o): self.day = d
        def step(self, b, cfg, options=None, **kw):
            if options is not None:
                raise OSError("feed down")
            t, o = run_day(m, m.pos[day], v, cfg, O.PaperBroker(_inst()), **kw)
            return dict(events=[], trades=t, open=o)
    monkeypatch.setattr(D, "LiveTrader", Trader)
    k = D.Desk(str(tmp_path))
    raw = pd.DataFrame(dict(ts=m.sessions[m.pos[day]].ts))
    k.trade(day, raw, None, datetime.combine(day, D.CLOSE), final=final)
    a = k.state["accounts"]
    assert set(k.last) == {"main", "free"} and a["options"]["trades"] == []
    assert a["options"].get("missing", []) == ([str(day)] if final else [])
    if final:
        assert (a["main"]["trades"] or a["main"]["carried"]) and k.state["last_done"] == str(day)


def test_an_option_position_survives_a_restart(bars):
    m, day, _ = _day(bars, [(0, 0), (375, 0)])
    s, b = m.sessions[m.pos[day]], _b(m)
    p = Proposal("x", "", s.ts[29], 29, 1, float(s.c[29]), float(s.c[29]) - 100, None, t_("15:15"))
    pos, _ = b.try_enter(s, p, 30)
    back = D.unpack(json.loads(json.dumps(D.pack(dict(best=0.0, p=pos)), default=str)))["p"]
    assert back.contract == pos.contract
    b.new_day(s, back)
    assert b.close(s, back, 100, "time")["net_pnl"] == b.close(s, pos, 100, "time")["net_pnl"]


SIZE = dict(itm=0, risk_per_trade=6000, risk_share=0.03)


def _long(m, day, b, at=30):
    s = m.sessions[m.pos[day]]
    p = Proposal("x", "", s.ts[at - 1], at - 1, 1, float(s.c[at - 1]), float(s.c[at - 1]) - 100, None, t_("15:15"))
    return b.try_enter(s, p, at)


def test_size_follows_the_risk_budget_and_shrinks_after_losses(bars):
    m, day, _ = _day(bars, [(0, 0), (375, 0)])
    one, _ = _long(m, day, _b(m, itm=0))
    b = _b(m, **SIZE)
    pos, _ = _long(m, day, b)
    lots = pos.contract["lots"]
    assert lots >= 1 and pos.qty == one.qty * lots and pos.planned_loss <= 6000 < one.planned_loss * (lots + 1)
    assert pos.entry_price * pos.qty <= b.inst.account["max_premium_outlay"]
    b.balance = 900_000
    assert b.budget() == 6000 and b.limits()["daily_loss_limit"] == 6000        # gains never raise the risk
    b.balance = 100_000
    assert b.budget() == 3000 and b.limits()["daily_loss_limit"] == 3000
    b.balance = 1_000
    assert _long(m, day, b) == (None, "one_lot_risks_too_much")


def test_a_target_sells_when_nifty_gets_there(bars):
    from dataclasses import replace
    m, day, v = _day(bars, [(0, 0), (375, 900)])
    tr, _ = run_day(m, m.pos[day], v, replace(CFG, target_r=1.5), _b(m, **SIZE))
    s, t = m.sessions[m.pos[day]], tr[0]
    assert t["exit_reason"] == "target" and t["net_pnl"] > 0
    goal = t["spot_ref"] + 1.5 * t["r_points"]
    j = s.ts.index(t["exit_time"] - timedelta(minutes=1))
    assert s.h[j] >= goal > s.h[s.ts.index(t["entry_time"]):j].max()


def test_selling_half_keeps_the_books_straight(bars):
    from dataclasses import replace
    m, day, v = _day(bars, [(0, 0), (375, 900)])
    b = _b(m, itm=0, risk_per_trade=20000)
    b.inst.account.update(max_premium_outlay=100000)
    tr, _ = run_day(m, m.pos[day], v, replace(CFG, half_r=1.0), b)
    first = [t for t in tr if t["entry_time"] == tr[0]["entry_time"]]
    assert len(first) == 2 and first[0]["why"] == "half sold at the target"
    pos, _ = _long(m, day, b)
    before = (pos.qty, pos.planned_loss, pos.entry_cost, pos.contract["lots"])
    half = b.split(pos)
    assert (half.qty + pos.qty, half.contract["lots"] + pos.contract["lots"]) == (before[0], before[3])
    assert half.planned_loss + pos.planned_loss == pytest.approx(before[1]) and half.entry_cost + pos.entry_cost == pytest.approx(before[2])


def test_the_side_of_the_last_days_uses_earlier_days_only(bars):
    from dataclasses import replace
    m, day, v = _day(bars, [(0, 0), (375, 900)])
    i, cfg = m.pos[day], replace(CFG, with_days=10)
    past = [x.c[-1] for x in m.sessions[i - 10:i]]
    tr, _ = run_day(m, i, v, cfg, _b(m, **SIZE))
    assert bool(tr) == (past[-1] > np.mean(past))


def test_the_account_uses_the_frozen_rules():
    ch = json.load(open(O.FROZEN4))["choice"]
    b, c = O.options_broker(None, booked=-150_000), O.config()
    assert b.balance == 50_000 and b.v["spend"] == ch["buy"]["spend"] and {k: getattr(c, k) for k in ch["rules"]} == ch["rules"]


FULL = dict(itm=0, spend=200_000, spend_from_balance=True)


def test_the_full_amount_is_spent_but_never_more_than_is_left(bars):
    m, day, _ = _day(bars, [(0, 0), (375, 0)])
    b = _b(m, **FULL)
    for balance, today in ((200_000, 0), (500_000, 0), (90_000, 0), (90_000, -30_000)):
        b.balance, b.today = balance, today
        money = min(200_000, balance + today)
        pos, _ = _long(m, day, b)
        paid = pos.entry_price * pos.qty + pos.entry_cost
        assert money - 1.01 * paid / pos.contract["lots"] < paid <= money
        assert pos.planned_loss < money + 1000
    b.balance, b.today = 1_000, 0
    assert _long(m, day, b) == (None, "not_enough_money")


def test_large_orders_pay_for_every_order(bars):
    m, day, _ = _day(bars, [(0, 0), (375, 0)])
    b = _b(m, **FULL)
    assert b._option_cost(1, 100, 1756, day) - b._option_cost(1, 100, 1755, day) == pytest.approx(23.6, abs=0.1)


def test_the_stop_goes_to_break_even_and_only_forward(bars):
    from dataclasses import replace
    m, day, v = _day(bars, [(0, 0), (150, 300), (375, -350)])
    cfg = replace(CFG, trail_always=True, lock_after_r=1.0, trail_r=99)
    log = []
    tr, _ = run_day(m, m.pos[day], v, cfg, _b(m, itm=0), log=lambda k, t, **x: log.append((k, x)))
    assert tr[0]["why"] in ("tightened stop hit", "the market now clearly points the other way") and tr[0]["direction"] == 1
    moves = [x for k, x in log if k == "TIGHTEN"]
    assert f"{tr[0]['spot_ref']:,.1f}" in moves[0]["reason"]                  # break-even, once for this trade
    follow = replace(cfg, trail_r=1.0)
    log.clear()
    run_day(m, m.pos[day], v, follow, _b(m, itm=0), log=lambda k, t, **x: log.append((k, x)))
    first = []
    for k, x in log:
        if k == "EXIT":
            break
        if k == "TIGHTEN":
            first.append(float(x["reason"].split()[-1].replace(",", "")))
    assert len(first) > 2 and first == sorted(first)


def _premium(bars, moves, **rules):
    """One call bought at 09:45, with the stop on the option's own price."""
    m, day, v = _day(bars, moves, itm=0)
    log = []
    c = replace(CFG, stop_atr=5.0, exit_trend=-9.0, max_entries=1, **rules)
    b = _b(m, itm=0)
    tr, _ = run_day(m, m.pos[day], v, c, b, log=lambda k, ts, **x: log.append((k, ts, x)))
    return m, day, b, tr


def test_the_option_price_stop_sells_at_the_first_touch(bars):
    path = [(0, 0), (60, 60), (375, -260)]
    m, day, b, tr = _premium(bars, path, premium_stop=0.3)
    t = tr[0]
    assert t["why"] == "option price stop hit"
    df = b.chain.contract_day(day + timedelta(days=5), day, int(t["contract"].split()[1][:-2]), t["contract"][-2:])
    held = df.loc[t["entry_time"]:]
    first = held.index[held.low <= 0.7 * t["entry_price"] + 0.005][0]
    assert t["exit_time"] == first + timedelta(minutes=1)
    assert t["exit_price"] < 0.7 * t["entry_price"] + 0.01      # never a better price than the level
    assert _premium(bars, path)[3][0]["net_pnl"] < t["net_pnl"]


def test_the_trailing_option_stop_uses_earlier_closes_and_never_loosens(bars):
    m, day, b, tr = _premium(bars, [(0, 0), (150, 300), (375, -100)], premium_stop=0.3, premium_trail=True)
    t = tr[0]
    df = b.chain.contract_day(day + timedelta(days=5), day, int(t["contract"].split()[1][:-2]), t["contract"][-2:]).loc[t["entry_time"]:]
    level = 0.7 * np.maximum(t["entry_price"], df.close.cummax().shift(1).fillna(0))
    assert t["why"] == "option price stop hit" and t["exit_time"] == df.index[df.low <= level + 0.005][0] + timedelta(minutes=1)
    assert t["net_pnl"] > 0


def test_the_stop_plan_is_unchanged_since_the_choice():
    from agentic import stops
    with open(stops.FROZEN, encoding="utf-8") as f:
        assert json.load(f)["grid_hash"] == stops.file_hash(stops.GRID)
