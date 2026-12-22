"""Rulebook v2: the written rule, checked against the engine trade by trade, and v1 left exactly as tagged."""
import math
from dataclasses import replace
from datetime import date, time

import numpy as np
import pandas as pd
import pytest

from algo.research import PriceGrid, exit_minute, one_position, spot_signals, stage1_filters
from algo.rulebook import Rulebook
from smc_engine.playbook import SMCEngine
from smc_engine.synthetic import random_walk_minutes

RB1 = Rulebook.load("config/rulebook_v1.json")
RB2 = Rulebook.load("config/rulebook_v2.json")


KINDS = ("PDH", "PDL", "EQH", "EQL", "RN")


def _tf_bars(g: pd.DataFrame, tf: int) -> list[tuple]:
    """(start, scheduled end, open, high, low, close, last minute present) of one session's tf-minute bars."""
    t0, width = g.ts.iloc[0].normalize() + pd.Timedelta(hours=9, minutes=15), pd.Timedelta(minutes=tf)
    b = (g.assign(stamp=g.ts).set_index("ts").resample(f"{tf}min", origin=t0)
         .agg({"open": "first", "high": "max", "low": "min", "close": "last", "stamp": "last"}).dropna())
    return [(t, t + width, r.open, r.high, r.low, r.close, r.stamp + pd.Timedelta(minutes=1) == t + width)
            for t, r in b.iterrows()]


def _written_equal_levels(b15: list[tuple], eq: dict) -> list[tuple]:
    """levels.equal_levels: every pair of equal 15M swings, as (confirmed at, session, kind, side, price)."""
    out = []
    for kind, side, col in (("EQH", 1, 3), ("EQL", -1, 4)):
        x = [side * b[col] for _, b in b15]                    # lows are mirrored, so "higher" reads the same
        swings = []
        for i in range(2, len(x) - 2):
            if not (x[i] >= max(x[i - 2:i]) and x[i] > max(x[i + 1:i + 3])):
                continue
            conf_session, conf_bar = b15[i + 2]
            for j, s_j in reversed(swings):                    # the most recent earlier swing that qualifies
                level = max(x[i], x[j])
                if (i - j >= eq["min_separation_bars"] and abs(x[i] - x[j]) <= eq["tolerance_pts"]
                        and conf_session - s_j <= eq["lookback_sessions"] and max(x[j + 1:i], default=-9e9) <= level):
                    out.append((conf_bar[1], conf_session, kind, side, side * level))
                    break
            swings.append((i, conf_session))
    return sorted(out, key=lambda t: t[0])


