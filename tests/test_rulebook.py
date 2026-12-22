import asyncio
import json
import os
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from algo.audit import AuditLog, verify
from algo.brokers.paper import PaperBroker
from algo.config import AlgoConfig
from algo.contracts import ContractMaster, normalise_contract_frame
from algo.costs import CostModel
from algo.events import EventBus, RiskEvent, SignalEvent
from algo.hist_quotes import HistoricalOptionQuotes
from algo.instruments import OptionContract
from algo.live import LiveRunner
from algo.market import Quote
from algo.oms import Order
from algo.option_risk import option_risk
from algo.recorder import QuoteRecorder, RecordedQuotes, load_recorded, replay_recorded
from algo.reference import cost_rates_on, expiry_weekday_on, lot_size_rule, unverified_in
from algo.report import trades_frame
from algo.research import (Data, check_windows_frozen, classify, compute_windows, futures_signs,
                           run_test_window, stage1)
from algo.rulebook import Rulebook
from algo.run import build_engine, rehearsal_contracts
from algo.stats import mean_ci, stationary_bootstrap
from algo.strategies.base import Context, ExitPlan, LegSpec, TradeIntent
from algo.synthetic_options import option_candles
from smc_engine.bars import ATR, iter_minute_bars
from smc_engine.event_study import r_bracket
from smc_engine.playbook import SMCEngine, Trigger
from smc_engine.synthetic import random_walk_minutes
from smc_engine.types import Bar

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RB_PATH = os.path.join(ROOT, "config", "rulebook_v1.json")


@pytest.fixture(scope="module")
def rb():
    cwd = os.getcwd()
    os.chdir(ROOT)                       # the rulebook points at config/event_days.csv
    yield Rulebook.load(RB_PATH)
    os.chdir(cwd)


def _bar(start, o, h, l, c, seq=0, tf=1):
    return Bar(tf, start, start + timedelta(minutes=tf), o, h, l, c, start.date(), seq)


# ================================================================== rulebook, accounts, reference data
def test_rulebook_hash_is_stable_and_variants_are_fenced(rb):
    assert rb.hash == Rulebook.load(RB_PATH).hash
    v = rb.variant(target_r=3.0)
    assert v.hash != rb.hash and v.core_values()["target_r"] == 3.0
    with pytest.raises(ValueError):
        rb.variant(target_r=2.5)                       # not a pre-registered value
    with pytest.raises(ValueError):
        rb.variant(entry_window="10:00")               # not a sensitivity parameter
    vs = rb.sensitivity_variants()
    assert len(vs) == 8                                # one at a time, not an 81-point grid
    for x in vs:
        assert sum(x.core_values()[k] != rb.core_values()[k] for k in rb.core_values()) == 1


def test_accounts_research_paper_and_no_live(rb):
    r, p = rb.algo_config("research"), rb.algo_config("paper")
    assert r.profile.capital == p.profile.capital == 200_000
    assert r.size_every_signal and not p.size_every_signal
    assert p.profile.risk_per_trade == 0.0025 and p.profile.daily_loss_limit == 0.005
    assert p.profile.max_premium_at_risk == 15_000 and p.emergency_loss_mult == 2.0
    assert r.require_contract_master and r.fill_model == "minute_conservative"
    assert not hasattr(r, "experiment_stop_rupees")
    assert not rb.live_enabled
    with pytest.raises(ValueError):
        rb.algo_config("live")
    s = rb.smc_config()
    assert s.setups_enabled == ("sweep_reclaim",) and s.setup_level_kinds == ("PDH", "PDL")
    assert s.retest_mode == "close_confirm" and s.atr_exclude_overnight_gap and s.atr_period == 14
    assert r.no_new_entries_after == time(11, 31) and r.square_off == time(15, 15)
    assert r.cancel_if_spot_beyond_r == 0.5 and r.cancel_if_stop_touched


def test_dated_reference_data_by_trade_date_and_expiry():
    assert lot_size_rule(date(2024, 4, 25), date(2024, 4, 25)) == 50
    assert lot_size_rule(date(2024, 4, 26), date(2024, 5, 30)) == 25     # every contract changed on 26 Apr 2024
    assert lot_size_rule(date(2024, 12, 20), date(2024, 12, 26)) == 25
    assert lot_size_rule(date(2024, 12, 20), date(2025, 1, 2)) == 75      # Nov 2024: newly listed contracts only
    assert lot_size_rule(date(2025, 1, 10), date(2025, 1, 30)) == 25      # last monthly on the old lot
    assert lot_size_rule(date(2025, 12, 20), date(2025, 12, 30)) == 75
    assert lot_size_rule(date(2025, 12, 29), date(2026, 1, 6)) == 65
    # NSE/FAOP/68685: effective 28 Aug 2025 end of day, so 29 Aug 2025 is the first trade date on Tuesday expiries
    assert expiry_weekday_on(date(2025, 8, 28)) == 3 and expiry_weekday_on(date(2025, 8, 29)) == 1
    assert cost_rates_on(date(2023, 3, 31)) == (0.0005, 0.00053)          # (STT on option sales, NSE charge)
    assert cost_rates_on(date(2023, 4, 1)) == (0.000625, 0.0005) == cost_rates_on(date(2024, 3, 31))
    assert cost_rates_on(date(2024, 4, 1)) == (0.000625, 0.000495) == cost_rates_on(date(2024, 9, 30))
    assert cost_rates_on(date(2024, 10, 1)) == (0.001, 0.0003503)
    assert cost_rates_on(date(2026, 3, 31))[0] == 0.001 and cost_rates_on(date(2026, 4, 1))[0] == 0.0015
    bad = unverified_in(date(2025, 9, 1), date(2026, 11, 30))
    assert all(not r.verified for r in bad)


