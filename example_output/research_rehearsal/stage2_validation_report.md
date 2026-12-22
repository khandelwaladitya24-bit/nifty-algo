# stage2_validation -- rulebook-v1 [074c0db0951df911]

Data: SYNTHETIC random walk (900 sessions, seed 7) with MODELLED option prices; window validation: 2023-02-21 to 2023-10-30, 180 sessions.

Contracts: RULE-DERIVED contracts (weekday rules) -- rehearsal only. Execution: modelled option quotes; fill model 'minute_conservative'.

Account: research, Rs 200,000 hypothetical, every signal 1 lot. R = net Rs / planned loss (full revaluation at the stop). The paper budget (0.25% a trade, 0.5% a day) is recorded per trade.

**Primary metric -- mean net R per trade: 0.026** (95% interval -0.833 to 0.900, n = 6, stationary bootstrap by day).

**Sample size:** only 6 completed trades (minimum 100); trades on only 6 distinct days (minimum 60) -- any verdict is INCONCLUSIVE.

## Account

| metric | value |
|---|---|
| trades | 6.00 |
| trade_days | 6.00 |
| missed | 0.00 |
| net_pnl | 1224.57 |
| expectancy | 204.09 |
| win_rate | 0.33 |
| avg_win | 3080.26 |
| avg_loss | -1233.98 |
| profit_factor | 1.25 |
| costs | 382.93 |
| max_dd | -2635.81 |
| max_dd_pct | -1.32 |
| dd_duration_days | 97.00 |
| worst_day | -2300.13 |
| worst_week | -1100.27 |
| losing_streak | 3.00 |
| sharpe | 0.28 |
| sortino | 0.15 |
| calmar | 0.65 |
| trades_per_month | 0.70 |
| best_month_share | 2.22 |
| mean_planned_loss | 1956.63 |
| mean_max_loss | 8986.03 |
| stop_exit_loss_vs_plan | 0.85 |
| worst_loss_vs_plan | 0.90 |
| emergencies | 0.00 |
| mean_spot_slip_pts | 0.00 |
| paper_budget_share | 0.00 |
| paper_subset_trades | 0.00 |
| paper_subset_mean_R |  |
| paper_daily_limit_days | 3.00 |

## Missed entries

_none_

## Rejections

_none_

## Drawdown Monte Carlo (Rs)

| max_dd_p50 | max_dd_p95 | max_dd_p99 | max_dd_p99_mc_se |
|---|---|---|---|
| 3235.99 | 6899.89 | 9101.00 | 169.67 |

## Breakdowns

| by | group | n | mean_R | net |
|---|---|---|---|---|
| expiry_day | False | 5 | -0.282 | -2216.650 |
| expiry_day | True | 1 | 1.565 | 3441.220 |
| gap_day | False | 4 | -0.081 | -394.450 |
| gap_day | True | 2 | 0.238 | 1619.020 |
| regime | chop | 1 | -0.856 | -2300.130 |
| regime | range | 1 | -0.788 | -935.860 |
| regime | unclear | 4 | 0.450 | 4460.560 |
| level_kind | PDH | 3 | -0.667 | -4000.080 |
| level_kind | PDL | 3 | 0.718 | 5224.650 |
| direction | -1 | 3 | 0.093 | -180.520 |
| direction | 1 | 3 | -0.041 | 1405.090 |
| exit_reason | stop | 3 | -0.848 | -4336.260 |
| exit_reason | target | 2 | 1.471 | 6160.510 |
| exit_reason | time_exit | 1 | -0.243 | -599.680 |
| within_paper_budget | False | 6 | 0.026 | 1224.570 |

## Stress tests (mean net R)

| scenario | mean_R |
|---|---|
| spread_x2 | 0.017 |
| spread_x3 | 0.005 |
| plus_1_tick | 0.023 |
| missed_20pct | 0.026 |
| costs_plus_25pct | 0.023 |
| stop_slip_5pts | -0.003 |
| optimistic_decision_fill | 0.025 |
| remove_top5 | -0.856 |

optimistic_decision_fill = fill at the decision minute's ask: an upper bound, not a gate.