def written_v2_signals(df: pd.DataFrame, rb: Rulebook, kinds=KINDS) -> list[tuple]:
    """rulebook_v2.json's levels / setup_5m / entry text, implemented from scratch (no engine code).
    Returns (signal time, direction, level price, stop) for every signal."""
    lv_cfg, s5, en, ex = rb.raw["levels"], rb.raw["setup_5m"], rb.raw["entry"], rb.raw["exit"]
    pen, w, buf = s5["sweep_min_penetration_pts"], s5["rejection_wick_min_frac"], ex["stop_buffer_pts"]
    w0, w1 = time.fromisoformat(en["window_start"]), time.fromisoformat(en["window_end"])
    step, span, eq = lv_cfg["round_number_step"], lv_cfg["round_number_span"], lv_cfg["equal_levels"]
    sessions = [g.sort_values("ts") for _, g in df.groupby(df.ts.dt.date, sort=True)]
    b15 = [(n, b) for n, g in enumerate(sessions) for b in _tf_bars(g, 15)]
    new_eq, bars15 = _written_equal_levels(b15, eq), list(b15)
    out, prev, live = [], None, []

    def beyond(b, lv) -> bool:                                 # pokes at least p beyond the level and closes beyond
        s, L = lv["side"], lv["px"]
        return (b[3] >= L + pen if s == 1 else b[4] <= L - pen) and s * (b[5] - L) > 0

    def advance(now) -> None:                                  # 15M facts known by `now`, in time order
        while (new_eq and new_eq[0][0] <= now) or (bars15 and bars15[0][1][1] <= now):
            if new_eq and (not bars15 or new_eq[0][0] <= bars15[0][1][1]):
                at, n, kind, side, px = new_eq.pop(0)
                if not any(lv["kind"] == kind and abs(lv["px"] - px) <= eq["tolerance_pts"] and not lv["broken15"]
                           for lv in live):
                    live.append(dict(kind=kind, px=px, side=side, used=False, broken=False, broken15=False,
                                     at=at, session=n))
            else:
                b = bars15.pop(0)[1]
                for lv in live:
                    lv["broken15"] |= lv["at"] < b[1] and beyond(b, lv)

    for n, g in enumerate(sessions):
        advance(g.ts.iloc[0].normalize())                      # everything left from earlier sessions
        live = [lv for lv in live if n - lv["session"] <= eq["lookback_sessions"]]
        ref = g.open.iloc[0]                                   # registered at the session's first 1M bar
        levels = [] if prev is None else [("PDH", prev[0]), ("PDL", prev[1])]
        k = math.ceil((ref - span) / step)
        while k * step <= ref + span:
            if abs(k * step - ref) >= 1:
                levels.append(("RN", float(k * step)))
            k += 1
        today = [dict(kind=kind, px=px, side=1 if px > ref else -1, used=False, broken=False) for kind, px in levels]
        for b in _tf_bars(g, 5):
            start, end, o, h, l, c, complete = b
            advance(start)
            for lv in today + live:
                L, s = lv["px"], lv["side"]
                if lv["kind"] not in kinds or lv["broken"]:
                    continue
                if beyond(b, lv):
                    lv["broken"] = True
                elif (h >= L + pen and c < L if s == 1 else l <= L - pen and c > L) and not lv["used"]:
                    lv["used"] = True                          # whatever the wick or the time of day
                    wick = h - max(o, c) if s == 1 else min(o, c) - l
                    enough = round(100 * wick) >= w * round(100 * (h - l)) - 1e-9          # exact: whole paise
                    if complete and h > l and enough and w0 <= end.time() <= w1:
                        out.append((end.to_pydatetime(), -s, round(L, 2), round((h if s == 1 else l) + s * buf, 2)))
        if len(g) >= lv_cfg["min_regular_session_bars"]:
            prev = (g.high.max(), g.low.min())
    return sorted(out)


def engine_signals(df: pd.DataFrame, cfg) -> list[tuple]:
    ev = SMCEngine(cfg).run(df)
    return sorted((e.available_at, e.direction, round(e.meta["level"], 2), round(e.meta["stop"], 2))
                  for e in ev if e.kind == "signal" and e.meta.get("setup") == "sweep_reclaim")


@pytest.mark.parametrize("seed", [3, 11, 29, 101, 202, 303, 404, 505])
def test_v2_engine_matches_the_written_rule(seed):
    df = random_walk_minutes(60, seed=seed, start_date=date(2025, 1, 6))
    want, got = written_v2_signals(df, RB2), engine_signals(df, RB2.smc_config())      # all five kinds together
    assert len(want) >= 20                                      # the test has something to check
    assert got == want


@pytest.mark.parametrize("seed", [7, 13, 31])
def test_v2_equal_levels_match_the_written_rule(seed):
    """15M equal highs/lows alone, on a sample long enough to hold plenty of them."""
    df = random_walk_minutes(400, seed=seed, start_date=date(2025, 1, 6))
    want = written_v2_signals(df, RB2, ("EQH", "EQL"))
    assert sum(d == -1 for _, d, _, _ in want) >= 8 and sum(d == 1 for _, d, _, _ in want) >= 8
    assert engine_signals(df, replace(RB2.smc_config(), setup_level_kinds=("EQH", "EQL"))) == want


@pytest.mark.parametrize("seed", [3, 11, 29, 101])
def test_v2_engine_matches_the_written_rule_with_missing_minutes(seed):
    """Single minutes missing at random, plus sessions cut short (as on 2 Mar and 18 May 2024)."""
    df = random_walk_minutes(60, seed=seed, start_date=date(2025, 1, 6))
    rng, day_no = np.random.default_rng(seed), df.ts.dt.date.map({d: i for i, d in enumerate(df.ts.dt.date.unique())})
    keep = rng.random(len(df)) > 0.03
    for i in range(5, 60, 6):
        keep &= ~((day_no == i) & (df.groupby(day_no).cumcount() >= int(rng.integers(100, 374)))).to_numpy()
    df = df[keep].reset_index(drop=True)
    want = written_v2_signals(df, RB2)
    assert len(want) >= 20 and engine_signals(df, RB2.smc_config()) == want