def test_contract_master_from_bhavcopies_beats_weekday_rules(tmp_path):
    rows = []
    for td in (date(2025, 4, 7), date(2025, 4, 8), date(2025, 4, 9)):
        for e in (date(2025, 4, 9), date(2025, 4, 17)):           # Thursday 10 Apr holiday -> Wednesday expiry
            for k in (22900, 22950, 23000):
                for r in ("CE", "PE"):
                    rows.append(dict(TradDt=td, FinInstrmTp="IDO", TckrSymb="NIFTY", XpryDt=e, StrkPric=k,
                                     OptnTp=r, NewBrdLotQty=75))
        rows.append(dict(TradDt=td, FinInstrmTp="IDF", TckrSymb="NIFTY", XpryDt=date(2025, 4, 24), StrkPric=0,
                         OptnTp="XX", NewBrdLotQty=75))
        rows.append(dict(TradDt=td, FinInstrmTp="IDO", TckrSymb="BANKNIFTY", XpryDt=date(2025, 4, 24),
                         StrkPric=51000, OptnTp="CE", NewBrdLotQty=30))
    pd.DataFrame(rows).to_csv(tmp_path / "BhavCopy_NSE_FO_20250407.csv", index=False)
    cm = ContractMaster.from_path(str(tmp_path))
    assert cm.expiries(date(2025, 4, 7)) == [date(2025, 4, 9), date(2025, 4, 17)]
    assert cm.trade_expiry(date(2025, 4, 7)) == date(2025, 4, 9)
    assert cm.trade_expiry(date(2025, 4, 9)) == date(2025, 4, 17)         # never the expiring contract
    assert cm.atm_strike(date(2025, 4, 7), date(2025, 4, 9), 22941) == 22950
    assert cm.lot_size(date(2025, 4, 7), date(2025, 4, 9))[0] == 75
    assert any(m["listed"] == date(2025, 4, 9) for m in cm.rule_mismatches())
    old = pd.DataFrame(dict(TIMESTAMP=["07-APR-2025"] * 2, INSTRUMENT=["OPTIDX"] * 2, SYMBOL=["NIFTY"] * 2,
                            EXPIRY_DT=["09-Apr-2025"] * 2, STRIKE_PR=[23000, 23000], OPTION_TYP=["CE", "PE"]))
    f = normalise_contract_frame(old)
    assert len(f) == 2 and f.lot_size.isna().all()
    lot, src = ContractMaster(f, "old").lot_size(date(2025, 4, 7), date(2025, 4, 9))
    assert lot == 75 and "dated lot table" in src


# ================================================================== exact signal definitions
def test_atr_excludes_the_overnight_gap():
    d1, d2 = datetime(2026, 3, 2, 9, 15), datetime(2026, 3, 3, 9, 15)
    for gap_excluded, expect in ((False, 101.0), (True, 2.0)):
        a = ATR(1, exclude_gap=gap_excluded)
        a.update(_bar(d1, 100, 100.5, 99.5, 100))
        assert a.update(_bar(d2, 200, 201, 199, 200)) == pytest.approx(expect)


def test_swing_is_usable_only_after_its_right_hand_bars_close(rb):
    e = SMCEngine(rb.smc_config())
    t0 = datetime(2026, 3, 2, 10, 0)
    bars = [_bar(t0 + timedelta(minutes=i), h - 1, h, h - 2, h - 1, i) for i, h in enumerate([101, 102, 105, 103, 102])]
    for b in bars:
        e.swings[1].update(b)
    (sw,) = e.swings[1].highs
    assert sw.price == 105 and sw.confirmed_at == bars[4].end
    t = Trigger(1, "sweep_reclaim", 1, t0, t0 + timedelta(minutes=30), 95, 92.5, 100, 100.0, {}, 0)
    assert e._micro_level(t, bars[4].start) is None                    # the confirming bar cannot use it
    assert e._micro_level(t, bars[4].end)[0] == 105


def _retest_trigger(t0):
    return Trigger(7, "sweep_reclaim", 1, t0 - timedelta(minutes=5), t0 + timedelta(minutes=60), 91, 90.0, 100,
                   99.0, dict(setup="sweep_reclaim"), 0, phase="retest", fvg=(100.0, 98.0), fvg_seq=10,
                   choch_level=99.5)


