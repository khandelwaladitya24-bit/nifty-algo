# Stage 1 (spot) -- rulebook-v2 [aed62a889cac6e9f]

Data: nifty_spot_1m.csv | option prices MODELLED (no --options given): rehearsal only; window train+validation: 2021-05-24 to 2024-12-09, 878 sessions, 395 signals on 332 days (9.4 a month).

Reference values (config/reference_data.csv): fingerprint 53b64a951fcf98d9.

Entry = close of the 5M setup bar. Spot R with a 2.0R target, the rulebook stop and a 15:00 time stop; stop first when both fall in one minute; a minute that opens through the stop exits at its open. 97.5% stationary-bootstrap intervals by day.
No-trade calendar applied (167 dates), to the strategy and every benchmark. One position at a time; several levels swept by one bar = one trade; a bar with setups both ways = no trade.

| series | n | mean_R | ci_lo | ci_hi |
|---|---|---|---|---|
| sweep_reclaim | 395 | -0.074 | -0.213 | 0.069 |
| B1 matched random (mean of 1,000 draws) | 395 | 0.016 | 0.002 | 0.030 |
| B2 opposite side | 395 | 0.079 | -0.083 | 0.241 |
| B3 same levels with v1's 1M trigger | 174 | -0.152 | -0.346 | 0.055 |
| B4 ORB (reported only) | 542 | 0.084 | -0.047 | 0.220 |
| difference vs B1 | 395 | -0.090 | -0.231 | 0.054 |


B1: 1000 replications, each signal matched on direction, time of day +-15 min, gap day, DTE bucket and VIX tercile (levels used: {'gap+dte+vix': 393, 'gap': 2}). Replication means: 0.016 (95% of replications between -0.117 and 0.146); p-value of the strategy's mean against them: 0.9141.

B3 takes the same levels and window but waits for v1's 1M CHOCH, FVG and retest (174 trades): it shows whether that confirmation helps. B3 and B4 are reported, not gates.

P(target before stop): 0.289

By level (reported only; a bar that sweeps several levels counts under the first registered):

| level | n | mean_R | ci_lo | ci_hi |
|---|---|---|---|---|
| previous-day high/low | 83 | -0.158 | -0.461 | 0.177 |
| 15M equal highs/lows | 79 | 0.036 | -0.334 | 0.412 |
| round numbers | 233 | -0.081 | -0.265 | 0.109 |

## Gate 1: FAIL -> do not buy option data; stop, or pre-register a new version