@pytest.mark.parametrize("seed", [3, 11, 29])
def test_v2_uses_nothing_from_the_future(seed):
    """Replace everything after a cut with a different market: signals up to the cut must not move."""
    df, cfg = random_walk_minutes(30, seed=seed, start_date=date(2025, 1, 6)), RB2.smc_config()
    full, rng = SMCEngine(cfg).run(df), np.random.default_rng(seed)
    sig = lambda ev, t: [(e.available_at, e.direction, e.meta["level"], e.meta["stop"], e.meta["level_kind"])
                         for e in ev if e.kind == "signal" and e.available_at <= t]
    lv = lambda ev, t: [(e.available_at, e.name, e.price) for e in ev if e.kind == "level" and e.available_at <= t]
    times = [e.available_at for e in full if e.kind in ("signal", "level")]
    for t in rng.choice(np.array(times, dtype=object), 12, replace=False):
        other = df.copy()
        after = (other.ts >= t).to_numpy()
        other.loc[after, ["open", "high", "low", "close"]] += float(rng.choice([-150.0, 150.0]))
        ev = SMCEngine(cfg).run(other)
        assert sig(ev, t) == sig(full, t) and lv(ev, t) == lv(full, t)


# ---- edges, on hand-made sessions ---------------------------------------------------------------------------------
D = [date(2025, 1, 6), date(2025, 1, 7), date(2025, 1, 8), date(2025, 1, 9), date(2025, 1, 10)]


def _day(d: date, bars: dict, flat: float = 25050.0, n5: int = 75) -> pd.DataFrame:
    """A session of flat 5M bars at `flat`, except the {index: (open, high, low, close)} given."""
    rows = []
    for i in range(n5):
        o, h, l, c = bars.get(i, (flat,) * 4)
        for m, r in enumerate(((o, o, o, o), (o, h, o, h), (h, h, l, l), (l, c, l, c), (c, c, c, c))):
            rows.append((pd.Timestamp(d) + pd.Timedelta(hours=9, minutes=15 + 5 * i + m), *r))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])


def _both(df, kinds=("PDH", "PDL")) -> list[tuple]:
    got = engine_signals(df, replace(RB2.smc_config(), setup_level_kinds=kinds))
    assert got == written_v2_signals(df, RB2, kinds)
    return [(t.strftime("%d %H:%M"), d, px) for t, d, px, _ in got]


DAY0 = {3: (25050, 25090, 25050, 25050), 9: (25050, 25050, 25010, 25050)}       # PDH 25090, PDL 25010
SWEEP = (25080, 25095, 25078, 25082)                                            # over 25090, back under, good wick
WEAK = (25089.5, 25091.5, 25070, 25089)                                         # the same, but wick 2 of 21.5
BREAK = (25080, 25096, 25080, 25095)                                            # closes beyond 25090


@pytest.mark.parametrize("i,end,ok", [(1, "09:25", False), (2, "09:30", True), (62, "14:30", True), (63, "14:35", False)])
def test_v2_entry_window_includes_both_ends(i, end, ok):
    got = _both(pd.concat([_day(D[0], DAY0), _day(D[1], {i: SWEEP})]))
    assert got == ([(f"07 {end}", -1, 25090.0)] if ok else [])


@pytest.mark.parametrize("first,n", [
    ({5: SWEEP}, 1),                                       # swept twice: only the first counts
    ({5: WEAK}, 0),                                        # a weak wick uses the level up
    ({1: SWEEP}, 0),                                       # so does a sweep before 09:30
    ({5: BREAK}, 0),                                       # broken, then swept
    ({5: (25085, 25090.6, 25084, 25090.5)}, 1),            # closes beyond, but pokes less than 1 point: not broken
    ({5: (25080, 25095, 25078, 25090)}, 1),                # closes exactly on the level: neither swept nor broken
])
def test_v2_a_level_is_used_once(first, n):
    assert len(_both(pd.concat([_day(D[0], DAY0), _day(D[1], {**first, 20: SWEEP})]))) == n


def _trades(df, **kw):
    """Stage 1's list after one_position, and the option engine's list, on hand-made SYNTHETIC data."""
    from algo.run import build_engine, rehearsal_contracts
    cfg = RB2.smc_config()
    grid = PriceGrid(df, replace(cfg, square_off=time(15, 0)))
    sig = spot_signals(RB2, df, grid)
    acfg = RB2.algo_config("research", no_trade_dates=frozenset(), min_premium=None, max_premium=None,
                           max_spread_abs=None, max_spread_frac=None, **kw)
    eng = build_engine(acfg, ["sweep_reclaim_v2"], rulebook=RB2, contracts=rehearsal_contracts(df, acfg))
    eng.run_replay(df)
    return sig, one_position(sig, grid, 2.0) if len(sig) else sig, eng