@pytest.mark.parametrize("bar,kind,reason", [
    ((101, 101.5, 99.5, 101.0), "signal", None),                         # touches the gap, holds -> signal
    ((99, 99.5, 97.0, 97.5), "trigger_reset", "fvg_failed"),             # touches, closes through far edge
    ((99, 99.5, 89.0, 98.5), "trigger_cancelled", "stop_hit_before_entry"),
])
def test_fvg_retest_is_touch_and_hold_decided_at_the_close(rb, bar, kind, reason):
    e = SMCEngine(rb.smc_config())
    t0 = datetime(2026, 3, 2, 10, 0)
    evs, done = e._step(_retest_trigger(t0), _bar(t0, *bar, seq=11), 2.0)
    assert evs[0].kind == kind and evs[0].meta.get("reason") == reason
    if kind == "signal":
        m = evs[0].meta
        assert m["entry"] == 101.0 and m["risk"] == pytest.approx(11.0)  # spot reference = close of the retest bar
        assert evs[0].available_at == t0 + timedelta(minutes=1)


def test_no_touch_no_signal(rb):
    e = SMCEngine(rb.smc_config())
    t0 = datetime(2026, 3, 2, 10, 0)
    evs, done = e._step(_retest_trigger(t0), _bar(t0, 101, 103, 100.5, 102, seq=11), 2.0)
    assert not done and not any(x.kind == "signal" for x in evs)


def test_r_bracket_stop_first_and_gap_through_stop():
    H = np.array([[0, 103.0, 0, 0]]); L = np.array([[0, 97.0, 0, 0]]); C = np.array([[100.0, 100, 100, 100]])
    O = np.array([[100.0, 100, 100, 100]])
    assert r_bracket(H, L, C, 0, [100.0], [98.0], 1, 3, 1.5, O=O)[0] == -1.0          # both in one minute: stop
    H2 = np.array([[100, 100, 0, 0.0]]); L2 = np.array([[100, 95.0, 0, 0]]); O2 = np.array([[100, 96.0, 0, 0]])
    assert r_bracket(H2, L2, C, 0, [100.0], [98.0], 1, 3, 2.0, O=O2)[0] == pytest.approx(-2.0)  # opened at 96


# ================================================================== risk: planned vs maximum loss
def _contract_and_quote(spread=1.0, mid=150.0, now=datetime(2026, 3, 3, 10, 0)):
    c = OptionContract(date(2026, 3, 10), 25000, "CE")
    return c, Quote(c, mid - spread / 2, mid + spread / 2, now)


def test_full_revaluation_scales_spread_with_quantity_and_charges_iv_and_theta():
    cfg, cm = AlgoConfig(), CostModel()
    now = datetime(2026, 3, 3, 10, 0)
    c, q1 = _contract_and_quote(1.0)
    _, q3 = _contract_and_quote(3.0)
    a = {qty: option_risk(c, q1, 25000, 24970, now, qty, cfg, cm, time(15, 0)) for qty in (65, 130)}
    b = {qty: option_risk(c, q3, 25000, 24970, now, qty, cfg, cm, time(15, 0)) for qty in (65, 130)}
    for qty in (65, 130):     # 2 rupees more spread: paid at entry AND at exit, for every unit
        assert (b[qty].loss_per_unit - a[qty].loss_per_unit) == pytest.approx(2.0, abs=0.06)
    assert (b[130].planned_loss - a[130].planned_loss) == pytest.approx(2 * (b[65].planned_loss - a[65].planned_loss), rel=0.05)
    assert a[65].max_loss > a[65].entry_px * 65 > a[65].planned_loss
    cfg0 = AlgoConfig(iv_shock_vol_pts=0.0, stop_horizon_min=0.0)
    z = option_risk(c, q1, 25000, 24970, now, 65, cfg0, cm, time(15, 0))
    assert z.planned_loss < a[65].planned_loss                     # IV shock + an hour of theta cost money
    flat = option_risk(c, q1, 25000, 25000, now, 65, cfg0, cm, time(15, 0))
    assert flat.loss_per_unit == pytest.approx(1.0 + 4 * 0.05, abs=0.06)  # zero move: spread + buffer/slip ticks


def _engine(rb, account="research", **ov):
    cfg = rb.algo_config(account, **ov)
    df = random_walk_minutes(2, seed=1, start_date=date(2026, 3, 2))
    eng = build_engine(cfg, [], rulebook=rb, contracts=rehearsal_contracts(df, cfg))
    bars = list(iter_minute_bars(df))
    for b in bars[:31]:
        eng.on_spot_bar(b)
    return eng, bars[30:]          # rest[0] is the bar the engine just processed


