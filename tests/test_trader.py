"""Tests of the trader agent (agentic/trader.py): it reacts to what happens after the entry, and never looks ahead."""
import json
import os
from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from agentic import trader
from agentic.broker import PaperBroker
from agentic.data import Instrument, Market
from agentic.trader import add_opinion, decide, left_alone, load_grid, run_day, run_days
from agentic.views import FEATS, ODD, Forecaster, add_targets, build_views, day_view, overnight_row, price_agents
from smc_engine.synthetic import random_walk_minutes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _root(monkeypatch):
    monkeypatch.chdir(ROOT)


def _inst():
    with open(os.path.join(ROOT, "config", "instruments", "nifty50_futures.json")) as f:
        raw = json.load(f)
    raw["session"]["min_bars_per_day"] = 0
    return Instrument(raw, "test")


@pytest.fixture(scope="module")
def bars():
    return random_walk_minutes(n_sessions=30, daily_vol=0.012, overnight_vol=0.006, seed=4)


CFG = next(c for c in load_grid()[1] if c.brain == "trend" and c.stop_atr == 0.4 and c.exit_reads == 3)


def _day(df, day, cfg=CFG):
    """Everything the agent does on `day`, from raw bars."""
    m = Market(df, _inst(), 0)
    i, log, b = m.pos[day], [], PaperBroker(m.inst)
    v = day_view(m, i, cfg.slots, price_agents(m), None)
    if not len(v):
        return []
    v = add_opinion(v, v.trend.to_numpy() * 0.1, b)
    run_day(m, i, v, cfg, b, log=lambda k, t, **kw: log.append((k, t, tuple(sorted(kw.items())))))
    return log


@pytest.mark.parametrize("n", [20, 24, 28])
def test_cutting_the_day_never_changes_an_earlier_decision(bars, n):
    day = sorted(bars.ts.dt.date.unique())[n]
    full = _day(bars, day)
    assert any(e[0] == "FILL" for e in full)
    rows = bars[bars.ts.dt.date == day]
    fills = [e[1] for e in full if e[0] == "FILL"]
    cuts = [rows.ts.iloc[k] for k in (47, 133, 211, 304)] + [f - timedelta(minutes=1) for f in fills]
    for cut in cuts:
        got = _day(bars[bars.ts <= cut], day)
        # everything known by the close of the cut bar; a fill at the next open is not known yet
        assert got == [e for e in full if e[1] <= cut or (e[1] == cut + timedelta(minutes=1) and e[0] not in ("FILL", "NOT_FILLED")
                                                           and not (e[0] == "EXIT" and "price" in dict(e[2]) and _at_open(e)))], cut


def _at_open(e):
    return dict(e[2])["reason"] not in ("stop hit", "tightened stop hit", "end of day")


V = dict(minute=120, trend=0.0, edge=0.0)


def _pos(**k):
    return dict(dict(direction=1, against=0, open_r=0.6), **k)


@pytest.mark.parametrize("view, pos, want", [
    (dict(trend=0.3), None, "STAND_ASIDE"),
    (dict(trend=0.8), None, "ENTER"),
    (dict(trend=0.8, minute=330), None, "STAND_ASIDE"),
    (dict(trend=0.5), _pos(), "HOLD"),
    (dict(trend=0.1), _pos(), "TIGHTEN"),
    (dict(trend=-0.3), _pos(open_r=0.0), "HOLD"),
    (dict(trend=-0.8), _pos(against=1, open_r=0.0), "HOLD"),
    (dict(trend=-0.8), _pos(against=3), "REVERSE"),
    (dict(trend=-0.8, minute=330), _pos(against=3), "EXIT"),
])
def test_decisions(view, pos, want):
    assert decide(CFG, {**V, **view}, pos, 1, 99, 10.0)[0] == want


def test_limits_on_entries():
    up = {**V, "trend": 0.9}
    assert decide(CFG, up, None, CFG.max_entries, 99, 10.0)[0] == "STAND_ASIDE"
    assert decide(CFG, up, None, 1, CFG.cooldown_min - 1, 10.0)[0] == "STAND_ASIDE"