def test_v2_two_levels_in_one_bar_give_one_trade():
    day0 = {3: (25050, 25100, 25050, 25050), 9: (25050, 25050, 25010, 25050)}    # PDH = the round number 25100
    df = pd.concat([_day(D[0], day0), _day(D[1], {20: (25090, 25105, 25088, 25092)})]).reset_index(drop=True)
    assert _both(df, KINDS) == [("07 11:00", -1, 25100.0)] * 2
    sig, one, eng = _trades(df)
    assert list(sig.level_kind) == ["PDH", "RN"] and list(one.level_kind) == ["PDH"]
    assert [t.intent.meta["tags"]["level_kind"] for t in eng.portfolio.trades.values()] == ["PDH"]


def test_v2_setups_both_ways_in_one_bar_give_no_trade():
    day0 = {3: (25050, 25060, 25050, 25050), 9: (25050, 25050, 25040, 25050)}    # PDH 25060, PDL 25040
    df = pd.concat([_day(D[0], day0), _day(D[1], {20: (25050, 25065, 25035, 25051)})]).reset_index(drop=True)
    assert _both(df) == [("07 11:00", -1, 25060.0), ("07 11:00", 1, 25040.0)]
    sig, one, eng = _trades(df)
    assert len(sig) == 2 and len(one) == 0
    assert not eng.portfolio.trades                                              # stage 2 and paper: the same rule


def test_v2_research_account_has_no_daily_trade_cap():
    assert RB2.raw["accounts"]["research"]["max_trades_per_day"] is None
    assert RB2.profile("research").max_trades_per_day is None and RB2.profile("paper").max_trades_per_day == 2
    assert RB1.profile("research").max_trades_per_day == 2                       # v1 exactly as tagged


EQ = {12: (25050, 25080, 25050, 25050), 27: (25050, 25083, 25050, 25050)}       # 15M highs 25080 and 25083
EQ_SWEEP = (25075, 25086, 25074, 25077)


@pytest.mark.parametrize("days,want", [
    ([{}, {20: EQ_SWEEP}], ["08"]),                                             # carried over sessions
    ([{}, {}, {20: EQ_SWEEP}], ["09"]),                                         # the third session after: still live
    ([{}, {}, {}, {20: EQ_SWEEP}], []),                                         # the fourth: expired
    ([{20: EQ_SWEEP}, {20: EQ_SWEEP}], ["07"]),                                 # used up yesterday, stays used up
    ([{20: (25075, 25088, 25075, 25087)}, {20: EQ_SWEEP}], []),                 # broken yesterday, stays broken
])
def test_v2_equal_highs_carry_over_sessions(days, want):
    df = pd.concat([_day(D[0], EQ)] + [_day(D[i + 1], b) for i, b in enumerate(days)])
    assert _both(df, ("EQH", "EQL")) == [(f"{d} 11:00", -1, 25083.0) for d in want]


def test_v2_short_session_sets_no_previous_day_levels():
    short = _day(D[1], {3: (25050, 25070, 25050, 25050)}, n5=59)                # 295 minutes
    assert _both(pd.concat([_day(D[0], DAY0), short, _day(D[2], {20: SWEEP})])) == [("08 11:00", -1, 25090.0)]


def test_v2_incomplete_bars():
    base = pd.concat([_day(D[0], DAY0), _day(D[1], {20: SWEEP, 40: SWEEP})]).reset_index(drop=True)
    assert _both(base) == [("07 11:00", -1, 25090.0)]
    late = base[base.ts != pd.Timestamp("2025-01-07 10:59")]                    # the setup bar's last minute is missing
    assert _both(late) == []                                                    # no entry on a stale close; level used
    # yesterday ends at 15:28 above 25100, today opens below it: yesterday's open bar must not break today's level
    gap = pd.concat([_day(D[0], {74: (25110, 25111, 25108, 25110)}), _day(D[1], {20: (25090, 25105, 25088, 25092)})])
    for df in (gap, gap[gap.ts != pd.Timestamp("2025-01-06 15:29")]):
        assert _both(df, ("RN",)) == [("07 11:00", -1, 25100.0)]