def _intent(bar, stop_pts=20):
    return TradeIntent("sweep_reclaim_v1", "long_premium", 1, [LegSpec("CE", 0, +1)],
                       ExitPlan("spot", spot_stop=bar.close - stop_pts, spot_target=bar.close + 2 * stop_pts,
                                time_exit=time(15, 0)),
                       bar.end, bar.close, "sweep_reclaim", {"tags": {}, "spot_ref": bar.close})


def _ctx(eng, b):
    return Context(b.end, b, eng.state, "x", {}, 1, b.session)


def test_research_takes_every_signal_and_flags_the_paper_budget(rb):
    eng, rest = _engine(rb, "research", fill_model="decision")
    b = rest[0]
    eng._handle_intent(_intent(b, 20), _ctx(eng, b))
    (t,) = eng.portfolio.trades.values()
    s = t.intent.meta["_sizing"]
    assert t.lots == 1 and s["within_budget"] is False and s["planned_loss_lot"] > 500
    assert t.max_loss > t.planned_risk > 0
    peng, prest = _engine(rb, "paper", fill_model="decision")
    pb = prest[0]
    peng._handle_intent(_intent(pb, 20), _ctx(peng, pb))
    assert peng.rejections[("sweep_reclaim_v1", "too_risky_for_budget")] == 1


def test_no_contract_master_means_no_trade(rb):
    cfg = rb.algo_config("research")
    eng = build_engine(cfg, [], rulebook=rb)                       # synthetic quotes, no master given
    bars = list(iter_minute_bars(random_walk_minutes(1, seed=1, start_date=date(2026, 3, 2))))
    for b in bars[:31]:
        eng.on_spot_bar(b)
    eng._handle_intent(_intent(bars[30]), _ctx(eng, bars[30]))
    assert eng.rejections[("sweep_reclaim_v1", "no_listed_contract")] == 1


def test_emergency_loss_flattens_and_halts(rb):
    eng, rest = _engine(rb, "research", fill_model="decision")
    b = rest[0]
    eng._handle_intent(_intent(b), _ctx(eng, b))
    eng.bus.dispatch()
    (t,) = eng.portfolio.trades.values()
    assert t.status == "open"
    t.planned_risk = 1.0                         # the plan said Rs 1; the spread alone loses more
    eng.check_emergency()
    assert eng.risk.halted.startswith("emergency_loss") and eng.emergencies
    assert t.status in ("pending_exit", "closed")


@pytest.mark.parametrize("spot_move,reason", [(5.1, "missed:spot_beyond_0.5R"), (-10.0, "missed:stop_touched_before_fill")])
def test_pending_entry_cancelled_at_half_R_or_stop_touch(rb, spot_move, reason):
    eng, rest = _engine(rb, fill_model="touch")
    b = rest[0]
    eng.broker.modify = lambda oid, px: None
    eng._handle_intent(_intent(b, 10), _ctx(eng, b))
    (t,) = eng.portfolio.trades.values()
    assert t.status == "pending_entry"
    eng.check_pending_entries(b.close + spot_move - 0.01 * (spot_move < 0))
    assert t.status == "cancelled" and t.exit_reason == reason


def test_minute_conservative_fill_is_the_worse_of_decision_and_next_open():
    c = OptionContract(date(2026, 3, 10), 25000, "CE")
    now = datetime(2026, 3, 3, 10, 0)

    class FQ:
        open_mid = 96.0

        def quote(self, k):
            return Quote(k, 99.0, 101.0, now)                         # decision mid 100

        def bar_extremes(self, k, bar):
            m = self.open_mid
            return dict(open=Quote(k, m - 1, m + 1, now), min_ask=m + 1, max_bid=m - 1)

    fills = []
    for open_mid, expect in ((96.0, 101.0), (104.0, 105.0)):
        fq = FQ()
        fq.open_mid = open_mid
        br = PaperBroker(fq, 0.05, "minute_conservative")
        br.set_fill_handler(lambda oid, q, px, ts: fills.append(px))
        o = Order(1, 1, 0, c, 1, 65, "entry", False, limit=100.0)
        n = len(fills)
        br.place(o)
        assert len(fills) == n                                     # nothing fills in the decision minute
        br.on_bar(_bar(now, 25000, 25001, 24999, 25000))
        assert fills[-1] == expect


def test_historical_quotes_granularity_and_listing(rb, tmp_path):
    cfg = rb.algo_config()
    spot = random_walk_minutes(30, seed=4, start_date=date(2025, 3, 3))
    opt = option_candles(spot, cfg, strikes_each_side=4)
    for e, g in opt.groupby("expiry"):
        g.to_csv(tmp_path / f"NIFTY_{e:%Y-%m-%d}.csv", index=False)
    q1 = HistoricalOptionQuotes(cfg, opt)
    q2 = HistoricalOptionQuotes.from_path(cfg, str(tmp_path))
    assert q2._files and not q2._by_day
    for b in list(iter_minute_bars(spot))[:400:37]:
        q1.update(b), q2.update(b)
        for c in q1.contracts():
            a, z = q1.quote(c), q2.quote(c)
            assert (a.bid, a.ask) == (z.bid, z.ask)
    assert q2.granularity_sec == 60.0
    listing = q2.contract_listing()
    d = spot.ts.dt.date.iloc[0]
    assert listing.nearest_expiry(d) == min(e for e in opt.expiry.unique() if e >= d)


