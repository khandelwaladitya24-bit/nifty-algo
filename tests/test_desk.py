"""Tests of the round-the-clock paper desk: carrying, night decisions, warnings, news reader, restarts."""
import json
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from agentic import desk as D
from agentic.broker import PaperBroker
from agentic.data import Market
from agentic.news import NewsReader, ask_claude
from agentic.trader import Guard, add_opinion, decide_close, decide_open, run_day, run_days
from agentic.views import build_views, day_view, price_agents
from agentic.world import FACTORS, live_changes, night_changes, shocks
from test_trader import CFG, ROOT, _inst, _shape_day, bars  # noqa: F401

CARRY = replace(CFG, carry="trend", at_open="night")


@pytest.fixture(autouse=True)
def _root(monkeypatch):
    monkeypatch.chdir(ROOT)


def _two_days(bars, gap):
    """Day 25 climbs all day; day 26 opens `gap` points away and then drifts sideways."""
    df, day = _shape_day(bars, [(0, 0), (375, 400)])
    nxt = sorted(bars.ts.dt.date.unique())[25]
    b = bars[bars.ts.dt.date == nxt].copy()
    path = df.close.iloc[-1] + gap + np.sin(np.arange(len(b) + 1) / 9) * 5
    b["open"], b["close"] = path[:-1], path[1:]
    b["high"], b["low"] = b[["open", "close"]].max(axis=1) + 1, b[["open", "close"]].min(axis=1) - 1
    m = Market(pd.concat([df, b], ignore_index=True), _inst(), 0)
    v = build_views(m, CARRY.slots, None, [day, nxt])
    return m, add_opinion(v, np.zeros(len(v)), PaperBroker(m.inst)), day, nxt


def _night(m, v, day, nxt, cfg=CARRY, **kw):
    b = PaperBroker(m.inst)
    first, still = run_day(m, m.pos[day], v[v.day == day], cfg, b)
    assert still["carry"]
    return still, run_day(m, m.pos[nxt], v[v.day == nxt], cfg, b, carried=still["pos"], **kw)


def test_rules_at_the_close_and_the_open():
    assert decide_close(CARRY, 1, 0.8)[0] and decide_close(CARRY, -1, -0.8)[0]
    assert not decide_close(CARRY, 1, 0.3)[0] and not decide_close(CFG, 1, 0.9)[0]
    assert not decide_close(replace(CARRY, carry="trend_long"), -1, -0.9)[0]
    assert not decide_open(CARRY, 1, -0.5)[0] and decide_open(CARRY, -1, -0.5)[0] and decide_open(CARRY, 1, None)[0]


def test_a_bad_night_closes_the_trade_at_the_open(bars):
    m, v, day, nxt = _two_days(bars, 50)
    still, (trades, _) = _night(m, v, day, nxt, night=-0.8)
    s = m.sessions[m.pos[nxt]]
    assert trades[0]["exit_price"] == pytest.approx(s.o[0] - 0.5, abs=0.01) and "overnight" in trades[0]["why"]
    assert trades[0]["entry_day"] == day and trades[0]["day"] == nxt
    _, (kept, _) = _night(m, v, day, nxt, night=0.8)
    assert not kept or kept[0]["exit_time"] > s.ts[0]


def test_a_gap_through_the_stop_costs_the_whole_gap(bars):
    """Stops do not protect while the market is shut: the loss must be booked at the open, not at the stop."""
    m, v, day, nxt = _two_days(bars, -900)
    still, (trades, _) = _night(m, v, day, nxt, night=0.0)
    s = m.sessions[m.pos[nxt]]
    assert trades[0]["exit_reason"] == "stop" and trades[0]["exit_price"] <= s.o[0] < still["stop"]


def test_no_trade_is_lost_or_counted_twice(bars):
    m, v, day, nxt = _two_days(bars, 50)
    b, log = PaperBroker(m.inst), []
    out = run_days(m, v, CARRY, b, [day, nxt], log=lambda k, t, **x: log.append(k))
    assert len(out) == log.count("FILL") and len({(t["entry_day"], t["entry_idx"]) for t in out}) == len(out)


def test_a_warning_acts_from_its_time_and_never_opens(bars):
    df, day = _shape_day(bars, [(0, 0), (375, 400)])
    m = Market(df, _inst(), 0)
    b, i = PaperBroker(m.inst), m.pos[day]
    v = day_view(m, i, CFG.slots, price_agents(m), None)
    v = add_opinion(v, np.zeros(len(v)), b)
    at = datetime.combine(day, datetime.min.time()) + timedelta(hours=12, minutes=2)
    free, _ = run_day(m, i, v, CFG, b)
    held, _ = run_day(m, i, v, CFG, b, guards=(Guard(at, at + timedelta(hours=9), (1,), True, "news"),))
    assert free[0]["entry_time"] == held[0]["entry_time"]                       # nothing before the warning changes
    assert held[0]["why"] == "news" and at < held[0]["exit_time"] <= at + timedelta(minutes=5)
    assert all(t["direction"] == -1 for t in held[1:])
    none, _ = run_day(m, i, v, CFG, b, guards=(Guard(at.replace(hour=1), at + timedelta(hours=9), (1, -1), True, "KILL"),))
    assert none == []


