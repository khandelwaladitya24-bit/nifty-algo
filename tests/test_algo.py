import asyncio
import math
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pandas as pd
import pytest

from algo.config import PROFILES, AlgoConfig
from algo.costs import CostModel
from algo.events import FillEvent, OrderEvent
from algo.instruments import OptionContract, trade_expiry, weekly_expiry
from algo.live import LiveRunner, MinuteBarBuilder
from algo.pricing import black76, business_year_frac, greeks, implied_vol
from algo.report import trades_frame
from algo.run import build_engine
from algo.strategies.base import Context, ExitPlan, LegSpec, TradeIntent
from smc_engine.bars import iter_minute_bars
from smc_engine.synthetic import random_walk_minutes

TUE, MON, WED = date(2026, 12, 1), date(2026, 11, 30), date(2026, 12, 2)


# ---------------------------------------------------------------- instruments / pricing / costs
def test_weekly_expiry_rules():
    assert weekly_expiry(WED) == date(2026, 12, 8)
    assert weekly_expiry(TUE) == TUE
    assert weekly_expiry(MON, holidays=(TUE,)) == MON           # Tuesday holiday -> Monday expiry
    assert trade_expiry(TUE, True, True) == date(2026, 12, 8)   # buyers skip expiry day
    assert trade_expiry(TUE, False, True) == TUE                # sellers may use it


def test_black76_parity_iv_roundtrip_and_greeks():
    F, K, T, r = 25000.0, 25100.0, 3 / 252, 0.065
    c, p = black76(F, K, T, r, 0.13, "CE"), black76(F, K, T, r, 0.13, "PE")
    assert c - p == pytest.approx(math.exp(-r * T) * (F - K), abs=1e-6)
    assert implied_vol(c, F, K, T, r, "CE") == pytest.approx(0.13, abs=1e-4)
    g = greeks(F, K, T, r, 0.13, "PE")
    assert -1 < g["delta"] < 0 and g["gamma"] > 0 and g["theta"] < 0


def test_trading_clock_decays_through_the_day():
    a = business_year_frac(datetime(2026, 12, 1, 9, 30), TUE)
    b = business_year_frac(datetime(2026, 12, 1, 15, 0), TUE)
    assert a > b > 0
    assert business_year_frac(datetime(2026, 11, 30, 15, 0), TUE) > a  # day before carries more time


def test_cost_model_worked_example():
    cm = CostModel()
    buy = cm.fill_cost(+1, 100.0, 65)        # 6,500 premium
    sell = cm.fill_cost(-1, 120.0, 65)       # 7,800 premium
    exp_buy = 20 + 6500 * 0.0003553 + 6500 * 1e-6 + 6500 * 0.00003 + 0.18 * (20 + 6500 * 0.0003553 + 6500 * 1e-6)
    exp_sell = 20 + 7800 * 0.0003553 + 7800 * 1e-6 + 7800 * 0.0015 + 0.18 * (20 + 7800 * 0.0003553 + 7800 * 1e-6)
    assert buy == pytest.approx(exp_buy) and sell == pytest.approx(exp_sell)
    assert 60 < buy + sell < 75                                # ~Rs 68 per 1-lot round trip


# ---------------------------------------------------------------- execution
def _warm_engine(profile="research", strategies=(), sessions=3, seed=4, **cfg_kw):
    cfg = AlgoConfig(profile=PROFILES[profile], **cfg_kw)
    eng = build_engine(cfg, list(strategies))
    df = random_walk_minutes(sessions, seed=seed)
    bars = list(iter_minute_bars(df))
    for b in bars[:60]:
        eng.on_spot_bar(b)
    return eng, bars[60:]


def _ctx(eng, bar):
    return Context(bar.end, bar, eng.state, "range", {}, 0, bar.session)


def _iron_fly(bar):
    legs = [LegSpec("CE", 4, +1), LegSpec("PE", 4, +1), LegSpec("CE", 0, -1), LegSpec("PE", 0, -1)]
    return TradeIntent("test", "credit_spread", 0, legs, ExitPlan("premium", take_profit_frac=5, stop_loss_frac=5),
                       bar.end, bar.close, "test")


def test_hedge_first_entry_and_shorts_first_exit():
    eng, rest = _warm_engine()
    log = []
    eng.bus.subscribe(OrderEvent, lambda e: log.append(("order", e.side, e.status, e.purpose)))
    eng.bus.subscribe(FillEvent, lambda e: log.append(("fill", e.side, "filled", e.purpose)))
    eng._handle_intent(_iron_fly(rest[0]), _ctx(eng, rest[0]))
    for b in rest[1:40]:
        eng.on_spot_bar(b)
    (t,) = eng.portfolio.trades.values()
    eng.close_trade(t, "test", urgent=False)
    for b in rest[40:80]:
        eng.on_spot_bar(b)
    eng.bus.dispatch()
    entry = [x for x in log if x[3] == "entry"]
    first_sell_working = next(i for i, x in enumerate(entry) if x[0] == "order" and x[1] == -1)
    buys_filled = [i for i, x in enumerate(entry) if x[0] == "fill" and x[1] == 1]
    assert len(buys_filled) == 2 and max(buys_filled) < first_sell_working, "a short leg was sent before its hedge"
    exits = [x for x in log if x[3] == "exit" and x[0] == "fill"]
    assert [s for _, s, _, _ in exits] == [1, 1, -1, -1], "exit must buy back shorts before selling longs"
    assert t.status == "closed"


