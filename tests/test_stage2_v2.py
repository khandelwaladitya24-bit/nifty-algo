"""Rulebook v2 in Stage 2 and the paper engine: the same trades as Stage 1, on synthetic data only."""
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pandas as pd
import pytest

from algo import research
from algo.contracts import ContractMaster
from algo.events import RiskEvent
from algo.hist_quotes import HistoricalOptionQuotes
from algo.quotes import QuoteSource, SimQuoteSource
from algo.recorder import replay_recorded
from algo.research import PriceGrid, no_trade_days, one_position, spot_signals, stage1_filters
from algo.rulebook import Rulebook
from algo.run import build_engine
from algo.run import main as run_main
from algo.strategies import build
from algo.synthetic_options import option_candles
from smc_engine.playbook import SMCEngine
from smc_engine.synthetic import random_walk_minutes

RB1 = Rulebook.load("config/rulebook_v1.json")
RB2 = Rulebook.load("config/rulebook_v2.json")


def stage1_trades(df, rb=RB2):
    grid = PriceGrid(df, replace(rb.smc_config(), square_off=time(15, 0)))
    raw = spot_signals(rb, df, grid, SMCEngine(rb.smc_config()).run(df)).dropna(subset=["R"])
    return raw, stage1_filters(raw, rb.raw["stage1"], no_trade_days(rb), grid, 2.0)


def engine_on(df, account="research", hist=False, rb=RB2):
    cfg = rb.algo_config(account)
    d = df.ts.dt.date
    q = HistoricalOptionQuotes(cfg, option_candles(df, cfg)) if hist else None
    cm = None if hist else ContractMaster.from_rules(d.min(), d.max(), ())
    eng = build_engine(cfg, [rb.raw["strategy"]], quotes=q, rulebook=rb, contracts=cm)
    eng.run_replay(df)
    return eng


def keys_s1(s):
    return sorted((t.time, t.direction, round(t.entry, 2), round(t.stop, 2)) for t in s.itertuples())


def keys_eng(eng):
    return sorted((t.created_at, t.direction, round(t.entry_spot_ref, 2), round(t.intent.exit.spot_stop, 2))
                  for t in eng.portfolio.trades.values())


def day(d: date, bars5: list[tuple], start_px: float) -> pd.DataFrame:
    """One 375-minute session from 5M bars (o, h, l, c); quiet at the last close afterwards."""
    rows, t, px = [], datetime.combine(d, time(9, 15)), start_px
    for i in range(75):
        o, h, l, c = bars5[i] if i < len(bars5) else (px, px + 0.5, px - 0.5, px)
        path = [(o, max(o, h), min(o, c), h), (h, h, l, l), (l, max(l, c), l, c), (c, c, c, c), (c, c, c, c)]
        for k, (a, hi, lo, z) in enumerate(path):
            rows.append((t + timedelta(minutes=5 * i + k), a, max(a, hi, z), min(a, lo, z), z))
        px = c
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close"]).assign(ts=lambda x: pd.to_datetime(x.ts))


QUIET = (25050.0, 25052.0, 25048.0, 25050.0)


@pytest.mark.parametrize("seed,hist", [(7, False), (3, False), (7, True)])
def test_engine_takes_exactly_the_stage1_trades(seed, hist):
    df = random_walk_minutes(60 if hist else 200, seed=seed, start_date=date(2025, 1, 6))
    if not hist:                                # rule-derived contracts: no contract on an NSE holiday
        df = df[~df.ts.dt.date.isin(set(RB2.algo_config().holidays))].reset_index(drop=True)
    raw, s1 = stage1_trades(df)
    eng = engine_on(df, hist=hist)
    assert len(s1) > 25 and keys_eng(eng) == keys_s1(s1)
    for t in eng.portfolio.trades.values():     # decided at the setup close, filled in the next minute
        assert t.opened_at - t.created_at == timedelta(minutes=1) and t.created_at.minute % 5 == 0


def test_bar_with_setups_both_ways_gives_no_trade_in_the_engine():
    # opens 25,050: 25,000 is a level below, 25,100 a level above; the 10:00-10:05 bar sweeps and reclaims both
    df = day(date(2025, 1, 7), [QUIET] * 9 + [(25050.0, 25104.0, 24996.0, 25050.0)], 25050.0)
    raw, s1 = stage1_trades(df)
    assert set(raw.direction) == {1, -1} and raw.k.nunique() == 1 and s1.empty
    eng = engine_on(df)
    assert not eng.portfolio.trades
    assert eng.strategies[0].funnel["signal_skipped:both_directions"] == 1


def test_setup_in_the_exit_minute_is_skipped_by_stage1_and_the_engine():
    # long at 10:05 (stop 24,993.5); the 10:14 minute stops it out and the 10:10-10:15 bar sweeps 24,900
    df = day(date(2025, 1, 7), [QUIET] * 9 + [(25050, 25050, 24996, 25030), (25030, 25032, 25005, 25008)], 25050.0)
    i = df.index[df.ts == pd.Timestamp("2025-01-07 10:10")][0]
    cols = ["open", "high", "low", "close"]
    for j, p in enumerate([(25008, 25008, 24999, 24999), (24999, 25001, 24998, 25000), (25000, 25001, 24997, 24998),
                           (24998, 24999, 24997, 24998), (24998, 24998, 24885, 24935)]):
        df.loc[i + j, cols] = p
    df.loc[i + 5:, cols] = (24935.0, 24936.0, 24934.0, 24935.0)
    raw, s1 = stage1_trades(df)
    eng = engine_on(df)
    assert len(raw) == 2 and [t.strftime("%H:%M") for t in s1.time] == ["10:05"]
    assert keys_eng(eng) == keys_s1(s1) and eng.rejections[("sweep_reclaim_v2", "exit_in_this_minute")] == 1