def _table():
    days = [date(2024, 1, d) for d in (2, 3, 4, 5)]
    return pd.DataFrame({f"{n}_{c}": [100.0, 101.0, 110.0, 200.0] for n in FACTORS for c in ("open", "close")}, index=days)


def test_the_night_uses_only_what_was_known_at_nine():
    x = night_changes(_table(), [date(2024, 1, 3), date(2024, 1, 4)])
    # West: close of the 3rd against the 2nd. Asia: open of the 4th against the close of the 3rd.
    assert x.us500.iloc[0] == pytest.approx(1.0) and x.nikkei.iloc[0] == pytest.approx((110 / 101 - 1) * 100)
    t2 = _table()
    t2.iloc[2:, [i for i, c in enumerate(t2) if c.split("_")[0] not in ("nikkei", "hangseng")]] = 999.0
    pd.testing.assert_frame_equal(x, night_changes(t2, [date(2024, 1, 3), date(2024, 1, 4)]))


def test_live_changes_match_the_replay_and_drop_stale_prices():
    snap = {n: dict(price=110.0 if n in ("nikkei", "hangseng") else 101.0, time=datetime(2024, 1, 4, 8), hour_pct=0.0) for n in FACTORS}
    live = live_changes(_table(), snap, date(2024, 1, 3))
    assert np.allclose(live, night_changes(_table(), [date(2024, 1, 3), date(2024, 1, 4)]).iloc[0])
    snap["us500"]["time"] = datetime(2024, 1, 1)
    assert np.isnan(live_changes(_table(), snap, date(2024, 1, 3)).us500)


def test_shocks_need_a_fresh_price():
    now = datetime(2026, 12, 28, 11, 0)
    x = dict(us500=dict(price=1, time=now - timedelta(minutes=5), hour_pct=-1.4))
    assert [s[0] for s in shocks(x, now)] == [1]
    x["us500"]["time"] = now - timedelta(hours=3)
    assert shocks(x, now) == []


H = [dict(id="a", time=datetime(2026, 12, 28, 10), source="x", title="t")]


def test_news_reader_protects_and_fails_safely(tmp_path):
    now = datetime(2026, 12, 28, 10, 5)
    good = dict(long_side="close", short_side="none", hours=500, reason="war", headline_ids=["a"])
    r = NewsReader(str(tmp_path / "r.jsonl"), ask=lambda p: good)
    g, _ = r.read(now, H, ["long"])
    assert len(g) == 1 and g[0].directions == (1,) and g[0].close and g[0].until == now + timedelta(hours=24)
    assert r.read(now, H, [])[0] == []                                           # not paid for twice
    for bad in (lambda p: 1 / 0, lambda p: {"long_side": "BUY"}, lambda p: "hello"):
        r = NewsReader(str(tmp_path / "r.jsonl"), ask=bad)
        assert r.read(now, H, [])[0] == [] and not r.seen                       # asked again next time
    assert len((tmp_path / "r.jsonl").read_text().splitlines()) == 4


def test_a_refusal_is_not_an_answer(monkeypatch):
    import inspect
    import anthropic
    accepted = inspect.signature(anthropic.Anthropic(api_key="x").messages.create).parameters

    class Fake:
        def __init__(self, **k): self.messages = self
        def create(self, **k):
            assert set(k) <= set(accepted)
            return type("R", (), dict(stop_reason="refusal", content=[]))
    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    with pytest.raises(RuntimeError, match="refusal"):
        ask_claude("{}")


def test_next_session_skips_weekends_and_holidays():
    shut = D.holidays()
    assert D.next_session(datetime(2026, 12, 24, 16), shut) == date(2026, 12, 28)      # Christmas, then a weekend
    assert D.next_session(datetime(2026, 12, 28, 8), shut) == date(2026, 12, 28)


