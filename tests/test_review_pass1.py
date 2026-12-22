"""Sentences that the round 2 review asked for (rulebook v2), each checked against the code. SYNTHETIC data only."""
import math
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd
import pytest

from algo.config import AlgoConfig
from algo.contracts import ContractMaster
from algo.costs import CostModel
from algo.hist_quotes import HistoricalOptionQuotes
from algo.instruments import OptionContract
from algo.market import Quote
from algo.option_risk import option_risk
from algo.pricing import black76, business_year_frac, implied_vol
from algo.reference import cost_rates_on
from algo.research import PriceGrid, blocks, day_features, exit_minute
from algo.rulebook import Rulebook
from algo.run import build_engine
from algo.synthetic_options import option_candles
from smc_engine.bars import load_minute_csv
from smc_engine.event_study import r_bracket
from smc_engine.playbook import SMCEngine
from smc_engine.synthetic import random_walk_minutes
from smc_engine.types import Bar
from test_stage2_v2 import QUIET, RB1, RB2, day, engine_on, keys_eng, keys_s1, stage1_trades

D = date(2025, 1, 7)
LONG = (25050, 25050, 24996, 25030)          # sweeps 25,000: long at the close 25,030, stop 24,993.5, R 36.5, target 25,103
COLS = ["open", "high", "low", "close"]


def ticks(seed: int, until: str) -> pd.DataFrame:
    """The reviewer's data: 300 sessions from 3 Jan 2022, prices on the 0.05 grid (cut after `until` to save time)."""
    df = random_walk_minutes(300, start_price=18000.0, seed=seed, start_date=date(2022, 1, 3))
    for c in COLS:
        df[c] = ((df[c] / 0.05).round() * 0.05).round(2)
    return df[df.ts < pd.Timestamp(until) + timedelta(days=1)].reset_index(drop=True)


def without_tolerance(rb: Rulebook) -> Rulebook:
    raw = {k: v for k, v in rb.raw.items() if k != "rounding"}
    return Rulebook(raw, rb.path)


# ---- rounding.rule ---------------------------------------------------------------------------------------------------
def test_an_exact_touch_of_the_target_counts():
    """Seed 442, 17 Aug 2022: short at 10:40 from 18,239.60, stop 18,249.15, target 18,220.50, which is the exact low at 10:44."""
    df, at = ticks(442, "2022-08-17"), pd.Timestamp("2022-08-17 10:40")
    out = {}
    for name, rb in (("v2", RB2), ("no tolerance", without_tolerance(RB2))):
        raw, s1 = stage1_trades(df, rb)
        eng = engine_on(df, rb=rb)
        t, e = s1[s1.time == at].iloc[0], [x for x in eng.portfolio.trades.values() if x.created_at == at][0]
        grid = PriceGrid(df, replace(rb.smc_config(), square_off=time(15, 0)))
        end = exit_minute(grid, int(t.row), int(t.k), t.entry, t.stop, -1, 2.0)
        out[name] = (t.R, end + 556, e.exit_reason, e.closed_at.hour * 60 + e.closed_at.minute)
    assert out["v2"] == (2.0, 645, "target", 645)                               # 10:45 in Stage 1 and in the engine
    assert out["no tolerance"][0] == -1.0 and out["no tolerance"][2] == "stop"  # what float rounding made of it


def test_an_exact_touch_counts_for_the_stop_and_the_benchmarks_too():
    """B1 and B2 use entry + R as their stop, which float rounding can move just past the price that touches it. The same for
    a long trade's target."""
    grid = np.full((1, 6), 0.0)
    lost, won = {0.0: 0, 1e-6: 0}, {0.0: 0, 1e-6: 0}
    for i in range(300):
        entry, stop = round(18000.05 + 3.15 * i, 2), round(18000.05 + 3.15 * i - 9.55 - 0.05 * (i % 9), 2)
        touch = round(2 * entry - stop, 2)                                      # B2: a short from `entry`, stop at entry + R
        H, L, C = grid + entry, grid + entry, grid + entry
        H[0, 3] = touch
        for tol in lost:
            lost[tol] += r_bracket(H, L, C, 0, [entry], [entry + (entry - stop)], -1, 5, 2.0, tol=tol)[0] != -1.0
        H[0, 3] = round(3 * entry - 2 * stop, 2)
        for tol in won:
            won[tol] += r_bracket(H, L, C, 0, [entry], [stop], 1, 5, 2.0, tol=tol)[0] != 2.0
    assert lost[1e-6] == 0 < lost[0.0] and won[1e-6] == 0 < won[0.0]