def test_stale_option_quote_blocks_entry(rb):
    cfg = rb.algo_config()
    spot = random_walk_minutes(2, seed=4, start_date=date(2026, 3, 2))
    opt = option_candles(spot, cfg, strikes_each_side=4)
    bars = list(iter_minute_bars(spot))
    last = bars[100].start
    stale = opt[opt.ts < last - timedelta(minutes=2)]               # option stopped trading 2 min ago
    eng = build_engine(cfg, [], quotes=HistoricalOptionQuotes(cfg, stale), rulebook=rb,
                       contracts=ContractMaster.from_option_frame(opt))
    for b in bars[:101]:
        eng.on_spot_bar(b)
    b = bars[100]
    eng._handle_intent(_intent(b), _ctx(eng, b))
    assert eng.rejections[("sweep_reclaim_v1", "stale_quote")] == 1


def test_replay_only_takes_rulebook_trades(rb):
    cfg = rb.algo_config("research")
    df = random_walk_minutes(400, seed=4, start_date=date(2025, 3, 3))
    eng = build_engine(cfg, ["sweep_reclaim_v1"], rulebook=rb, contracts=rehearsal_contracts(df, cfg))
    eng.run_replay(df)
    tr = trades_frame(eng)
    assert len(tr) >= 3 and set(tr.reason) == {"sweep_reclaim"} and (tr.lots == 1).all()
    for t in eng.portfolio.trades.values():
        if t.opened_at:
            assert time(9, 31) <= t.opened_at.time() <= time(11, 32)
            assert t.exit_reason in ("stop", "target", "time_exit", "square_off", "emergency_loss")
            assert t.legs[0].contract.expiry != t.opened_at.date(), "buyers never use the expiring weekly"
            assert t.planned_risk > 0 and t.max_loss > t.planned_risk
    assert tr.groupby("session").size().max() <= 2


# ================================================================== data guards, windows, benchmark
def test_futures_file_is_refused_as_the_signal_series(rb, tmp_path):
    df = random_walk_minutes(3, seed=1)
    raw = pd.DataFrame(dict(datetime=df.ts, open=df.open, high=df.high, low=df.low, close=df.close, volume=150))
    path = tmp_path / "nifty_1m.csv"
    raw.to_csv(path, index=False)
    assert futures_signs(raw, str(path))
    args = SimpleNamespace(synthetic=0, spot=str(path), options=None, futures_proxy=False, timestamp_is_end=False,
                           seed=7, contracts=None, windows=None, out=str(tmp_path))
    with pytest.raises(SystemExit, match="FUTURES"):
        Data(args, rb)
    args.futures_proxy = True
    assert "FUTURES PROXY" in Data(args, rb).header
    assert not futures_signs(raw.drop(columns="volume"), str(tmp_path / "nifty_spot.csv"))


def test_windows_come_from_available_data_and_freeze(rb, tmp_path):
    long = compute_windows(random_walk_minutes(500, seed=1), None, rb)
    w = long["windows"]
    assert w["test"] is not None and w["train"][1] < w["validation"][0] < w["test"][0]
    short = compute_windows(random_walk_minutes(250, seed=1), None, rb)
    assert short["windows"]["test"] is None and "paper" in short["note"]
    args = SimpleNamespace(synthetic=300, seed=3, spot=None, options=None, futures_proxy=False, contracts=None,
                           windows=None, out=str(tmp_path), timestamp_is_end=False)
    data = Data(args, rb)
    check_windows_frozen(str(tmp_path), data)
    with open(data.windows_file(), "a") as f:
        f.write(" ")
    with pytest.raises(SystemExit, match="changed"):
        check_windows_frozen(str(tmp_path), data)


def test_stage1_matched_random_benchmark(rb, tmp_path):
    args = SimpleNamespace(synthetic=500, seed=11, spot=None, options=None, futures_proxy=False, contracts=None,
                           windows=None, out=str(tmp_path), timestamp_is_end=False)
    data = Data(args, rb)
    check_windows_frozen(str(tmp_path), data)
    r = stage1(data, str(tmp_path))
    sig = pd.read_csv(tmp_path / "stage1_signals.csv")
    assert len(sig) == r["signals"] > 0 and sig.B1.notna().all()
    assert 0 < r["p_vs_random"] <= 1
    assert r["gate1"].startswith("INCONCLUSIVE")                 # far below 100 trades: no verdict either way
    assert -0.6 < r["B1_rep_mean"] < 0.6                         # random entries on a random walk: no edge


