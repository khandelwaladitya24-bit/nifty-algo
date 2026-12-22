"""The most important tests in the repo.

1. Prefix invariance: whatever the engine reports up to time T must be exactly
   the same whether or not it has been fed the data after T. If a detector ever
   peeks at future bars, events change when the future is removed.
2. Random-walk null: on a driftless random walk nothing can predict the next
   move. A detector that "works" here is leaking the future.
3. Test of the test: deliberately leak the future and check we catch it.
"""
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from smc_engine import SMCConfig, SMCEngine
from smc_engine.event_study import EventStudy, PriceGrid, r_bracket
from smc_engine.synthetic import random_walk_minutes
from smc_engine.types import Event


@pytest.fixture(scope="module")
def rw():
    return random_walk_minutes(30, seed=11)


@pytest.fixture(scope="module")
def full_events(rw):
    return SMCEngine().run(rw)


@pytest.mark.parametrize("cut_day,cut_minute", [(4, 200), (11, 47), (19, 333), (27, 120)])
def test_prefix_invariance(rw, full_events, cut_day, cut_minute):
    day = sorted(rw.ts.dt.date.unique())[cut_day]
    cut = pd.Timestamp(day) + pd.Timedelta(hours=9, minutes=15 + cut_minute)
    truncated = rw[rw.ts < cut]
    seen = {e.key() for e in SMCEngine().run(truncated)}
    expected = {e.key() for e in full_events if e.available_at <= cut.to_pydatetime()}
    assert seen == expected


def test_every_event_is_stamped_at_a_processed_minute(rw, full_events):
    ends = set((rw.ts + pd.Timedelta(minutes=1)).dt.to_pydatetime())
    starts = set(rw.ts.dt.to_pydatetime())          # session-end cancellations are stamped at the next open
    assert all(e.available_at in ends or e.available_at in starts for e in full_events)


def test_signals_are_internally_consistent():
    cfg = SMCConfig()
    df = random_walk_minutes(150, seed=3)
    sigs = [e for e in SMCEngine(cfg).run(df) if e.kind == "signal"]
    assert sigs, "expected at least one signal on 150 sessions"
    for e in sigs:
        m, d = e.meta, e.direction
        assert (m["entry"] - m["stop"]) * d > 0
        assert cfg.min_stop_points <= m["risk"] <= cfg.max_stop_points
        assert m["rr"] >= cfg.min_rr
        assert m["confirm_time"] < m["choch_time"] <= m["fvg_time"] < e.available_at
        tod = m["entry_minute"].time()
        assert any(s <= tod < en and m["setup"] in st for s, en, st in cfg.entry_windows)


def test_random_walk_has_no_predictable_events():
    cfg = SMCConfig()
    df = random_walk_minutes(200, seed=5)
    st = EventStudy(df, SMCEngine(cfg).run(df), cfg)
    b = st.block_summary()
    big = b[(b.n >= 200) & (b.t60.abs() >= 4)]
    assert big.empty, f"suspiciously predictive on pure noise:\n{big}"


def test_random_entries_break_even_on_random_walk():
    cfg = SMCConfig()
    df = random_walk_minutes(300, seed=9)
    g = PriceGrid(df, cfg)
    rs = []
    for k in (30, 75, 120, 180, 240):
        for d in (1, -1):
            ent = g.C[:, k]
            rs.append(r_bracket(g.H, g.L, g.C, k, ent, ent - d * 20.0, d, g.sq_idx, 2.0))
    r = np.concatenate(rs)
    r = r[~np.isnan(r)]
    resolved = r[(r == 2) | (r == -1)]
    p = (resolved == 2).mean()
    assert 0.28 < p < 0.38, p                      # theory: 1/3
    assert abs(r.mean()) < 0.12, r.mean()          # theory: 0


def test_the_lookahead_detector_catches_a_planted_leak(rw):
    """Pick 'events' using the price 30 minutes AHEAD -- the study must flag it."""
    cfg = SMCConfig()
    g = PriceGrid(rw, cfg)
    leaked = []
    for r, day in enumerate(g.sessions):
        for k in range(30, 300, 15):
            d = 1 if g.C[r, k + 30] > g.C[r, k] else -1
            t = pd.Timestamp(day).to_pydatetime() + timedelta(hours=9, minutes=15 + k + 1)
            leaked.append(Event("leaky_15m", "bos", 15, d, t, g.C[r, k]))
    st = EventStudy(rw, leaked, cfg, horizons=(30, 60))
    row = st.block_summary().iloc[0]
    assert row.t60 > 6


@pytest.mark.parametrize("cut_day,cut_minute", [(6, 90), (13, 30), (22, 61)])
def test_prefix_invariance_rulebook_definitions(rw, cut_day, cut_minute):
    """Same check with the rulebook's exact definitions: close-confirmed retest, gap-free ATR."""
    cfg = SMCConfig(setups_enabled=("sweep_reclaim",), setup_level_kinds=("PDH", "PDL"), round_number_step=0.0,
                    retest_mode="close_confirm", atr_exclude_overnight_gap=True, min_rr=0.0, min_stop_points=0.0,
                    max_stop_points=1e9, signal_cooldown_min=0)
    full = SMCEngine(cfg).run(rw)
    day = sorted(rw.ts.dt.date.unique())[cut_day]
    cut = pd.Timestamp(day) + pd.Timedelta(hours=9, minutes=15 + cut_minute)
    seen = {e.key() for e in SMCEngine(cfg).run(rw[rw.ts < cut])}
    assert seen == {e.key() for e in full if e.available_at <= cut.to_pydatetime()}