def test_a_wick_of_exactly_the_minimum_counts():
    """Seed 417, 10 Feb 2023, bar 12:40-12:45: wick 3.85 of a range of 11.00 = 0.35."""
    bar = Bar(5, datetime(2023, 2, 10, 12, 40), datetime(2023, 2, 10, 12, 45), 15599.80, 15606.95, 15595.95, 15606.80, date(2023, 2, 10), 0)
    assert SMCEngine(RB2.smc_config())._rejection(bar, 1)
    assert not SMCEngine(without_tolerance(RB2).smc_config())._rejection(bar, 1)
    assert not SMCEngine(RB1.smc_config())._rejection(bar, 1)                   # v1 stays as tagged
    short = replace(bar, open=15599.75)                                         # one tick less wick is still too little
    assert not SMCEngine(RB2.smc_config())._rejection(short, 1)
    df = ticks(417, "2023-02-10")
    raw, s1 = stage1_trades(df)
    at = pd.Timestamp("2023-02-10 12:45")
    assert at in set(s1.time) and at in {t.created_at for t in engine_on(df).portfolio.trades.values()}


def test_the_tolerance_is_a_v2_key_far_below_one_tick():
    assert RB1.smc_config().price_tolerance == 0.0 and AlgoConfig().smc.price_tolerance == 0.0
    assert RB2.smc_config().price_tolerance == RB2.raw["rounding"]["tolerance_pts"] == 1e-6


# ---- session, levels, blocks, gap day --------------------------------------------------------------------------------
def test_rows_outside_the_session_are_dropped(tmp_path):
    df = random_walk_minutes(25, seed=101, start_date=date(2025, 1, 6)).rename(columns={"ts": "datetime"})
    extra = []
    for d, g in df.groupby(df.datetime.dt.date):
        for hhmm, px in (("09:07", g.open.iloc[0] + 40), ("09:14", g.open.iloc[0] - 40), ("15:30", g.close.iloc[-1] + 90)):
            extra.append((pd.Timestamp(f"{d} {hhmm}"), px, px, px, px))
    df.to_csv(tmp_path / "a.csv", index=False)
    pd.concat([df, pd.DataFrame(extra, columns=df.columns)]).sort_values("datetime").to_csv(tmp_path / "b.csv", index=False)
    a, b = load_minute_csv(tmp_path / "a.csv"), load_minute_csv(tmp_path / "b.csv")
    assert a.equals(b) and a.ts.dt.strftime("%H:%M").min() == "09:15" and a.ts.dt.strftime("%H:%M").max() == "15:29"


def test_the_bar_that_confirms_a_new_equal_level_does_not_clear_an_old_one():
    """Seed 307, 28 Jan 2022: the 11:45-12:00 bar confirms a swing at 18,602.20 and is itself the first to close beyond the old
    level 18,599.10. Only bars that closed before it count, so no new level is added and there is no short at 12:10."""
    df = ticks(307, "2022-01-28")
    ev = SMCEngine(RB2.smc_config()).run(df)
    eqh = [(e.available_at, e.price) for e in ev if e.name == "level_EQH"]
    assert 18599.1 in [p for _, p in eqh] and 18602.2 not in [p for _, p in eqh]
    bar = df[(df.ts >= "2022-01-28 11:45") & (df.ts < "2022-01-28 12:00")]
    assert bar.high.max() >= 18599.1 + 1 and bar.close.iloc[-1] > 18599.1
    raw, s1 = stage1_trades(df)
    assert pd.Timestamp("2022-01-28 12:10") not in set(s1.time)


