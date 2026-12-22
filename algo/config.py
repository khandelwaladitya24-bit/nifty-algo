"""Engine configuration and trading profiles.

A PROFILE decides what is allowed to trade and how much risk it may take.
The same strategies run under every profile -- the profile is the gate.

  research        all strategy categories, big notional capital, small risk %:
                  for replays and comparisons
  paper           all categories at realistic size: forward-testing
  buy_only        long-premium trades only (no short legs at all), Rs 2,00,000
                  hypothetical account, 0.25% per trade, 0.5% a day, 1 lot

There is no live-money profile. The rulebook strategy (sweep_reclaim_v1) builds
its own research and paper accounts from config/rulebook_v1.json, and the
rulebook keeps live trading disabled.

Categories
  long_premium    only bought options (naked CE / PE)
  debit_spread    net debit, has a short leg -> needs margin (~Rs 31k/lot in 2026 examples)
  credit_spread   net credit, defined risk (iron fly / condor, bull put / bear call)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time

from smc_engine.config import SMCConfig

ALL_CATEGORIES = ("long_premium", "debit_spread", "credit_spread")


@dataclass
class Profile:
    name: str
    capital: float
    allowed_categories: tuple[str, ...]
    allowed_strategies: tuple[str, ...] | None = None   # None = every strategy
    risk_per_trade: float = 0.03        # fraction of capital lost if the planned stop is hit
    max_premium_frac: float = 0.45      # long premium: max outlay (= maximum loss) per trade, fraction of capital
    max_premium_at_risk: float | None = None   # long premium: hard cap in Rs on the maximum loss per trade
    max_margin_frac: float = 0.80       # spreads: max margin per trade as fraction of capital
    daily_loss_limit: float = 0.06      # kill switch: stop trading for the day past this loss
    max_trades_per_day: int | None = 3         # None = no cap (rulebook research account: every signal)
    paper_trades_per_day: int | None = None    # research account: only recorded in within_budget
    max_open_trades: int = 1
    max_lots: int = 1


PROFILES: dict[str, Profile] = {
    "research": Profile("research", 500_000, ALL_CATEGORIES, risk_per_trade=0.01, max_premium_frac=0.2,
                        max_margin_frac=0.5, daily_loss_limit=0.03, max_trades_per_day=8,
                        max_open_trades=3, max_lots=4),
    "paper": Profile("paper", 200_000, ALL_CATEGORIES, risk_per_trade=0.015, max_premium_frac=0.25,
                     max_margin_frac=0.6, daily_loss_limit=0.04, max_trades_per_day=5,
                     max_open_trades=2, max_lots=2),
    "buy_only": Profile("buy_only", 200_000, ("long_premium",), risk_per_trade=0.0025,
                        max_premium_frac=0.05, daily_loss_limit=0.005, max_trades_per_day=2,
                        max_open_trades=1, max_lots=1),
}


@dataclass
class AlgoConfig:
    profile: Profile = field(default_factory=lambda: PROFILES["research"])
    smc: SMCConfig = field(default_factory=SMCConfig)

    # ---- contract (check these against NSE circulars; they change) --------
    underlying: str = "NIFTY"
    lot_size: int = 65                  # since Jan 2026
    strike_step: int = 50
    tick: float = 0.05
    freeze_qty: int = 1800              # NSE revises this often -- load from the contract file in live
    expiry_weekday: int = 1             # Tuesday
    holidays: tuple[date, ...] = ()     # fill in the NSE trading-holiday list
    buyers_avoid_expiry_day: bool = True  # on expiry day, long-premium trades use next week's expiry

    # ---- session ------------------------------------------------------------
    session_start: time = time(9, 15)
    session_end: time = time(15, 30)
    no_new_entries_after: time = time(15, 0)
    square_off: time = time(15, 15)

    # ---- execution ------------------------------------------------------------
    brokerage_per_order: float = 20.0
    chase_steps: int = 3                # reprices before going marketable
    chase_frac: float = 0.34            # each reprice moves this fraction of the spread
    max_concession_frac: float = 0.01   # never chase more than 1% of the option price beyond mid
    marketable_buffer_ticks: int = 2
    max_orders_per_sec: float = 8.0     # SEBI retail threshold is 10 OPS; stay under it
    stop_slippage_ticks: int = 2        # extra slippage assumed on stop exits in simulation
    spread_margin_per_lot: float = 35_000.0  # rough; live mode must ask the broker's margin API
    expiry_day_elm: float = 0.02        # extra 2% ELM on short index options on expiry day
    single_lot_exit: str = "exit_at_target"  # or "breakeven_and_trail" when partials are impossible

    # ---- rulebook rules (None / off = not used) ------------------------------------
    dated_reference: bool = True        # lot size and expiry weekday looked up by date
    max_spread_abs: float | None = None # skip if spread > max(abs, frac x mid)
    max_spread_frac: float | None = None
    min_premium: float | None = None
    max_premium: float | None = None
    max_quote_age_sec: float | None = None   # entry needs a quote at most this old
    require_contract_master: bool = False     # rulebook: no contract master for the date -> no trade
    size_every_signal: bool = False   # research account: every signal 1 lot; the budget is only flagged
    skip_entry_in_exit_minute: bool = False    # rulebook v2: a setup closing in the minute the open trade exits is skipped
    touch_before_time_stop: bool = False       # rulebook v2: a stop or target touched in the last minute counts before the time stop
    emergency_loss_mult: float | None = None   # open loss beyond this x planned loss -> flatten, halt the day
    # planned-loss model for long options (option_risk.py): full revaluation at the spot stop
    stop_horizon_min: float = 30.0    # the stop is assumed hit this many minutes after entry (theta)
    iv_shock_vol_pts: float = 0.5     # adverse change in implied vol by then, in vol points
    exit_spread_mult: float = 1.0     # spread at the stop exit relative to the spread now
    no_trade_dates: frozenset = frozenset()
    reprice_interval_sec: float = 2.0   # live: seconds between chase steps
    entry_timeout_sec: float = 15.0     # live: unfilled entry after this -> cancelled, logged as missed
    cancel_if_spot_beyond_r: float | None = None  # cancel a pending entry once spot runs this many R
    cancel_if_stop_touched: bool = False          # cancel a pending entry if spot touches the stop first
    exit_max_failures: int = 3          # failed exits in a row before the kill switch

    # ---- replay fill model and stress knobs -----------------------------------------
    fill_model: str = "touch"           # touch: resting limits fill if the minute's range reaches them
                                        # decision: entries/exits fill at the quote's far side when sent
                                        # next_open: fill at the far side of the NEXT minute's open (latency)
                                        # minute_conservative: entries fill in the NEXT minute at the ask of
                                        #   max(decision-minute close, next-minute open); default for
                                        #   1-minute historical option data (2 s chasing can't be simulated)
    spread_mult: float = 1.0            # stress: widen every spread
    extra_fill_ticks: int = 0           # stress: worse price on every fill
    missed_fill_prob: float = 0.0       # stress: share of entries that never fill
    stop_slip_points: float = 0.0       # stress: stops trigger this many spot points worse
    cost_scale: float = 1.0             # stress: statutory charges x this
    seed: int = 0

    # ---- simulated option quotes (replay only) ---------------------------------
    risk_free: float = 0.065
    sim_iv: float = 0.13                # used when the data has no 'vix' column
    sim_overnight_weight: float = 0.35  # an overnight gap carries ~35% of a session's variance
    sim_iv_skew: float = 1.0            # vol points per unit log-moneyness: a strike 2% below
                                        # the forward gets ~2 vol points more IV (put skew)
    sim_iv_spot_beta: float = 6.0       # spot -1% => IV x1.06 (falls bring fear, rallies crush IV)
    sim_rel_spread: float = 0.002       # bid-ask spread as a fraction of price ...
    sim_min_spread: float = 0.10        # ... but at least this many rupees