# ================================================================== gates and the one test run
def test_gate2_classification_includes_sample_size(rb):
    ok = dict(spread_x2=0.2, plus_1_tick=0.2, missed_20pct=0.2, costs_plus_25pct=0.2)
    good = dict(mean=0.3, lo=0.1, hi=0.5)
    assert classify(rb, good, ok, 0.7, 0.2, [])[0] == "PROMISING FOR PAPER"
    assert classify(rb, good, ok, 0.7, 0.2, ["only 20 completed trades (minimum 50)"])[0] == "INCONCLUSIVE"
    assert classify(rb, dict(mean=-0.1, lo=-0.3, hi=0.1), ok, 0.7, 0.2, [])[0] == "FAIL"
    assert classify(rb, good, {**ok, "spread_x2": -0.1}, 0.7, 0.2, [])[0] == "FAIL"
    assert classify(rb, dict(mean=0.3, lo=-0.1, hi=0.7), ok, 0.7, 0.2, [])[0] == "INCONCLUSIVE"
    assert classify(rb, good, ok, 0.4, 0.2, [])[0] == "INCONCLUSIVE"


def test_test_window_refuses_unverified_reference_and_runs_only_once(rb, tmp_path, monkeypatch):
    """v1 on real data obeys the same `test` command as v2 (the whole command: tests/test_test_command.py)."""
    from algo import research
    from smc_engine import locked_window
    monkeypatch.setattr(research, "TEST_LOCKS", str(tmp_path / "locks"))
    monkeypatch.setattr(locked_window, "FIRST", date(2025, 7, 1))
    monkeypatch.setattr(locked_window, "LAST", date(2026, 11, 30))
    dates = dict(test=(date(2025, 7, 1), date(2026, 11, 30)))
    split = dict(train=locked_window.TRAIN, validation=locked_window.VALIDATION, test=dates["test"])
    (tmp_path / "w.json").write_text(json.dumps(dict(windows={k: [str(x) for x in v] for k, v in split.items()})))
    d = SimpleNamespace(rb=rb, spot_sha="x", windows_file=lambda: str(tmp_path / "w.json"), options_path=None, window_dates=lambda n: dates.get(n, (date(2024, 1, 1), date(2025, 6, 30))),
                        args=SimpleNamespace(synthetic=0, windows=None, futures_proxy=False, options="opt"))
    with pytest.raises(SystemExit, match="has not been used(.|\n)*not verified"):
        run_test_window(d, str(tmp_path), confirm=True)
    assert not (tmp_path / "locks").exists()                        # a refusal costs nothing
    (tmp_path / "locks").mkdir()
    (tmp_path / "locks" / f"test_{rb.hash}.lock").write_text("run at earlier")      # a lock in v1's old format counts too
    with pytest.raises(SystemExit, match="already run"):
        run_test_window(d, str(tmp_path), confirm=True)


def test_stationary_bootstrap_and_ci_coverage():
    rng = np.random.default_rng(1)
    idx = next(stationary_bootstrap(50, 10, 5, rng))
    assert idx.shape == (10, 50) and idx.min() >= 0 and idx.max() < 50
    hits = 0
    for s in range(30):
        x = np.random.default_rng(s).normal(0.0, 1.0, 200)
        ci = mean_ci(x, np.ones(200), n_boot=1000, mean_block=1, seed=s)
        hits += ci["lo"] <= 0.0 <= ci["hi"]
    assert hits >= 25                                   # ~95% nominal coverage


# ================================================================== orders, audit, recorder, live shell
def test_client_ids_unique_and_never_sent_twice(rb):
    eng, rest = _engine(rb, fill_model="touch")
    sent = []
    orig = eng.broker.place
    eng.broker.place = lambda o: (sent.append(o.client_id), orig(o))
    b = rest[0]
    eng._handle_intent(_intent(b), _ctx(eng, b))
    (o,) = eng.oms.orders.values()
    eng.oms._place(o)                                   # a duplicate send is swallowed
    assert sent == [o.client_id] and o.client_id.startswith("NA")


def test_live_timing_reprices_every_2s_and_times_out_at_15s(rb):
    eng, rest = _engine(rb, fill_model="touch")
    eng.oms.time_based = True
    b = rest[0]
    eng.oms._wall = 1000.0
    eng.oms.step(b.end, 1000.0)
    eng.broker.modify = lambda oid, px: None            # quotes never reach our limit
    eng._handle_intent(_intent(b), _ctx(eng, b))
    (o,) = eng.oms.orders.values()
    reprices = []
    for s in range(1, 17):
        before = o.last_reprice
        eng.on_timer(b.end, 1000.0 + s)
        if o.last_reprice != before:
            reprices.append(s)
    (t,) = eng.portfolio.trades.values()
    assert reprices[:3] == [2, 4, 6]
    assert t.status == "cancelled" and t.exit_reason == "missed:entry_timeout"