def test_levels_carry_over_inside_one_stretch_and_start_empty_in_another():
    eq = {12: (25050, 25080, 25050, 25050), 27: (25050, 25083, 25050, 25050)}   # equal highs, level 25,083
    first = day(date(2025, 1, 6), [eq.get(i, (25050.0,) * 4) for i in range(75)], 25050.0)
    second = day(D, [(25050.0,) * 4] * 20 + [(25075, 25086, 25074, 25077)], 25050.0)
    both = pd.concat([first, second], ignore_index=True)
    assert "EQH" in set(stage1_trades(both)[0].level_kind)                      # Stage 1: train + validation in one stretch
    alone = {e.name for e in SMCEngine(RB2.smc_config()).run(second) if e.kind == "level"}
    kinds = {t.intent.meta["tags"]["level_kind"] for t in engine_on(second).portfolio.trades.values()}
    assert not alone & {"level_EQH", "level_EQL"} and not kinds & {"PDH", "PDL", "EQH", "EQL"}


def test_stability_blocks_start_on_the_first_of_the_month():
    b = blocks(date(2021, 5, 24), date(2024, 12, 9), RB2.raw["stability_blocks_months"])
    assert b[:2] == [(date(2021, 5, 24), date(2021, 6, 30)), (date(2021, 7, 1), date(2021, 8, 31))]
    assert b[-1] == (date(2024, 11, 1), date(2024, 12, 9)) and len(b) == 22
    assert blocks(date(2021, 6, 10), date(2021, 12, 31), 2)[0] == (date(2021, 6, 10), date(2021, 7, 31))


def test_gap_day_means_beyond_the_previous_sessions_high_or_low():
    lo_hi = [(25000, 25100), (25040, 25060), (25061, 25200), (25061, 25200), (25060, 25300)]     # (open = low, high)
    days = [date(2025, 1, 6) + timedelta(days=i) for i in range(5)]
    df = pd.concat([pd.DataFrame(dict(ts=[pd.Timestamp(d) + pd.Timedelta(hours=9, minutes=15 + m) for m in range(30 if i == 1 else 375)],
                                      open=float(lo), high=float(hi), low=float(lo), close=float(lo)))
                    for i, (d, (lo, hi)) in enumerate(zip(days, lo_hi))], ignore_index=True)
    f = day_features(PriceGrid(df, RB2.smc_config()), None, None, df)
    assert list(f.gap) == [False, False, True, False, True]                     # day 2 is measured against a 30-minute session


# ---- candles: cancelled entries, missing candles, a missing last minute ------------------------------------------------
def spot_day(changes: dict, first=LONG, later: dict | None = None) -> pd.DataFrame:
    """Long at 10:05 on a quiet day, then {"HH:MM": (open, high, low, close)} for single minutes."""
    df = day(D, [QUIET] * 9 + [first], 25050.0)
    for hhmm, px in {**changes, **(later or {})}.items():
        df.loc[df.ts == pd.Timestamp(f"{D} {hhmm}"), COLS] = px
    return df


@pytest.mark.parametrize("next_open,why", [
    (25030.0, None), (25048.20, None),                      # 0.5 R is 18.25 points: 25,048.25
    (25048.25, "spot_beyond_0.5R"), (25060.0, "spot_beyond_0.5R"),
    (24993.55, None), (24993.50, "stop_touched_before_fill"), (24980.0, "stop_touched_before_fill")])
def test_an_entry_is_cancelled_by_the_open_of_the_next_minute(next_open, why):
    px = (next_open, max(next_open, 25030.0), min(next_open, 25030.0), 25030.0)
    df = spot_day({"10:05": px})
    raw, s1 = stage1_trades(df)
    (t,) = engine_on(df).portfolio.trades.values()
    assert len(s1) == 1                                                         # Stage 1 does not apply the rule
    assert (t.status == "cancelled" and t.exit_reason == f"missed:{why}") if why else t.opened_at is not None


def test_the_cancel_limit_survives_rounding():
    """'0.5 R or more': an open exactly 0.5 R away cancels, also where 0.5 x R is off by a float error."""
    grid = [(round(25022 + 0.05 * i, 2), round(24996 + 0.05 * j, 2)) for i in range(40) for j in range(40)]     # (close, low)
    half = lambda c, lo: round(c + (c - lo + 2.5) / 2, 2)
    c, lo = next((c, lo) for c, lo in grid if round(100 * (c - lo + 2.5)) % 10 == 0 and (half(c, lo) - c) < 0.5 * abs(c - (lo - 2.5)))
    o = half(c, lo)
    df = spot_day({"10:05": (o, o, c, c)}, first=(25050, 25050, lo, c))
    status = {n: [t.status for t in engine_on(df, rb=rb).portfolio.trades.values()] for n, rb in (("v2", RB2), ("no tolerance", without_tolerance(RB2)))}
    assert status["v2"] == ["cancelled"] and status["no tolerance"] != ["cancelled"]