def test_the_desk_remembers_a_carried_trade_after_a_restart(bars, tmp_path, monkeypatch):
    m, v, day, nxt = _two_days(bars, 50)

    class Trader:                                  # the real run_day on prepared views, without the live feeds
        def __init__(self, d, b, o): self.day = d
        def step(self, b, cfg, **kw):
            ev = []
            t, o = run_day(m, m.pos[self.day], v[v.day == self.day], cfg, PaperBroker(m.inst), log=lambda k, t, **x: ev.append((k, t, x)), **kw)
            return dict(events=ev, trades=t, open=o)
    monkeypatch.setattr(D, "LiveTrader", Trader)
    monkeypatch.setattr(D, "accounts", lambda: {"free": CARRY})
    raw = pd.DataFrame(dict(ts=[t for d in (day, nxt) for t in m.sessions[m.pos[d]].ts]))
    now = datetime.combine(nxt, D.CLOSE) + timedelta(minutes=1)
    one = D.Desk(str(tmp_path))
    one.state["last_done"] = "2000-01-01"
    one.catch_up(raw[raw.ts.dt.date == day], None, now)
    before = one.carried()["free"]["p"]
    two = D.Desk(str(tmp_path))
    after = two.carried()["free"]["p"]
    assert (after.entry_price, after.stop, after.qty, after.proposal.key()) == (before.entry_price, before.stop, before.qty, before.proposal.key())
    two.catch_up(raw, None, now)
    want = [round(t["net_pnl"], 2) for t in run_days(m, v, CARRY, PaperBroker(m.inst), [day, nxt])]
    got = [round(t["net_pnl"], 2) for t in two.state["accounts"]["free"]["trades"]]
    n = min(len(want), len(got))
    assert n and got[:n] == want[:n]
    two.catch_up(raw, None, now)
    assert len(two.state["accounts"]["free"]["trades"]) == len(got)             # a finished day is never booked twice


def test_the_kill_file_closes_everything(tmp_path):
    k = tmp_path / "KILL"
    k.write_text("")
    d = D.Desk(str(tmp_path / "h"), kill=str(k))
    now = datetime(2026, 12, 28, 11)
    for _ in range(2):
        d.look_around(now, date(2026, 12, 24), date(2026, 12, 28), {}, [], None)
    assert len(d.guards()) == 1 and d.guards()[0].close and set(d.guards()[0].directions) == {1, -1}


def test_the_tape_never_hands_out_a_candle_before_it_closes(bars):
    from agentic.simulate import Tape
    day = sorted(bars.ts.dt.date.unique())[20]
    tape = Tape(bars, day)
    assert tape.before().ts.dt.date.max() < day and tape._bars.ts.dt.date.max() == day
    for hm in ((9, 15), (9, 16), (11, 42), (15, 30)):
        now = datetime(day.year, day.month, day.day, *hm)
        seen = tape.at(now)
        assert (seen.ts + timedelta(minutes=1) <= now).all()
        assert (seen.ts.dt.date == day).sum() == (now - datetime(day.year, day.month, day.day, 9, 15)).seconds // 60


def test_replayed_world_prices_are_finished_ones():
    from agentic.world import snapshot_at
    t = pd.date_range("2026-12-24 09:00", periods=30, freq="5min")
    x = snapshot_at(dict(us500=pd.DataFrame(dict(close=np.arange(30.0) + 100), index=t)), datetime(2026, 12, 24, 10, 7))
    assert x["us500"]["price"] == 112.0 and x["us500"]["time"] == datetime(2026, 12, 24, 10, 5)      # the 10:05 bar is not finished


def test_the_quick_view_equals_a_full_rebuild(bars, monkeypatch):
    """Minute by minute, the desk's shortcut must see exactly what a rebuild from scratch sees."""
    from agentic import trader as T
    monkeypatch.setattr(T, "recent_market", lambda b, n=None: Market(b, _inst(), 0))
    day = sorted(bars.ts.dt.date.unique())[22]
    quick = T.LiveTrader.__new__(T.LiveTrader)
    quick.cfg, quick.day, quick.overnight = CFG, day, None
    start = datetime(day.year, day.month, day.day, 9, 15)
    for n in list(range(28, 47)) + [140, 141, 300]:
        seen = bars[bars.ts < start + timedelta(minutes=n)]
        _, i, got = quick.look(seen)
        m = Market(seen, _inst(), 0)
        want = day_view(m, m.pos[day], CFG.slots, price_agents(m), None)
        assert i == m.pos[day] and len(got) == len(want)
        if len(want):
            pd.testing.assert_frame_equal(got, want)


def test_a_change_never_mixes_two_price_series():
    """Yahoo's daily crude price was 93.9 when its 5-minute price was 91.4: the change must come from one of them."""
    from agentic.world import snapshot_at
    t = pd.date_range("2024-01-03 00:00", "2024-01-04 08:00", freq="5min")
    c = pd.DataFrame(dict(close=np.where(t < pd.Timestamp("2024-01-03 04:00"), 91.4, 88.4)), index=t)
    snap = snapshot_at(dict(crude=c), datetime(2024, 1, 4, 8, 30), date(2024, 1, 3))
    assert live_changes(_table(), snap, date(2024, 1, 3)).crude == pytest.approx((88.4 / 91.4 - 1) * 100)