def test_a_stop_touched_in_the_last_minute_counts_before_the_time_stop():
    df = day(date(2025, 1, 7), [QUIET] * 56 + [(25050, 25050, 24996, 25030)], 25050.0)
    df.loc[df.ts == pd.Timestamp("2025-01-07 14:59"), ["open", "high", "low", "close"]] = (25030, 25031, 24990, 25029)
    raw, s1 = stage1_trades(df)
    assert s1.R.tolist() == [-1.0]
    assert [t.exit_reason for t in engine_on(df).portfolio.trades.values()] == ["stop"]


def test_research_account_takes_every_signal_and_paper_keeps_its_cap():
    r, p, r1 = RB2.profile("research"), RB2.profile("paper"), RB1.profile("research")
    assert r.max_trades_per_day is None and r.paper_trades_per_day == 2
    assert p.max_trades_per_day == 2 and r1.max_trades_per_day == 2             # v1 exactly as tagged
    df = random_walk_minutes(200, seed=7, start_date=date(2021, 6, 1))
    eng = engine_on(df)
    per_day = Counter(t.session for t in eng.portfolio.trades.values())
    busy = [d for d, n in per_day.items() if n > 2]
    assert busy and ("sweep_reclaim_v2", "max_trades_per_day") not in eng.rejections
    third = [t for t in eng.portfolio.trades.values() if t.session == busy[0]][2]
    assert third.intent.meta["_sizing"]["within_budget"] is False


def test_strategy_and_rulebook_cannot_be_mixed(tmp_path, capsys):
    assert build(["sweep_reclaim_v2"])[0].engine.cfg.sweep_entry == "5m_close"
    assert build(["sweep_reclaim_v1"])[0].engine.cfg.sweep_entry == "1m_retest"
    with pytest.raises(SystemExit, match="does not belong"):
        run_main(["--synthetic", "5", "--strategies", "sweep_reclaim_v2", "--out", str(tmp_path)])
    run_main(["--synthetic", "30", "--rulebook", "config/rulebook_v2.json", "--out", str(tmp_path)])
    assert "sweep_reclaim_v2" in capsys.readouterr().out


def test_v2_reports_carry_v2_labels_and_its_own_alpha(tmp_path):
    base = ["--synthetic", "60", "--rulebook", "config/rulebook_v2.json", "--out", str(tmp_path)]
    for c in ("stage2", "stability", "sensitivity"):
        research.main([c] + base)
    txt = {n: (tmp_path / f"{n}_report.md").read_text() for n in ("stage2_validation", "stability", "sensitivity")}
    assert "97.5% interval" in txt["stage2_validation"] and "95%" not in txt["stage2_validation"]
    assert "Frozen v2" in txt["stability"] and "v2 (base)" in txt["sensitivity"]
    assert not any("v1" in t for t in txt.values())


def test_spot_stability_uses_the_stage1_trades(tmp_path, monkeypatch):
    df = random_walk_minutes(120, seed=7, start_date=date(2021, 6, 1))

    class D:
        rb, options_path, header, spot_sha = RB2, None, "synthetic", "x"
        args = type("A", (), dict(synthetic=0))()

        def window_dates(self, name):
            return df.ts.dt.date.min(), df.ts.dt.date.max()

        def window(self, name):
            return df
    res = research.stability(D(), str(tmp_path))
    raw, s1 = stage1_trades(df)
    assert res["metric"] == "mean spot R" and len(s1) < len(raw)
    assert pd.read_csv(tmp_path / "stability_blocks.csv").n.sum() == len(s1)


class StreamedQuotes(QuoteSource):
    """What a live cache looks like to the broker: a latest quote, no modelled price for a spot level."""

    def __init__(self, cfg, ticks):
        self.sim, self.ticks, self.i, self.now = SimQuoteSource(cfg), ticks, -1, None

    def set_time(self, t):
        self.now = t
        while self.i + 1 < len(self.ticks) and self.ticks[self.i + 1][0] <= t:
            self.i += 1
            ts, px = self.ticks[self.i]
            if self.sim.session != ts.date():
                self.sim.session, self.sim.day_open = ts.date(), px
            self.sim.spot = px

    def update(self, bar, vix=None):
        self.now = max(self.now, bar.end)

    def quote(self, c):
        return self.sim.quote_at(c, self.sim.spot, self.now)


def test_live_path_exits_do_not_fail_first():
    cfg = RB2.algo_config("research", live=True)
    df = random_walk_minutes(14, seed=5, start_date=date(2025, 1, 6))
    ticks = [(r.ts.to_pydatetime() + timedelta(seconds=s), px) for r in df.itertuples()
             for s, px in ((1, r.open), (20, r.high), (40, r.low), (58, r.close))]
    q = StreamedQuotes(cfg, ticks)
    eng = build_engine(cfg, ["sweep_reclaim_v2"], quotes=q, rulebook=RB2,
                       contracts=ContractMaster.from_rules(date(2025, 1, 6), date(2025, 1, 31), ()))
    bad = []
    eng.bus.subscribe(RiskEvent, lambda e: bad.append(e) if e.kind == "exit_failed" else None)
    replay_recorded(eng, pd.DataFrame(ticks, columns=["ts", "price"]), q)
    done = [t for t in eng.portfolio.trades.values() if t.status == "closed"]
    assert len(done) >= 3 and not bad
    assert {t.exit_reason for t in done} <= {"stop", "target", "time_exit"}
