"""Rulebook v3: the written rule, coded a second time without the engine's classes, must give the engine's setups; v1 and v2 stay as tagged."""
import json
from dataclasses import replace
from datetime import date, time, timedelta

import pandas as pd
import pytest

from algo.rulebook import Rulebook
from smc_engine.playbook import SMCEngine
from smc_engine.synthetic import random_walk_minutes

RB3 = Rulebook.load("config/rulebook_v3.json")
KINDS = ("PDH", "PDL", "EQH", "EQL", "RN", "SWH", "SWL", "SR", "FVG")


def written_v3_setups(df, rb=RB3):
    """rulebook_v3.json in plain lists. Returns {(end of the 5M bar, direction, level, stop)} for full sessions of random-walk data."""
    lv, s5, buf = rb.raw["levels"], rb.raw["setup_5m"], rb.raw["exit"]["stop_buffer_pts"]
    p, w, tol, life = s5["sweep_min_penetration_pts"], s5["rejection_wick_min_frac"], lv["equal_levels"]["tolerance_pts"], lv["life_sessions"]
    gap, sep, eps = lv["fair_value_gaps"], lv["equal_levels"]["min_separation_bars"], 1e-6
    w0, w1 = (time.fromisoformat(rb.raw["entry"][k]) for k in ("window_start", "window_end"))
    day_only = ("PDH", "PDL", "RN")
    bars = {15: []}                                             # (o, h, l, c, session)
    levels, swings, out = [], [], set()                         # level: dict; swing: (kind, price, 15M index, session)
    trend, open_hi, open_lo, atr, trs, prev = 0, None, None, None, [], None

    def add(kind, px, side, si, seq, far=None):
        levels.append(dict(kind=kind, px=px, side=side, si=si, seq=seq, far=px if far is None else far, used=False, dead=False, dead15=False))

    def is_swing(b, i, hi):
        if i < 2 or i + 2 >= len(b):
            return False
        x = [(q[1] if hi else -q[2]) for q in b[i - 2:i + 3]]
        return x[2] >= max(x[0], x[1]) and x[2] > max(x[3], x[4])

    seq = 0
    for si, (d, g) in enumerate(df.groupby(df.ts.dt.date, sort=True)):
        m = g[["open", "high", "low", "close"]].to_numpy()
        assert len(m) == 375
        agg = lambda a, b: (m[a, 0], m[a:b, 1].max(), m[a:b, 2].min(), m[b - 1, 3], si)
        levels = [x for x in levels if x["kind"] not in day_only and si - x["si"] <= life]
        if prev:
            for kind, px in (("PDH", prev[0]), ("PDL", prev[1])):
                add(kind, px, 1 if px > m[0, 0] else -1, si, seq)
        step, span, o0 = lv["round_number_step"], lv["round_number_span"], m[0, 0]
        for q in range(int((o0 - span) // step), int((o0 + span) // step) + 2):
            if abs(q * step - o0) <= span and abs(q * step - o0) >= 1:
                add("RN", float(q * step), 1 if q * step > o0 else -1, si, seq)
        prev = (m[:, 1].max(), m[:, 2].min())
        for i5 in range(75):
            seq += 1
            end = (i5 + 1) * 5
            if end % 15 == 0:                                   # 15M first, then 5M
                b = bars[15]
                b.append(agg(end - 15, end))
                o, h, l, c, _ = b[-1]
                n = len(b) - 1
                pc = b[-2][3] if n and b[-2][4] == si else None
                tr = h - l if pc is None else max(h - l, abs(h - pc), abs(l - pc))
                if atr is None:
                    trs.append(tr)
                    mean = sum(trs) / len(trs)
                    atr = mean if len(trs) == 14 else None
                    now = mean
                else:
                    atr = now = (atr * 13 + tr) / 14
                for hi in (True, False):
                    if not is_swing(b, n - 2, hi):
                        continue
                    px, i = b[n - 2][1 if hi else 2], n - 2
                    for k, q, j, sj in reversed([x for x in swings if x[0] == hi]):          # equal highs / lows
                        if si - sj > lv["equal_levels"]["lookback_sessions"]:
                            break
                        if i - j < sep or abs(q - px) > tol + eps:
                            continue
                        top = max(q, px) if hi else min(q, px)
                        if any((x[1] > top) if hi else (x[2] < top) for x in b[j + 1:i]):
                            continue
                        if (top > c) if hi else (top < c):
                            kind = "EQH" if hi else "EQL"
                            if not any(x["kind"] == kind and abs(x["px"] - top) <= tol + eps and not x["dead15"] for x in levels):
                                add(kind, top, 1 if hi else -1, si, seq)
                        break
                    swings.append((hi, px, i, si))
                    near = [(px, i)]                                                         # three touches
                    for k, q, j, sj in sorted(swings[:-1], key=lambda x: -x[2]):
                        if si - sj <= life and near[-1][1] - j >= sep and abs(q - px) <= tol + eps:
                            near.append((q, j))
                    if len(near) >= lv["support_resistance"]["touches"]:
                        top, low = max(x[0] for x in near), min(x[0] for x in near)
                        side, q = (1, top) if c < low else (-1, low) if c > top else (0, None)
                        if side and not any(x["kind"] == "SR" and x["side"] == side and abs(x["px"] - q) <= tol + eps and not x["dead15"] for x in levels):
                            add("SR", q, side, si, seq)
                    add("SWH" if hi else "SWL", px, 1 if hi else -1, si, seq)                 # the swing itself
                    if hi:
                        open_hi = px
                    else:
                        open_lo = px
                if open_hi is not None and c > open_hi:
                    trend, open_hi = 1, None
                elif open_lo is not None and c < open_lo:
                    trend, open_lo = -1, None
                if n >= 2:
                    need = max(gap["min_points"], gap["min_atr"] * now)
                    if b[n][2] - b[n - 2][1] >= need:
                        add("FVG", b[n][2], -1, si, seq, b[n - 2][1])
                    elif b[n - 2][2] - b[n][1] >= need:
                        add("FVG", b[n - 2][2] - (b[n - 2][2] - b[n][1]), 1, si, seq, b[n - 2][2])
                for x in levels:                                                             # broken by this 15M bar
                    if x["seq"] < seq or x["kind"] in day_only:
                        if (h >= x["px"] + p - eps and c > x["far"]) if x["side"] == 1 else (l <= x["px"] - p + eps and c < x["far"]):
                            x["dead15"] = True
            o, h, l, c, _ = agg(end - 5, end)
            t = pd.Timestamp(d) + timedelta(minutes=555 + end)
            for x in levels:
                if x["seq"] == seq and x["kind"] not in day_only or x["dead"]:
                    continue
                up = x["side"] == 1
                if not ((h >= x["px"] + p - eps) if up else (l <= x["px"] - p + eps)):
                    continue
                if (c < x["px"]) if up else (c > x["px"]):
                    if not x["used"]:
                        x["used"] = True
                        wick = (h - max(o, c)) if up else (min(o, c) - l)
                        if trend == -x["side"] and h > l and wick >= w * (h - l) - eps and w0 <= t.time() <= w1:
                            out.add((t.to_pydatetime(), -x["side"], round(x["px"], 2), round((h + buf) if up else (l - buf), 2)))
                elif (c > x["far"]) if up else (c < x["far"]):
                    x["dead"] = True
    return out


def engine_setups(df, cfg):
    return {(e.available_at, e.direction, round(e.meta["level"], 2), round(e.meta["stop"], 2))
            for e in SMCEngine(cfg).run(df) if e.kind == "signal"}


@pytest.mark.parametrize("seed", [3, 11, 29, 47, 58])
def test_v3_engine_matches_the_written_rule(seed):
    df = random_walk_minutes(120, seed=seed, start_date=date(2025, 1, 6))
    want, got = written_v3_setups(df), engine_setups(df, RB3.smc_config())
    assert len(want) >= 40
    assert got == want


def test_v3_every_kind_of_level_is_used():
    kinds = set()
    for seed in (3, 11, 29, 47, 58, 71):
        df = random_walk_minutes(150, seed=seed, start_date=date(2025, 1, 6))
        kinds |= {e.meta["level_kind"] for e in SMCEngine(RB3.smc_config()).run(df) if e.kind == "signal"}
    assert kinds == set(KINDS) == set(RB3.raw["levels"]["kinds"])


def test_v3_trades_only_with_the_15m_trend():
    df = random_walk_minutes(100, seed=5, start_date=date(2025, 1, 6))
    trend, last = 0, None
    n = 0
    for e in SMCEngine(RB3.smc_config()).run(df):
        if e.kind in ("bos", "choch") and e.tf == 15:
            trend = e.direction
        if e.kind == "signal":
            n += 1
            assert e.direction == trend
    assert n > 20
    both = engine_setups(df, replace(RB3.smc_config(), trend_tf=0))
    assert engine_setups(df, RB3.smc_config()) < both                 # the rule only removes setups


def test_v3_signals_do_not_change_when_the_future_changes():
    """Cut the data after any day: every setup up to the cut stays the same."""
    df = random_walk_minutes(60, seed=8, start_date=date(2025, 1, 6))
    full = engine_setups(df, RB3.smc_config())
    days = sorted(df.ts.dt.date.unique())
    for d, minute in ((days[20], time(11, 7)), (days[35], time(13, 42)), (days[50], time(10, 1))):
        cut = pd.Timestamp.combine(d, minute)
        part = engine_setups(df[df.ts < cut].reset_index(drop=True), RB3.smc_config())
        assert part == {x for x in full if x[0] <= cut}


def test_v1_and_v2_are_exactly_as_tagged():
    a, b = Rulebook.load("config/rulebook_v1.json"), Rulebook.load("config/rulebook_v2.json")
    assert (a.hash, b.hash) == ("074c0db0951df911", "aed62a889cac6e9f")
    for rb in (a, b):
        c = rb.smc_config()
        assert (c.swing_level_tfs, c.sr_touches, c.fvg_level_tf, c.trend_tf) == ((), 0, 0, 0)


def test_v3_changes_only_what_was_chosen():
    a, b = Rulebook.load("config/rulebook_v2.json").raw, RB3.raw
    assert a["exit"] == b["exit"] and b["exit"]["stop_buffer_pts"] == 2.5 and a["exit_definition"] == b["exit_definition"]
    for k in ("sweep_min_penetration_pts", "rejection_wick_min_frac", "arms_per_level"):
        assert a["setup_5m"][k] == b["setup_5m"][k]
    for k in ("option_selection", "orders", "risk_model", "execution_model", "sample_size", "no_trade"):
        assert json.dumps(a[k]).replace("v2", "v3") == json.dumps(b[k]).replace("v2", "v3")
    assert a["windows"]["test_window"] == b["windows"]["test_window"] and a["windows"]["split"] == b["windows"]["split"]
    assert b["statistics"]["alpha"] == b["gates"]["gate1_max_p_vs_random"] == round(0.05 / 3, 4)
    assert b["entry"]["window_start"] == "09:30" and b["entry"]["window_end"] == "14:30"


def test_v3_worked_examples_in_the_document():
    """Section 4 of docs/RULEBOOK_v3.md, run through the engine's own level map and sweep detector."""
    from datetime import datetime
    from smc_engine.liquidity import LiquidityMap, SweepDetector
    from smc_engine.types import Bar
    cfg, d = RB3.smc_config(), date(2025, 1, 6)
    for side, bar, level, far, stop, target in (
            (1, (24636.0, 24641.0, 24619.0, 24633.0), 24628.0, 24610.0, 24616.5, 24666.0),
            (-1, (24792.0, 24809.0, 24786.0, 24790.0), 24801.5, 24801.5, 24811.5, 24747.0)):
        liq = LiquidityMap(cfg)
        t = datetime(2025, 1, 6, 10, 20)
        if side == 1:
            liq.on_gap(1, level, far, t)
        else:
            liq._add("SR", level, 1, t)
        o, h, l, c = bar
        ev = [e for e in SweepDetector(5, liq, cfg, kinds=cfg.setup_level_kinds).update(Bar(5, t, t + timedelta(minutes=5), o, h, l, c, d, 1)) if e.kind == "sweep"]
        assert len(ev) == 1 and ev[0].direction == side and ev[0].price == level
        wick = (min(o, c) - l) if side == 1 else (h - max(o, c))
        assert wick / (h - l) >= cfg.rejection_wick_min_frac
        s = ev[0].meta["wick"] - side * cfg.stop_buffer_points
        assert s == stop and c + 2 * (c - s) == target
