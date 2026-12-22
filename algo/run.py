"""Command line: replay the engine over 1-minute NIFTY data.

  python -m algo.run --synthetic 120 --out out_research            # the rulebook's strategy (default v1), research account
  python -m algo.run --synthetic 120 --rulebook config/rulebook_v2.json --out out_v2
  python -m algo.run --data nifty_1m.csv --options OPT_DIR --account paper --out out_paper   # paper limits enforced
  python -m algo.run --data nifty_1m.csv --profile research --strategies smc_buyer,orb_buyer \
         --set single_lot_exit="'breakeven_and_trail'"

Replays only: this command never talks to a broker. Live trading is disabled by the
rulebook (accounts.live.enabled = false).

--data refuses any file with days from the untouched test window (smc_engine/locked_window.py), whatever the strategy.

The CSV may carry an optional 'vix' column (India VIX) -- it then drives the
simulated option IV instead of a constant.
"""
from __future__ import annotations

import argparse
import ast
import os
from dataclasses import fields, replace

import pandas as pd

from smc_engine import locked_window
from smc_engine.bars import load_minute_csv
from smc_engine.synthetic import random_walk_minutes

from .brokers.paper import PaperBroker
from .config import PROFILES, AlgoConfig
from .contracts import ContractMaster
from .engine import TradingEngine
from .quotes import SimQuoteSource
from .report import by_strategy, equity_stats, trades_frame, write_report
from .rulebook import Rulebook
from .strategies import REGISTRY


def make_strategy(name: str, rulebook=None):
    if name.startswith("sweep_reclaim_v") and rulebook is not None:
        return REGISTRY[name](rulebook.smc_config(), **rulebook.strategy_kwargs())
    return REGISTRY[name]()


def build_engine(cfg: AlgoConfig, strategy_names, journal: str = ":memory:", quotes=None,
                 rulebook=None, contracts=None) -> TradingEngine:
    quotes = quotes or SimQuoteSource(cfg)
    if contracts is None and hasattr(quotes, "contract_listing"):
        contracts = quotes.contract_listing()          # historical data: the contracts that traded
    broker = PaperBroker(quotes, cfg.tick, cfg.fill_model, cfg.extra_fill_ticks, cfg.missed_fill_prob, cfg.seed)
    strategies = [make_strategy(n, rulebook) for n in strategy_names]
    for s in strategies:
        if hasattr(s, "engine"):                     # SMC buyer: share the session settings
            s.engine.cfg.session_start, s.engine.cfg.session_end = cfg.session_start, cfg.session_end
    return TradingEngine(cfg, strategies, broker, quotes, journal, contracts=contracts)


def rehearsal_contracts(df, cfg: AlgoConfig) -> ContractMaster:
    """Synthetic data has no exchange record: weekday rules, clearly labelled."""
    d = df["ts"].dt.date
    return ContractMaster.from_rules(d.min(), d.max(), cfg.holidays)


def load_data(path: str, timestamp_is_end: bool, cfg: AlgoConfig):
    df = load_minute_csv(path, timestamp_is_end, cfg.session_start, cfg.session_end)
    locked_window.keep_out(df.ts.dt.date.unique())           # whatever the strategy, profile or rulebook
    raw = pd.read_csv(path)
    raw.columns = [c.strip().lower() for c in raw.columns]
    vix = None
    if "vix" in raw.columns:
        tmp = load_minute_csv(path, timestamp_is_end, cfg.session_start, cfg.session_end)
        vix = pd.Series(pd.to_numeric(raw["vix"], errors="coerce").values[:len(tmp)])
    return df, vix


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data")
    p.add_argument("--timestamp-is-end", action="store_true")
    p.add_argument("--synthetic", type=int, default=0)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--profile", default=None, choices=list(PROFILES),
                   help="benchmark strategies only; sweep_reclaim_v1 / v2 use the rulebook accounts")
    p.add_argument("--account", default="research", choices=["research", "paper"],
                   help="sweep_reclaim_v1 / v2: research = every signal 1 lot; paper = paper limits enforced")
    p.add_argument("--options", help="historical option candles (file or per-expiry directory)")
    p.add_argument("--contracts", help="contract master: NSE bhavcopy file/dir or the simple CSV")
    p.add_argument("--rulebook", default="config/rulebook_v1.json")
    p.add_argument("--capital", type=float, help="override the profile's capital")
    p.add_argument("--strategies", help=f"default: the rulebook's own strategy; any of: {', '.join(REGISTRY)}")
    p.add_argument("--out", default="out_replay")
    p.add_argument("--journal", default=":memory:", help="sqlite path for the order/fill journal")
    p.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    a = p.parse_args(argv)

    names_list = a.strategies.split(",") if a.strategies else [Rulebook.load(a.rulebook).raw["strategy"]]
    rb = Rulebook.load(a.rulebook) if any(n.startswith("sweep_reclaim_v") for n in names_list) else None
    wrong = [n for n in names_list if n.startswith("sweep_reclaim_v") and n != rb.raw["strategy"]]
    if rb is not None:
        rb.no_trade_days()                               # v2: a missing or edited no-trade calendar stops the run
        if a.data:
            rb.refuse_contract_file(a.contracts)
    if wrong:
        raise SystemExit(f"{wrong[0]} does not belong to {a.rulebook} ({rb.raw['strategy']}): pass the matching --rulebook")
    if rb is not None and a.profile is None:
        cfg = rb.algo_config(a.account)
        prof = cfg.profile
    else:
        prof = PROFILES[a.profile or "research"]
        cfg = AlgoConfig(profile=prof)
    if a.capital:
        prof = replace(prof, capital=a.capital)
        cfg.profile = prof
    names = {f.name for f in fields(cfg)}
    for it in a.set:
        k, _, v = it.partition("=")
        if k not in names:
            raise SystemExit(f"unknown field {k}")
        setattr(cfg, k, ast.literal_eval(v))

    if a.data:
        df, vix = load_data(a.data, a.timestamp_is_end, cfg)
        label = os.path.basename(a.data)
    else:
        n = a.synthetic or 120
        df, vix = random_walk_minutes(n, seed=a.seed), None
        label = f"SYNTHETIC random walk, {n} sessions (no edge exists by construction)"

    quotes, contracts = None, None
    if a.options:
        from .hist_quotes import HistoricalOptionQuotes
        quotes = HistoricalOptionQuotes.from_path(cfg, a.options)
    if a.contracts:
        contracts = ContractMaster.from_path(a.contracts)
    elif quotes is None:
        contracts = rehearsal_contracts(df, cfg)
        label += " | contracts: RULE-DERIVED (rehearsal)"
    eng = build_engine(cfg, names_list, a.journal, quotes=quotes, rulebook=rb, contracts=contracts)
    eng.run_replay(df, vix)
    path = write_report(eng, a.out, label)
    tr = trades_frame(eng)
    print(f"{len(df):,} minutes, {len(tr)} trades -> {path}")
    if not tr.empty:
        print(by_strategy(tr)[["strategy", "trades", "win_rate", "avg_R", "total_net", "total_costs"]]
              .round(3).to_string(index=False))
    print({k: round(v, 3) if isinstance(v, float) else v
           for k, v in equity_stats(pd.DataFrame(eng.daily), prof.capital).items()})


if __name__ == "__main__":
    main()
