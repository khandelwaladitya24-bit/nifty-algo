"""All tunable parameters in one place.

Defaults are taken from the playbook PDF wherever it gives a number. Where the
playbook uses a judgement word ("clean", "aggressive", "sharply") the number
here is my translation of it -- those are marked TRANSLATED and are the first
things to sanity-check against your own charts.

Rule for the first test: run with these defaults and do NOT tune. Your playbook
was written before any backtest existed, so testing it as-is is a genuine
out-of-sample test. Tuning comes later, and only with walk-forward.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time


@dataclass
class SMCConfig:
    # ---- session -------------------------------------------------------
    session_start: time = time(9, 15)
    # NIFTY spot index. Check how your data vendor handles the cash-market
    # Closing Auction Session (introduced Aug 2026) and set this accordingly.
    session_end: time = time(15, 30)
    higher_timeframes: tuple[int, ...] = (5, 15, 60)

    # ---- swings / structure ---------------------------------------------
    # pivot = bar whose high (low) beats `n` bars on each side. A pivot is
    # only CONFIRMED n bars later -- that lag is unavoidable and honest.
    swing_n: dict = field(default_factory=lambda: {1: 2, 5: 2, 15: 2, 60: 2})
    atr_period: int = 14
    atr_exclude_overnight_gap: bool = False   # rulebook v1: True (first bar of a session uses H - L)
    min_regular_session_bars: int = 0         # rulebook v1: 300 -> shorter (special) sessions set no PDH/PDL
    deadline_covers_retest: bool = False      # rulebook v1: True -> the retest close must also beat the timeout
    sweep_entry: str = "1m_retest"            # rulebook v2: "5m_close" -> enter at the 5M setup bar's close, no 1M trigger
    strict_incomplete_bars: bool = False      # rulebook v2: True -> see BarAggregator.flush and SMCEngine._late
    price_tolerance: float = 0.0              # rulebook v2 (rounding.tolerance_pts): exact touches and wicks survive float rounding
    bar_history: int = 3000          # bars kept per timeframe

    # ---- fair value gaps ------------------------------------------------
    fvg_min_atr: float = 0.10        # TRANSLATED: ignore gaps smaller than 0.1 x ATR
    fvg_min_points: float = 0.5
    fvg_max_age_bars: int = 200

    # ---- order blocks ---------------------------------------------------
    ob_displacement_atr: float = 1.0  # TRANSLATED "aggressive displacement": a body >= 1 x ATR in the leg
    ob_lookback_bars: int = 5         # how far back from the leg origin to look for the opposite candle
    ob_use_body: bool = False         # zone = full candle range (False) or body only (True)
    ob_max_age_bars: int = 400

    # ---- liquidity ------------------------------------------------------
    eq_tolerance_points: float = 8.0  # TRANSLATED: highs within 8 pts count as "equal"
    eq_min_separation_bars: int = 3   # the two highs must be separate swings
    eq_lookback_sessions: int = 3
    sweep_min_penetration: float = 1.0  # wick must poke at least this far beyond the level
    round_number_step: float = 100.0    # psychological levels (Osler-style); 0 disables
    round_number_span: float = 400.0    # register RN levels within +/- this of the session open
    # rulebook v3 (all off by default, so v1 and v2 are untouched)
    swing_level_tfs: tuple = ()         # (60, 15) -> every confirmed 1H and 15M swing high/low is a level (SWH / SWL)
    sr_touches: int = 0                 # 3 -> three 15M swings (highs or lows) within eq_tolerance_points make a level (SR)
    fvg_level_tf: int = 0               # 15 -> every 15M fair value gap is a level (FVG): its near edge, dead beyond its far edge
    level_life_sessions: int = 3        # SWH / SWL / SR / FVG live for the rest of their session and this many more
    trend_tf: int = 0                   # 15 -> longs only in a 15M uptrend, shorts only in a 15M downtrend

    # ---- Fibonacci (straight from the playbook) -------------------------
    fib_idm: tuple[float, float] = (0.236, 0.382)
    fib_defense: tuple[float, float] = (0.50, 0.65)
    fib_invalidation: float = 0.786
    fib_shallow_max_depth: float = 0.50  # pullbacks shallower than this re-anchor by rule 1

    # ---- the six-step pipeline -------------------------------------------
    setups_enabled: tuple[str, ...] = ("fib_pullback", "sweep_reclaim", "breakout_retest")
    setup_level_kinds: tuple[str, ...] = ("PDH", "PDL", "EQH", "EQL")
    fib_requires_confluence: bool = True   # step 3: "0.5-0.65 + 15M FVG/OB zone"
    sma_periods: tuple[int, ...] = (50, 200)  # 15M SMAs, used as a confluence flag
    confluence_sma_tolerance: float = 10.0
    breakout_retest_expiry_bars: int = 8      # 15M bars to wait for the retest
    breakout_retest_tolerance: float = 5.0
    max_arms_per_pullback: int = 2
    # step 4, 5M confirmation. Playbook: "5M body close back inside the range
    # (leaving a clear 5M rejection wick)".
    rejection_wick_min_frac: float = 0.35   # TRANSLATED "clear wick": >= 35% of the bar's range
    require_trend_colored_body: bool = False  # ablation: also demand a green (red) candle

    # 1M trigger
    micro_swing_lookback_min: int = 30
    trigger_timeout_min: int = 30
    fvg1_window_bars: int = 3        # FVG must form within 3 bars of the 1M CHOCH
    fvg1_min_atr: float = 0.05
    fvg1_min_points: float = 0.5
    retest_timeout_bars: int = 10
    # how the 1M FVG retest becomes a signal:
    #   limit_touch   : a resting limit at the gap's near edge fills on touch (original engine)
    #   close_confirm : rulebook v1 -- a bar that touches the gap and does NOT close through its far
    #                   edge; the signal is that bar's close, and the spot reference is its close
    retest_mode: str = "limit_touch"

    # step 6 + go/no-go gates
    stop_buffer_points: float = 2.5   # playbook: 2-3 spot points beyond the reaction wick
    min_stop_points: float = 3.0
    max_stop_points: float = 40.0     # playbook: typically 25-35
    min_rr: float = 2.0               # playbook: minimum 1:2 to the first obstacle
    require_htf_alignment: bool = False  # ablation switch: 1H structure must agree
    signal_cooldown_min: int = 15
    # (start, end, which setups). Playbook: 9:30-11:30 primary; after 14:45
    # only trend continuations. 12:00-14:45 and 9:15-9:30 are no-entry.
    entry_windows: tuple = (
        (time(9, 30), time(11, 30), ("fib_pullback", "sweep_reclaim", "breakout_retest")),
        (time(14, 45), time(15, 15), ("fib_pullback", "breakout_retest")),
    )
    square_off: time = time(15, 15)   # used by the R-outcome simulation in the event study
