# Stage 1 (spot) -- rulebook-v1 [074c0db0951df911]

Data: nifty_spot_1m.csv | option prices MODELLED (no --options given): rehearsal only; window train+validation: 2021-05-24 to 2024-12-09, 878 sessions, 36 signals on 36 days (0.9 a month).

Entry = close of the retest bar. Spot R with a 2.0R target, the rulebook stop and a 15:00 time stop; stop first when both fall in one minute; a minute that opens through the stop exits at its open. 95% stationary-bootstrap intervals by day.

| series | n | mean_R | ci_lo | ci_hi |
|---|---|---|---|---|
| sweep_reclaim | 36 | -0.302 | -0.621 | 0.054 |
| B1 matched random (mean of 1,000 draws) | 36 | 0.052 | 0.010 | 0.097 |
| B2 opposite side | 36 | 0.367 | -0.101 | 0.843 |
| B3 sweep-reclaim alone (5M close entry) | 58 | -0.155 | -0.468 | 0.180 |
| B4 ORB (reported only) | 570 | 0.056 | -0.055 | 0.170 |
| difference vs B1 | 36 | -0.354 | -0.684 | 0.013 |


B1: 1000 replications, each signal matched on direction, time of day +-15 min, gap day, DTE bucket and VIX tercile (levels used: {'gap+dte+vix': 36}). Replication means: 0.052 (95% of replications between -0.355 and 0.478); p-value of the strategy's mean against them: 0.9570.

B3 enters every sweep-reclaim setup at its 5M close with the same stop, target and time stop, with no 1M CHOCH, FVG or retest (58 trades). If the full rule is no better than B3, the 1M confirmation is not adding value. B3 and B4 are reported, not gates.

P(target before stop): 0.056

**Sample size:** only 36 completed trades (minimum 100); trades on only 36 distinct days (minimum 60).

## Gate 1: INCONCLUSIVE (sample too small) -> no verdict; more data (or the forward paper period) is needed