def test_the_position_is_free_again_after_a_cancelled_entry():
    # 10:05 long cancelled by the next open; the 10:10-10:15 bar sweeps 25,100 and gives a short
    up = {"10:05": (25060.0, 25061.0, 25059.0, 25060.0), **{f"10:{m:02d}": (25060.0, 25061.0, 25059.0, 25060.0) for m in range(6, 10)},
          "10:10": (25060.0, 25095.0, 25060.0, 25095.0), "10:11": (25095.0, 25102.0, 25090.0, 25090.0),
          "10:12": (25090.0, 25090.0, 25080.0, 25080.0), "10:13": (25080.0, 25081.0, 25079.0, 25080.0),
          "10:14": (25080.0, 25081.0, 25079.0, 25080.0)}
    df = spot_day(up)
    df.loc[df.ts >= pd.Timestamp(f"{D} 10:15"), COLS] = (25080.0, 25081.0, 25079.0, 25080.0)
    eng = engine_on(df)
    assert [(t.created_at.strftime("%H:%M"), t.status == "cancelled") for t in eng.portfolio.trades.values()] == [("10:05", True), ("10:15", False)]
    raw, s1 = stage1_trades(df)
    assert [t.strftime("%H:%M") for t in s1.time] == ["10:05"]                  # in Stage 1 the first trade is still open


def on_candles(df, drop=()):
    """The option engine on made-up candles, without the option candles of the minutes in `drop`."""
    cfg = RB2.algo_config()
    c = option_candles(df, cfg)
    c = c[~c.ts.dt.strftime("%H:%M").isin(set(drop))]
    eng = build_engine(cfg, [RB2.raw["strategy"]], quotes=HistoricalOptionQuotes(cfg, c), rulebook=RB2)
    eng.run_replay(df)
    return eng, c


def minutes(a: str, b: str) -> list[str]:
    return [t.strftime("%H:%M") for t in pd.date_range(f"{D} {a}", f"{D} {b}", freq="min")]


def test_an_exit_without_a_candle_uses_the_last_one_then_waits():
    stop = {"10:30": (25030.0, 25030.0, 24990.0, 25030.0)}                      # touches the stop in the minute 10:30-10:31
    other = {"11:00": (25030.0, 25030.0, 25020.0, 25020.0)}
    df = spot_day(stop, later=other)
    base, c = on_candles(df)
    (t0,) = base.portfolio.trades.values()
    leg = t0.legs[0].contract
    low = lambda hhmm: c[(c.ts == pd.Timestamp(f"{D} {hhmm}")) & (c.strike == leg.strike) & (c.right == leg.right) & (c.expiry == leg.expiry)].low.iloc[0]
    bid = lambda px: math.floor((px - max(0.10, 0.002 * px) / 2) / 0.05 + 1e-9) * 0.05
    assert t0.legs[0].exit_avg == pytest.approx(bid(low("10:30")) - 0.10)
    old, _ = on_candles(df, minutes("10:26", "10:30"))                          # the last candle is 5 minutes old: 10:25
    (t1,) = old.portfolio.trades.values()
    assert t1.closed_at == t0.closed_at and t1.legs[0].exit_avg == pytest.approx(bid(low("10:25")) - 0.10)
    none, _ = on_candles(df, minutes("10:25", "10:39"))                         # nothing recent: retried until 10:40 trades again
    (t2,) = none.portfolio.trades.values()
    assert t2.closed_at == datetime(2025, 1, 7, 10, 41) and none.risk.halted.startswith("exit_failed_")