@pytest.mark.parametrize("seed", [5, 17, 23])
def test_exit_minute_and_one_position_follow_the_text(seed):
    """SYNTHETIC. A plain minute-by-minute walk gives the same exit minute, R and trade list as the vectorised code."""
    df = random_walk_minutes(60, seed=seed, start_date=date(2025, 1, 6))
    cfg = RB2.smc_config()
    grid = PriceGrid(df, replace(cfg, square_off=time(15, 0)))
    sig = spot_signals(RB2, df, grid)
    ends = []
    for t in sig.itertuples():
        d, end, R = t.direction, None, None
        entry, stop = round(100 * t.entry), round(100 * t.stop)                 # whole paise: "a touch" without float error
        tgt = entry + 2 * (entry - stop)
        for m in range(t.k + 1, 345):                                           # 344 = the 14:59 bar, closing at 15:00
            lo, hi = (grid.L, grid.H) if d == 1 else (-grid.H, -grid.L)
            if round(100 * lo[t.row, m]) <= d * stop:                           # stop first, at the open if it gapped
                end, R = m, min(-1.0, (grid.O[t.row, m] - t.entry) * d / t.risk)
            elif round(100 * hi[t.row, m]) >= d * tgt:
                end, R = m, 2.0
            if end is not None:
                break
        if end is None:
            end, R = 344, (grid.C[t.row, 344] - t.entry) * d / t.risk
        assert end == exit_minute(grid, t.row, t.k, t.entry, t.stop, d, 2.0) and R == pytest.approx(t.R)
        ends.append(end)
    want, busy = [], {}
    for (row, k), g in sig.assign(end=ends).groupby(["row", "k"], sort=True):
        if g.direction.nunique() == 1 and k > busy.get(row, -1):
            want.append((row, k, g.level_kind.iloc[0]))
            busy[row] = g.end.iloc[0]
    one = one_position(sig, grid, 2.0)
    assert len(one) >= 20 and list(zip(one.row, one.k, one.level_kind)) == want


def test_v2_enters_at_the_setup_bar_close():
    df = random_walk_minutes(60, seed=3, start_date=date(2025, 1, 6))
    ev = SMCEngine(replace(RB2.smc_config(), setup_level_kinds=("PDH", "PDL"))).run(df)
    sig = [e for e in ev if e.kind == "signal"]
    setups = {e.meta["trigger_id"]: e for e in ev if e.kind == "setup_confirmed"}
    assert sig
    for e in sig:
        s = setups[e.meta["trigger_id"]]
        assert e.available_at == s.available_at and e.meta["entry"] == s.price   # same bar, its close
        assert time(9, 30) <= e.available_at.time() <= time(14, 30)


def test_v2_one_position_and_no_trade_calendar():
    df = random_walk_minutes(40, seed=5, start_date=date(2025, 1, 6))
    cfg = RB2.smc_config()
    grid = PriceGrid(df, replace(cfg, square_off=time(15, 0)))
    sig = spot_signals(RB2, df, grid, SMCEngine(cfg).run(df)).dropna(subset=["R"])
    one = one_position(sig, grid, 2.0)
    assert 0 < len(one) <= len(sig)
    for _, g in one.groupby("row"):                              # never two trades open at once
        g = g.sort_values("k")
        ends = [exit_minute(grid, int(t.row), int(t.k), t.entry, t.stop, int(t.direction), 2.0) for t in g.itertuples()]
        assert all(k2 > e1 for k2, e1 in zip(g.k.iloc[1:], ends[:-1]))
    day = one.day.iloc[0]
    kept = stage1_filters(sig, RB2.raw["stage1"], frozenset({day}), grid, 2.0)
    assert day not in set(kept.day)


def test_v1_is_exactly_as_tagged():
    assert RB1.hash == "074c0db0951df911"
    c = RB1.smc_config()
    assert c.sweep_entry == "1m_retest" and c.round_number_step == 0.0
    assert c.setup_level_kinds == ("PDH", "PDL")
    assert "stage1" not in RB1.raw


