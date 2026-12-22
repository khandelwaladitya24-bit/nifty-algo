# TEST -- rulebook-v1 [074c0db0951df911]

Data: SYNTHETIC random walk (900 sessions, seed 7) with MODELLED option prices | RUN WITH 8 UNVERIFIED REFERENCE ROWS (--accept-unverified-reference); window test: 2023-11-01 to 2024-11-11, 269 sessions.

Contracts: RULE-DERIVED contracts (weekday rules) -- rehearsal only. Execution: modelled option quotes; fill model 'minute_conservative'.

Account: research, Rs 200,000 hypothetical, every signal 1 lot. R = net Rs / planned loss (full revaluation at the stop). The paper budget (0.25% a trade, 0.5% a day) is recorded per trade.

**Primary metric -- mean net R per trade: 0.199** (95% interval -0.354 to 0.823, n = 9, stationary bootstrap by day).

**Sample size:** only 9 completed trades (minimum 50); trades on only 9 distinct days (minimum 40) -- any verdict is INCONCLUSIVE.

## Account

| metric | value |
|---|---|
| trades | 9.00 |
| trade_days | 9.00 |
| missed | 0.00 |
| net_pnl | 2623.48 |
| expectancy | 291.50 |
| win_rate | 0.56 |
| avg_win | 981.58 |
| avg_loss | -571.10 |
| profit_factor | 2.15 |
| costs | 510.27 |
| max_dd | -1286.63 |
| max_dd_pct | -0.64 |
| dd_duration_days | 110.00 |
| worst_day | -714.47 |
| worst_week | -714.47 |
| losing_streak | 2.00 |
| sharpe | 0.95 |
| sortino | 0.95 |
| calmar | 1.91 |
| trades_per_month | 0.70 |
| best_month_share | 0.58 |
| mean_planned_loss | 874.90 |
| mean_max_loss | 4999.53 |
| stop_exit_loss_vs_plan | 0.76 |
| worst_loss_vs_plan | 0.82 |
| emergencies | 0.00 |
| mean_spot_slip_pts | 0.00 |
| paper_budget_share | 0.22 |
| paper_subset_trades | 2.00 |
| paper_subset_mean_R | -0.03 |
| paper_daily_limit_days | 0.00 |

## Missed entries

_none_

## Rejections

_none_

## Drawdown Monte Carlo (Rs)

| max_dd_p50 | max_dd_p95 | max_dd_p99 | max_dd_p99_mc_se |
|---|---|---|---|
| 1248.66 | 2677.60 | 3486.21 | 67.23 |

## Breakdowns

| by | group | n | mean_R | net |
|---|---|---|---|---|
| expiry_day | False | 7 | 0.222 | 2576.790 |
| expiry_day | True | 2 | 0.121 | 46.690 |
| gap_day | False | 8 | 0.327 | 3232.950 |
| gap_day | True | 1 | -0.819 | -609.470 |
| regime | range | 3 | -0.125 | 21.920 |
| regime | unclear | 6 | 0.361 | 2601.560 |
| level_kind | PDH | 7 | 0.217 | 2288.600 |
| level_kind | PDL | 2 | 0.139 | 334.880 |
| direction | -1 | 6 | 0.390 | 2898.070 |
| direction | 1 | 3 | -0.181 | -274.590 |
| exit_reason | stop | 4 | -0.755 | -2284.410 |
| exit_reason | target | 4 | 0.991 | 3728.620 |
| exit_reason | time_exit | 1 | 0.852 | 1179.270 |
| within_paper_budget | False | 7 | 0.266 | 2676.310 |
| within_paper_budget | True | 2 | -0.033 | -52.830 |

## Stress tests (mean net R)

| scenario | mean_R |
|---|---|
| spread_x2 | 0.184 |
| spread_x3 | 0.170 |
| plus_1_tick | 0.196 |
| missed_20pct | 0.199 |
| costs_plus_25pct | 0.196 |
| stop_slip_5pts | 0.149 |
| optimistic_decision_fill | 0.199 |
| remove_top5 | -0.755 |

optimistic_decision_fill = fill at the decision minute's ask: an upper bound, not a gate.

## Scorecard: **INCONCLUSIVE**

- sample too small: only 9 completed trades (minimum 50); trades on only 9 distinct days (minimum 40)

**Run with 8 unverified reference rows** (--accept-unverified-reference).

This verdict is final for this rulebook hash. PROMISING FOR PAPER allows forward paper trading only. Live trading is disabled in this rulebook.