def _shape_day(bars, moves):
    """The 25th session rebuilt: straight lines through (minute, points from the open)."""
    day = sorted(bars.ts.dt.date.unique())[24]
    df = bars[bars.ts.dt.date <= day].copy()
    sel = df.ts.dt.date == day
    o = df.loc[sel, "open"].iloc[0]
    path = o + np.interp(np.arange(sel.sum() + 1), *zip(*moves))
    df.loc[sel, "open"], df.loc[sel, "close"] = path[:-1], path[1:]
    df.loc[sel, "high"], df.loc[sel, "low"] = np.maximum(path[:-1], path[1:]) + 1, np.minimum(path[:-1], path[1:]) - 1
    return df, day


def test_a_reversal_after_the_entry_changes_the_trade(bars):
    """The user's complaint: up all morning, then down all afternoon. Deciding once gives the gain back."""
    df, day = _shape_day(bars, [(0, 0), (150, 300), (375, -350)])
    m = Market(df, _inst(), 0)
    b = PaperBroker(m.inst)
    v = day_view(m, m.pos[day], CFG.slots, price_agents(m), None)
    v = add_opinion(v, np.zeros(len(v)), b)
    managed, _ = run_day(m, m.pos[day], v, CFG, b)
    once, _ = run_day(m, m.pos[day], v, CFG, b, managed=False, only_first=True)
    assert managed[0]["direction"] == 1 and managed[0]["net_pnl"] > 0 > once[0]["net_pnl"]
    assert any(t["direction"] == -1 and t["net_pnl"] > 0 for t in managed)
    assert left_alone(m, managed[0], CFG, b) == pytest.approx(once[0]["net_r"])


def test_agent_exit_fills_at_the_next_open(bars):
    df, day = _shape_day(bars, [(0, 0), (150, 300), (375, -350)])
    m = Market(df, _inst(), 0)
    b, s = PaperBroker(m.inst), m.sessions[m.pos[day]]
    v = day_view(m, m.pos[day], CFG.slots, price_agents(m), None)
    eager = replace(CFG, exit_reads=1, exit_trend=-0.3, lock_after_r=9.0)      # so the agent acts before any stop does
    trades, _ = run_day(m, m.pos[day], add_opinion(v, np.zeros(len(v)), b), eager, b)
    t = next(t for t in trades if t["exit_reason"] == "agent")
    j = s.ts.index(t["exit_time"].to_pydatetime() if hasattr(t["exit_time"], "to_pydatetime") else t["exit_time"])
    assert t["exit_price"] == pytest.approx(s.o[j] - t["direction"] * 0.5, abs=0.01)


def test_overnight_news_is_only_from_earlier_days():
    t = pd.DataFrame(dict(us=[100, 101, 150.0], vix=[10, 11, 50.0]), index=[date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)])
    r = overnight_row(t, date(2024, 1, 3))
    assert r["us_ret"] == pytest.approx(1.0) and r["vix"] == 11


@pytest.mark.parametrize("kind", ["ridge", "gbm"])
def test_forecast_mirrors_when_the_chart_is_flipped(bars, kind):
    m = Market(bars, _inst(), 0)
    v = add_targets(build_views(m, range(30, 360, 15), None), m, [60], 360)
    f = Forecaster(kind).fit(v, v.y60.to_numpy())
    X = v[FEATS].copy()
    Y = X.copy()
    Y[ODD] = -Y[ODD]
    assert np.allclose(f.predict(X), -f.predict(Y))


def test_no_profit_on_random_prices():
    """On a random walk no rule can earn money before costs. If this one does, it is reading the future."""
    df = random_walk_minutes(n_sessions=160, seed=21)
    m = Market(df, _inst(), 0)
    b = PaperBroker(m.inst)
    v = build_views(m, CFG.slots, None)
    tr = pd.DataFrame(run_days(m, add_opinion(v, np.zeros(len(v)), b), CFG, b, m.days))
    r = tr.gross_pnl / tr.planned_loss
    assert len(tr) > 150 and abs(r.mean()) < 3.5 * r.std() / np.sqrt(len(r))


def test_sealed_days_are_never_computed(monkeypatch, tmp_path):
    """history() must drop the sealed period before building anything from it."""
    df = pd.concat([random_walk_minutes(n_sessions=20, seed=1, start_date=d) for d in (date(2024, 11, 18), date(2025, 3, 3))])
    monkeypatch.setattr(trader, "load_bars", lambda inst: df.reset_index(drop=True))
    monkeypatch.setattr(trader, "OUT", str(tmp_path))
    m, v = trader.history([CFG])
    assert max(m.days) <= date(2024, 12, 9) and v.day.max() <= date(2024, 12, 9)
