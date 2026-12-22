# Stage 1 (spot) -- rulebook-v3 [b5446db9ea5c9c3a]

Data: nifty_spot_1m.csv | option prices MODELLED (no --options given): rehearsal only; window train+validation: 2021-05-24 to 2024-12-09, 878 sessions, 865 signals on 553 days (20.7 a month).

Reference values (config/reference_data.csv): fingerprint 53b64a951fcf98d9.

Entry = close of the 5M setup bar. Spot R with a 2.0R target, the rulebook stop and a 15:00 time stop; stop first when both fall in one minute; a minute that opens through the stop exits at its open. 98.33% stationary-bootstrap intervals by day.
No-trade calendar applied (167 dates), to the strategy and every benchmark. One position at a time; several levels swept by one bar = one trade; a bar with setups both ways = no trade.

| series | n | mean_R | ci_lo | ci_hi |
|---|---|---|---|---|
| sweep_reclaim | 865 | 0.057 | -0.052 | 0.170 |
| B1 matched random (mean of 1,000 draws) | 865 | 0.016 | 0.007 | 0.026 |
| B2 opposite side | 865 | 0.001 | -0.105 | 0.110 |
| B3 same rules without the 15M trend | 1601 | -0.002 | -0.083 | 0.077 |
| B4 ORB (reported only) | 542 | 0.084 | -0.055 | 0.231 |
| difference vs B1 | 865 | 0.041 | -0.068 | 0.154 |


B1: 1000 replications, each signal matched on direction, time of day +-15 min, gap day, DTE bucket and VIX tercile (levels used: {'gap+dte+vix': 864, 'gap': 1}). Replication means: 0.016 (95% of replications between -0.079 and 0.111); p-value of the strategy's mean against them: 0.2018.

B3 takes the same setups in both directions, whatever the 15M trend (1601 trades): it shows whether the trend rule helps. B3 and B4 are reported, not gates.

P(target before stop): 0.332

By level (reported only; a bar that sweeps several levels counts under the first registered):

| level | n | mean_R | ci_lo | ci_hi |
|---|---|---|---|---|
| previous-day high/low | 24 | -0.332 | -0.867 | 0.302 |
| 15M equal highs/lows | 7 | -0.143 | -1.000 | 1.400 |
| round numbers | 58 | 0.090 | -0.317 | 0.510 |
| 15M fair value gaps | 583 | 0.111 | -0.025 | 0.250 |
| support/resistance, 3+ touches | 17 | -0.358 | -1.000 | 0.428 |
| 15M swings | 176 | -0.029 | -0.283 | 0.246 |

## Gate 1: FAIL -> do not buy option data; stop, or pre-register a new version