def test_v2_changes_only_what_was_chosen():
    a, b = RB1.raw, RB2.raw
    assert a["setup_5m"]["sweep_min_penetration_pts"] == b["setup_5m"]["sweep_min_penetration_pts"]
    assert a["setup_5m"]["rejection_wick_min_frac"] == b["setup_5m"]["rejection_wick_min_frac"]
    assert a["exit"] == b["exit"]                                  # exits unchanged
    assert b["entry"]["mode"] == "5m_close" and b["entry"]["window_end"] == "14:30"
    assert b["statistics"]["alpha"] == 0.025 and b["gates"]["gate1_max_p_vs_random"] == 0.025
    assert b["windows"]["frozen_file"] != a["windows"]["frozen_file"]
    assert RB2.profile("research").allowed_strategies == ("sweep_reclaim_v2",)


def _hand_made(d, bars, flat):
    """One session of 75 five-minute bars (o, h, l, c); every bar not given is flat."""
    rows = []
    for i in range(75):
        o, h, l, c = bars.get(i, (flat,) * 4)
        for m, r in enumerate(((o, o, o, o), (o, h, o, h), (h, h, l, l), (l, max(l, c), l, c), (c, c, c, c))):
            rows.append((pd.Timestamp(d) + pd.Timedelta(minutes=555 + 5 * i + m), *r))
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"])


@pytest.mark.parametrize("lift", [0.0, 20.0])
def test_v2_exact_distances_survive_rounding_across_16384(lift):
    """Floats are half as fine above 16,384: 8 and 1 points across it can look too long or too short by 1e-12."""
    q = lambda x: round(x + lift, 2)
    f = q(16350.0)
    highs = _hand_made(date(2022, 6, 6), {12: (f, q(16376.15), f, f), 27: (f, q(16384.15), f, f),
                                          40: (q(16378), q(16386.5), q(16376), q(16379))}, f)
    got = [(str(a.time())[:5], d) for a, d, lv, _ in engine_signals(highs, RB2.smc_config()) if lv == q(16384.15)]
    assert got == [("12:40", -1)]                                # equal highs exactly 8 points apart
    g = q(16420.0)
    poke = pd.concat([_hand_made(date(2022, 6, 6), {5: (g, g, q(16384.10), g)}, g),
                      _hand_made(date(2022, 6, 7), {20: (q(16386), q(16386.5), q(16383.10), q(16386.3))}, g)], ignore_index=True)
    got = [(str(a.time())[:5], d) for a, d, lv, _ in engine_signals(poke, RB2.smc_config()) if lv == q(16384.10)]
    assert got == [("11:00", 1)]                                 # a poke of exactly 1 point
    assert RB1.smc_config().price_tolerance == 0.0               # v1 as tagged


@pytest.mark.parametrize("close,emergency", [(170.0, False), (110.0, True)])
def test_v2_emergency_close_is_judged_on_the_minutes_close(close, emergency):
    """execution_model.emergency_close: a candle's low does not count; the sale is at that minute's close bid."""
    from datetime import datetime, timedelta
    from algo.hist_quotes import HistoricalOptionQuotes
    from algo.run import build_engine
    d0, d1 = date(2026, 7, 14), date(2026, 7, 15)
    df = pd.concat([_hand_made(d0, {0: (24600, 24650, 24560, 24600)}, 24600.0),
                    _hand_made(d1, {**{i: (24590.0,) * 4 for i in range(75)}, 0: (24612.4, 24612.4, 24590, 24590), 12: (24590, 24590, 24566, 24566),
                                    13: (24566, 24571, 24551, 24568), **{i: (24568.0,) * 4 for i in range(14, 75)}}, 24568.0)], ignore_index=True)
    rows = []
    for m in range(375):
        ts = datetime.combine(d1, time(9, 15)) + timedelta(minutes=m)
        o = h = l = c = 170.0
        if ts.time() == time(10, 35):
            l, c = 100.0, close
        elif ts.time() > time(10, 35):
            o = h = l = c = close
        rows += [dict(ts=ts, expiry=e, strike=24550, right="CE", open=o, high=h, low=l, close=c) for e in (date(2026, 7, 21), date(2026, 7, 28))]
    cfg = RB2.algo_config("research")
    eng = build_engine(cfg, ["sweep_reclaim_v2"], rulebook=RB2, quotes=HistoricalOptionQuotes(cfg, pd.DataFrame(rows)))
    eng.run_replay(df)
    (tr,) = eng.portfolio.trades.values()
    if emergency:
        assert tr.closed_at.time() == time(10, 36) and tr.exit_reason == "emergency_loss"
        assert 109.8 <= tr.legs[0].exit_avg < 110.0 and "emergency_loss" in str(eng.risk.halted)
    else:
        assert tr.closed_at.time() == time(15, 0) and not eng.emergencies