def test_three_failed_exits_end_the_day_for_entries():
    # after the failed exits the 11:00-11:05 bar sweeps 24,900: a setup that a normal day would take
    df = spot_day({"10:30": (25030.0, 25030.0, 24990.0, 25030.0)})
    i = df.index[df.ts == pd.Timestamp(f"{D} 11:00")][0]
    for j, px in enumerate([(25030, 25030, 24896, 24896), (24896, 24950, 24896, 24950), (24950, 24951, 24949, 24950),
                            (24950, 24951, 24949, 24950), (24950, 24951, 24949, 24950)]):
        df.loc[i + j, COLS] = px
    df.loc[i + 5:, COLS] = (24950.0, 24951.0, 24949.0, 24950.0)
    df[COLS] = df[COLS].astype(float)
    ok, _ = on_candles(df)
    halted, _ = on_candles(df, minutes("10:25", "10:39"))
    assert [t.created_at.strftime("%H:%M") for t in ok.portfolio.trades.values()] == ["10:05", "11:05"]
    assert [t.created_at.strftime("%H:%M") for t in halted.portfolio.trades.values()] == ["10:05"]
    assert halted.rejections[("sweep_reclaim_v2", "halted")] == 1


def test_a_missing_last_minute():
    """No 1M bar ends at 15:00: Stage 1 leaves the open trade out, the engine closes it at the next bar."""
    df = spot_day({})
    df = df[df.ts != pd.Timestamp(f"{D} 14:59")].reset_index(drop=True)
    raw, s1 = stage1_trades(df)
    (t,) = engine_on(df).portfolio.trades.values()
    assert len(raw) == 0 == len(s1) and (t.exit_reason, t.closed_at) == ("time_exit", datetime(2025, 1, 7, 15, 1))


# ---- risk_model.inputs, risk_model.costs -----------------------------------------------------------------------------
def test_the_written_inputs_of_net_r_are_the_ones_the_code_uses():
    rm, cfg = RB2.raw["risk_model"], RB2.algo_config()
    i, c, cm = rm["inputs"], rm["costs"], CostModel(cfg.brokerage_per_order, scale=cfg.cost_scale)
    assert (i["interest_rate"], i["overnight_weight"], i["fallback_iv"]) == (cfg.risk_free, cfg.sim_overnight_weight, cfg.sim_iv)
    assert (c["brokerage_per_order_rs"], c["gst"], c["sebi_fee"], c["stamp_duty"]) == (cm.brokerage_per_order, cm.gst, cm.sebi, cm.stamp_buy)

    # planned loss from the text alone, for a call bought on 3 Dec 2024 (holiday-free) and a put bought across Christmas
    def T(now, expiry):
        n = sum(x.weekday() < 5 and x not in cfg.holidays for x in (now.date() + timedelta(days=k) for k in range(1, (expiry - now.date()).days + 1)))
        left = (datetime.combine(now.date(), time(15, 30)) - now).total_seconds() / 60
        return (left / 375 + n * (1 + i["overnight_weight"])) / i["trading_days_per_year"]

    def cost(price, qty, sell, on):
        stt, txn = cost_rates_on(on)
        fees = (txn + c["sebi_fee"]) * price * qty
        return (c["brokerage_per_order_rs"] + fees) * (1 + c["gst"]) + (stt if sell else c["stamp_duty"]) * price * qty

    for now, expiry, right, spot, stop in ((datetime(2024, 12, 3, 10, 5), date(2024, 12, 5), "CE", 24400.0, 24370.0),
                                           (datetime(2024, 12, 23, 14, 45), date(2024, 12, 26), "PE", 23700.0, 23728.5)):
        q, qty = Quote(OptionContract(expiry, int(spot), right), 119.85, 120.15, now), 25
        then = min(now + timedelta(minutes=rm["stop_horizon_min"]), datetime.combine(now.date(), time(15, 0)))
        fwd = lambda s, t: s * math.exp(i["interest_rate"] * t)
        t0, t1 = T(now, expiry), T(then, expiry)
        assert t0 == pytest.approx(business_year_frac(now, expiry, holidays=cfg.holidays))
        iv = implied_vol(q.mid, fwd(spot, t0), spot, t0, i["interest_rate"], right)
        model = black76(fwd(stop, t1), spot, t1, i["interest_rate"], iv - rm["iv_shock_vol_pts"] / 100, right)
        buy, sell = q.ask + 0.10, model - (q.ask - q.bid) / 2 - 0.10
        want = (buy - sell) * qty + cost(buy, qty, False, now.date()) + cost(sell, qty, True, now.date())
        got = option_risk(q.contract, q, spot, stop, now, qty, cfg, cm, time(15, 0)).planned_loss
        assert got == pytest.approx(want, abs=0.01)