def test_repeated_exit_failures_fire_the_kill_switch(rb):
    eng, rest = _engine(rb, fill_model="decision")
    b = rest[0]
    eng._handle_intent(_intent(b), _ctx(eng, b))
    (t,) = eng.portfolio.trades.values()
    eng.broker.fill_at_spot = lambda o, lvl, slip: eng.broker._reject(o, "exchange_down")
    eng.broker.place = lambda o: eng.broker._reject(o, "exchange_down")
    eng.close_trade(t, "stop", spot_level=b.close - 20)
    for x in rest[1:6]:
        eng.process_exit_retries()
    assert eng.risk.halted and "exit_failed" in eng.risk.halted


def test_audit_log_is_hash_chained_and_detects_edits(tmp_path):
    bus = EventBus()
    log = AuditLog(bus, str(tmp_path))
    ts = datetime(2026, 12, 1, 10, 0)
    bus.publish(SignalEvent(ts, "sweep_reclaim_v1", "long_premium", 1, "sweep_reclaim", dict(spot_ref=25000.0)))
    bus.publish(RiskEvent(ts, "intent_accepted", json.dumps(dict(lots=1)), "sweep_reclaim_v1"))
    bus.publish(RiskEvent(ts, "kill_switch", "manual", severity="critical"))
    bus.dispatch()
    log.close()
    path = tmp_path / "2026-12-01.jsonl"
    assert verify(str(path))[0]
    lines = path.read_text().splitlines()
    lines[1] = lines[1].replace("intent_accepted", "intent_rejected")
    path.write_text("\n".join(lines) + "\n")
    ok, msg = verify(str(path))
    assert not ok and "line 2" in msg


def test_recorder_roundtrip_and_sub_minute_replay(rb, tmp_path):
    day = date(2026, 3, 3)
    rec = QuoteRecorder(str(tmp_path))
    c = OptionContract(date(2026, 3, 10), 25000, "CE")
    t0 = datetime(2026, 3, 3, 9, 15)
    for s in range(0, 600, 5):
        ts = t0 + timedelta(seconds=s)
        rec.on_spot(ts, 25000 + (s % 60) / 10)
        rec.on_quote(Quote(c, 150.0, 151.0, ts))
    rec.close()
    sp, qf = load_recorded(str(tmp_path), day)
    rq = RecordedQuotes(qf)
    rq.set_time(t0 + timedelta(seconds=7))
    assert rq.quote(c).ts == t0 + timedelta(seconds=5)
    rq.set_time(t0 + timedelta(seconds=700))
    assert rq.quote(c) is None                                     # older than 15 s = missing
    cfg = rb.algo_config("paper")
    eng = build_engine(cfg, [], quotes=rq, rulebook=rb, contracts=rq.contract_listing())
    replay_recorded(eng, sp, rq)
    assert eng.oms.time_based and eng.session == day and eng.state.bars


def test_live_runner_refuses_real_broker(rb):
    eng, _ = _engine(rb)
    eng.broker.name = "zerodha"
    with pytest.raises(RuntimeError, match="disabled"):
        LiveRunner(eng, iter(()))


def test_feed_failure_with_open_position_flattens_and_halts(rb):
    eng, rest = _engine(rb, "paper", fill_model="decision")
    eng.cfg.profile = eng.risk.p = rb.algo_config("research").profile
    eng.cfg.size_every_signal = True
    b = rest[0]
    eng._handle_intent(_intent(b), _ctx(eng, b))
    eng.bus.dispatch()
    assert eng.portfolio.open_trades()

    async def feed():
        yield ("spot", b.end, b.close)
        raise ConnectionError("websocket closed")

    runner = LiveRunner(eng, feed(), clock=lambda: b.end, kill_file="")
    asyncio.run(asyncio.wait_for(runner.run(), timeout=10))
    assert eng.risk.halted.startswith("feed_failure") and not any(t.status == "open" for t in eng.portfolio.trades.values())


def test_periodic_reconcile_halts_after_two_mismatches(rb):
    eng, _ = _engine(rb)
    runner = LiveRunner(eng, iter(()), kill_file="")
    eng.broker.positions = lambda: {OptionContract(date(2026, 3, 10), 25000, "CE"): 65}
    assert not runner.reconcile(required_misses=2) and not eng.risk.halted
    assert not runner.reconcile(required_misses=2) and eng.risk.halted == "reconcile_mismatch"


def test_manual_kill_file_flattens_and_halts(rb, tmp_path):
    eng, rest = _engine(rb, fill_model="decision")
    b = rest[0]
    eng._handle_intent(_intent(b), _ctx(eng, b))
    kill = tmp_path / "KILL"
    kill.write_text("stop")

    async def feed():
        await asyncio.sleep(1.3)
        yield ("spot", b.end, b.close)

    runner = LiveRunner(eng, feed(), clock=lambda: b.end, kill_file=str(kill))
    asyncio.run(asyncio.wait_for(runner.run(), timeout=10))
    assert eng.risk.permanent_halt == "manual_kill" and not eng.portfolio.active()


