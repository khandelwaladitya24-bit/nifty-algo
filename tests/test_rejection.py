"""Tests of the level-rejection setup: nothing is seen early, and the stop and trail do what the plan says."""
import numpy as np
import pandas as pd
import pytest

from agentic import rejection as J
from agentic.broker import PaperBroker
from agentic.data import Market
from test_trader import ROOT, _inst, bars  # noqa: F401


@pytest.fixture(autouse=True)
def _root(monkeypatch):
    monkeypatch.chdir(ROOT)


def _market(bars, n=None):
    inst = _inst()
    inst.account.update(daily_loss_limit=1e12)
    return Market(bars if n is None else bars[:n], inst, 0)


def _day(m, i, **change):
    log = []
    t = J.run_day(m, i, J.rules(**change), PaperBroker(m.inst), lambda k, ts, **x: log.append((k, ts, str(x))))
    return t, log


def test_cutting_the_day_changes_nothing_earlier(bars):
    full, seen = _market(bars), 0
    for i in (20, 23, 26, 28):
        _, a = _day(full, i)
        start = i * 375
        for cut in (100, 201, 333):
            part = _market(bars, start + cut)
            _, b = _day(part, i)
            edge = full.sessions[i].ts[cut - 1]
            assert [e for e in a if e[1] <= edge] == [e for e in b if e[1] <= edge]
        seen += len(a)
    assert seen                                  # the comparison was about something


def test_a_swing_counts_only_after_two_more_candles():
    c = [(15 * (k + 1), 0, h, h - 10, 0) for k, h in enumerate((100, 102, 110, 104))]
    assert J.pivots(c, 2) == []
    assert 110.0 in J.pivots(c + [(75, 0, 101, 91, 0)], 2)


def test_zones_need_two_touches():
    assert J.zones([100.0, 150.0], 10, 2) == []
    assert J.zones([100.0, 104.0, 150.0], 10, 2) == [(97.0, 107.0)]


def test_a_rejection_from_below_buys_the_fall():
    r = J.rules()
    c5 = [(5, 95, 99, 90, 98), (10, 98, 104, 85, 86)]
    d, stop, _ = J.signal(c5, [(100.0, 106.0)], r, 300)
    assert d == -1 and stop == 106.0             # highest of the last candles, 104, plus 2
    assert J.signal([(5, 95, 99, 90, 91)], [(100.0, 106.0)], r, 300) is None


def test_exits_follow_the_plan(bars):
    m = _market(bars)
    t = [x for i in range(16, 30) for x in _day(m, i)[0]]
    assert t
    for x in t:
        if x["why"] == "first stop hit":
            assert x["got_r"] == pytest.approx(-1, abs=0.01)
        if x["why"] == "trailing stop hit":
            assert x["best_r"] >= 3 and x["got_r"] == pytest.approx(x["best_r"] - 1, abs=0.02)
    fixed = [x for i in range(16, 30) for x in _day(m, i, target_r=3.0)[0]]
    assert all(x["got_r"] == 3 for x in fixed if x["why"] == "target reached")
    assert max(sum(x["day"] == d for x in t) for d in {x["day"] for x in t}) <= 3


def test_random_prices_give_no_edge(bars):
    from smc_engine.synthetic import random_walk_minutes
    m = _market(random_walk_minutes(n_sessions=130, daily_vol=0.012, overnight_vol=0.006, seed=11))
    g = np.array([x["got_r"] for i in range(16, 130) for x in _day(m, i)[0]])
    assert len(g) > 60 and abs(g.mean()) < 3 * g.std() / np.sqrt(len(g))
