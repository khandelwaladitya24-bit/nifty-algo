"""Rulebook v2 statistics: benchmark window, frozen seed, gate 2 edge case, bootstrap seed. Synthetic data only."""
import json
from dataclasses import replace
from datetime import date, time

import numpy as np
import pandas as pd
import pytest

from algo import research
from algo.research import PriceGrid, classify, matched_random
from algo.rulebook import Rulebook
from smc_engine.synthetic import random_walk_minutes


@pytest.fixture(scope="module")
def rb1():
    return Rulebook.load("config/rulebook_v1.json")


@pytest.fixture(scope="module")
def rb2():
    return Rulebook.load("config/rulebook_v2.json")


@pytest.mark.parametrize("which, first", [("rb1", 15), ("rb2", 14)])
def test_b1_entry_minutes_cover_the_whole_entry_window(which, first, request, monkeypatch):
    rb = request.getfixturevalue(which)
    df = random_walk_minutes(60, seed=1, start_date=date(2021, 6, 1))
    grid = PriceGrid(df, replace(rb.smc_config(), square_off=time(15, 0)))
    feats = pd.DataFrame(dict(row=range(60), day=grid.sessions, gap=False, dte="na", vix="na"))
    last = 314 if which == "rb2" else 134
    sig = pd.DataFrame([dict(row=5, k=14, direction=1, risk=20.0), dict(row=6, k=last, direction=-1, risk=20.0)])
    seen = []
    real = research.r_bracket
    monkeypatch.setattr(research, "r_bracket", lambda H, L, C, k, *a, **kw: (seen.append(k), real(H, L, C, k, *a, **kw))[1])
    matched_random(grid, feats, sig, rb, 2.0, seed=7)
    assert min(seen) == first and max(seen) == last      # v2: 09:30 close to 14:30 close, both included


def test_gate2_needs_positive_total_pnl(rb2):
    ok = dict(spread_x2=0.2, plus_1_tick=0.2, missed_20pct=0.2, costs_plus_25pct=0.2)
    good = dict(mean=0.2, lo=0.1, hi=0.3)
    assert classify(rb2, good, ok, 0.7, 0.2, [])[0] == "PROMISING FOR PAPER"
    assert classify(rb2, good, ok, 0.7, float("nan"), [])[0] == "INCONCLUSIVE"


def test_gate2_needs_stability_blocks_with_trades(rb2):
    ok = dict(spread_x2=0.2, plus_1_tick=0.2, missed_20pct=0.2, costs_plus_25pct=0.2)
    assert classify(rb2, dict(mean=0.2, lo=0.1, hi=0.3), ok, float("nan"), 0.2, [])[0] == "INCONCLUSIVE"


def test_intervals_use_the_frozen_bootstrap_seed(rb1, rb2):
    days = list(range(80))
    f = pd.DataFrame(dict(day=days, R=np.random.default_rng(3).normal(size=80)))
    raw = json.loads(json.dumps(rb2.raw))
    raw["statistics"]["bootstrap_seed"] = 1
    a, b = research._ci(rb2, f, "R", days), research._ci(Rulebook(raw, rb2.path), f, "R", days)
    assert a["mean"] == b["mean"] and (a["lo"], a["hi"]) != (b["lo"], b["hi"])
    assert rb2.raw["statistics"]["bootstrap_seed"] == 0 and "bootstrap_seed" not in rb1.raw["statistics"]