def test_freeze_quantity_slicing():
    eng, _ = _warm_engine(freeze_qty=130)
    assert eng.oms._slices(195) == [130, 65]
    assert eng.oms._slices(65) == [65]


def test_limit_chase_reaches_marketable_and_fills():
    eng, rest = _warm_engine()
    bar = rest[0]
    intent = TradeIntent("test", "long_premium", 1, [LegSpec("CE", 0, +1)],
                         ExitPlan("spot", spot_stop=bar.close - 20, spot_target=bar.close + 40), bar.end, bar.close, "t")
    eng._handle_intent(intent, _ctx(eng, bar))
    (o,) = eng.oms.orders.values()
    limits = [o.limit]
    for _ in range(eng.cfg.chase_steps + 1):          # same quotes, no new bars: only chasing can fill it
        if o.status == "filled":
            break
        eng.oms.step(bar.end)
        limits.append(o.limit)
    assert o.status == "filled"
    assert limits == sorted(limits), "a buy may only be repriced upward"


# ---------------------------------------------------------------- risk
def test_buy_only_profile_blocks_short_premium_and_sizes_to_budget():
    eng, rest = _warm_engine("buy_only")
    bar = rest[0]
    eng._handle_intent(_iron_fly(bar), _ctx(eng, bar))
    assert eng.rejections[("test", "category_blocked_by_profile")] == 1
    far = TradeIntent("t2", "long_premium", 1, [LegSpec("CE", 0, +1)],
                      ExitPlan("spot", spot_stop=bar.close - 200, spot_target=bar.close + 400), bar.end, bar.close, "x")
    eng._handle_intent(far, _ctx(eng, bar))
    assert eng.rejections[("t2", "too_risky_for_budget")] == 1   # 200-pt stop: ~Rs 7k planned vs Rs 500 budget


def test_kill_switch_flattens_and_halts():
    tiny = replace(PROFILES["research"], daily_loss_limit=1e-6)
    eng, rest = _warm_engine()
    bar = rest[0]
    intent = TradeIntent("t", "long_premium", 1, [LegSpec("CE", 0, +1)],
                         ExitPlan("spot", spot_stop=bar.close - 30, spot_target=bar.close + 60), bar.end, bar.close, "t")
    eng._handle_intent(intent, _ctx(eng, bar))
    eng.cfg.profile = eng.risk.p = tiny            # the limit tightens after entry: any loss now breaches it
    for b in rest[1:30]:
        eng.on_spot_bar(b)
    assert eng.risk.halted and "daily_loss_limit" in eng.risk.halted
    assert not eng.portfolio.active()
    eng._handle_intent(intent, _ctx(eng, rest[30]))
    assert eng.rejections[("t", "halted")] == 1


# ---------------------------------------------------------------- full replays
@pytest.fixture(scope="module")
def research_run():
    cfg = AlgoConfig(profile=PROFILES["research"])
    eng = build_engine(cfg, ["smc_buyer", "orb_buyer", "iron_fly", "trend_credit_spread"])
    eng.run_replay(random_walk_minutes(40, seed=21))
    return eng


def test_replay_is_flat_every_night(research_run):
    eng = research_run
    assert not eng.portfolio.active()
    for t in eng.portfolio.trades.values():
        if t.opened_at:
            assert t.closed_at.date() == t.opened_at.date(), f"trade {t.id} held overnight"
            assert t.opened_at.time() <= eng.cfg.square_off
            assert t.costs > 0


def test_every_strategy_category_traded_in_research(research_run):
    tr = trades_frame(research_run)
    assert {"long_premium", "credit_spread"} <= set(tr.category)


def test_buy_only_profile_never_holds_a_short_leg():
    cfg = AlgoConfig(profile=replace(PROFILES["buy_only"], risk_per_trade=1.0, max_premium_frac=1.0))
    eng = build_engine(cfg, ["smc_buyer", "orb_buyer", "iron_fly", "trend_credit_spread"])
    eng.run_replay(random_walk_minutes(60, seed=5))
    for t in eng.portfolio.trades.values():
        assert t.category == "long_premium" and all(l.side == 1 for l in t.legs) and t.lots == 1


# ---------------------------------------------------------------- live shell
def test_minute_bar_builder():
    mb = MinuteBarBuilder(time(9, 15), time(15, 30))
    t0 = datetime(2026, 12, 1, 9, 15, 5)
    assert mb.on_tick(t0, 100) is None
    assert mb.on_tick(t0 + timedelta(seconds=30), 103) is None
    b = mb.on_tick(t0 + timedelta(seconds=60), 101)
    assert (b.open, b.high, b.low, b.close, b.end) == (100, 103, 100, 103, datetime(2026, 12, 1, 9, 16))


def test_live_runner_drives_engine_from_ticks():
    cfg = AlgoConfig(profile=PROFILES["paper"])
    eng = build_engine(cfg, ["orb_buyer"])
    df = random_walk_minutes(1, seed=2).head(90)

    async def feed():
        for r in df.itertuples():
            for sec, px in ((1, r.open), (20, r.high), (40, r.low), (59, r.close)):
                yield ("spot", r.ts.to_pydatetime() + timedelta(seconds=sec), px)
            await asyncio.sleep(0)

    runner = LiveRunner(eng, feed(), clock=lambda: df.ts.iloc[-1].to_pydatetime())
    asyncio.run(asyncio.wait_for(runner.run(), timeout=10))
    assert len(eng.state.bars) == 89          # the last minute closes on the next tick / timer