def test_holiday_calendar_feeds_the_config_and_qa_lists_missing_weekdays(rb, tmp_path):
    from algo.dataqa import quality_report
    hol = tmp_path / "hol.csv"
    hol.write_text("date,holiday\n# comment\n2026-01-26,Republic Day\n")
    raw = json.loads(json.dumps(rb.raw))
    raw["no_trade"]["holiday_calendar"] = str(hol)
    cfg = Rulebook(raw, rb.path).algo_config("paper")
    assert cfg.holidays == (date(2026, 1, 26),)
    shipped = rb.algo_config("paper").holidays               # the shipped NSE calendar
    assert date(2026, 1, 26) in shipped and all(d.weekday() < 5 for d in shipped)
    df = random_walk_minutes(6, seed=1, start_date=date(2026, 1, 21))
    df = df[df.ts.dt.date != date(2026, 1, 26)]               # drop a Monday from the data
    rep = quality_report(None, df)
    assert "2026-01-26" in rep["weekdays_without_data"]


def test_forward_paper_period_uses_research_sizing_with_live_fills(rb):
    cfg = rb.algo_config("research", live=True)
    assert cfg.size_every_signal and cfg.fill_model == "touch"
    assert rb.algo_config("research").fill_model == "minute_conservative"
    assert not rb.algo_config("paper").size_every_signal


def test_special_session_sets_no_levels(rb):
    """A short (special) session must not become the 'previous day': PDH/PDL come from the last regular one."""
    from smc_engine.liquidity import LiquidityMap
    from smc_engine.bars import iter_minute_bars
    cfg = rb.smc_config()
    assert cfg.min_regular_session_bars == 300
    df = random_walk_minutes(3, seed=4, start_date=date(2026, 3, 2))
    d = df.ts.dt.date
    days = sorted(d.unique())
    short = df[d == days[1]].iloc[:60].copy()                 # a 60-minute special session
    short[["open", "high", "low", "close"]] += 500.0           # far away: its levels would be obvious
    df2 = pd.concat([df[d == days[0]], short, df[d == days[2]]]).reset_index(drop=True)
    liq = LiquidityMap(cfg)
    seen = {}
    for b in iter_minute_bars(df2):
        liq.on_minute(b)
        if b.session not in seen:
            seen[b.session] = {lv.kind: lv.price for lv in liq.levels if lv.kind in ("PDH", "PDL")}
    day0 = df[d == days[0]]
    assert seen[days[2]]["PDH"] == pytest.approx(day0.high.max())
    assert seen[days[2]]["PDL"] == pytest.approx(day0.low.min())


def test_one_deadline_covers_the_whole_signal(rb):
    """Rulebook v1 r3: CHOCH, FVG and the retest close must all come within 30 minutes of the 5M setup close."""
    from smc_engine.playbook import SMCEngine
    df = random_walk_minutes(260, seed=11, start_date=date(2025, 1, 6))
    ev = SMCEngine(rb.smc_config()).run(df)
    armed = {e.meta["trigger_id"]: e.available_at for e in ev if e.kind == "setup_confirmed"}
    sig = [e for e in ev if e.kind == "signal"]
    assert sig, "the synthetic sample should produce signals"
    for e in sig:
        assert e.available_at - armed[e.meta["trigger_id"]] <= timedelta(minutes=30)


def test_stage1_reports_the_sweep_reclaim_alone_benchmark(tmp_path):
    import argparse
    from algo.research import Data, stage1
    rb = Rulebook.load()
    ns = argparse.Namespace(spot=None, synthetic=300, options=None, contracts=None, seed=7, futures_proxy=False,
                            timestamp_is_end=False, windows=None, out=str(tmp_path))
    data = Data(ns, rb)
    check_windows_frozen(str(tmp_path), data)
    res = stage1(data, str(tmp_path), "train+validation", rb, write=True)
    assert res["B3_setup_only"]["n"] >= res["signals"]
    assert "B4_orb" in res
    assert "B3 sweep-reclaim alone" in open(tmp_path / "stage1_report.md").read()


def test_rehearsal_lock_cannot_freeze_the_real_split(rb, tmp_path):
    """A synthetic rehearsal and the real run share a rulebook hash; each windows file gets its own lock."""
    from algo import research as R
    class D:  # minimal stand-in for research.Data
        def __init__(self, path): self._p, self.rb, self.args = path, rb, type("A", (), {"synthetic": None})()
        def windows_file(self): return self._p
    a, b = tmp_path / "windows_synthetic_900_7.json", tmp_path / "windows_v1.json"
    a.write_text('{"windows": "rehearsal"}'); b.write_text('{"windows": "real"}')
    R.check_windows_frozen(str(tmp_path / "out"), D(str(a)))
    R.check_windows_frozen(str(tmp_path / "out"), D(str(b)))        # must not raise
    b.write_text('{"windows": "edited"}')
    with pytest.raises(SystemExit):
        R.check_windows_frozen(str(tmp_path / "out"), D(str(b)))
