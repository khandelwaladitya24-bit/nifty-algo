# Stage 1 (spot) -- rulebook-v1 [074c0db0951df911]

Data: SYNTHETIC random walk (900 sessions, seed 7) with MODELLED option prices; window train+validation: 2021-06-01 to 2023-10-30, 630 sessions, 31 signals on 31 days (1.0 a month).

Entry = close of the retest bar. Spot R with a 2.0R target, the rulebook stop and a 15:00 time stop; stop first when both fall in one minute; a minute that opens through the stop exits at its open. 95% stationary-bootstrap intervals by day.

| series | n | mean_R | ci_lo | ci_hi |
|---|---|---|---|---|
| sweep_reclaim | 31 | -0.263 | -0.657 | 0.171 |
| B1 matched random (mean of 1,000 draws) | 31 | 0.004 | -0.035 | 0.040 |
| B2 opposite side | 31 | 0.516 | 0.062 | 0.974 |
| B3 sweep-reclaim alone (5M close entry) | 70 | 0.014 | -0.294 | 0.338 |
| B4 ORB (reported only) | 417 | 0.091 | -0.049 | 0.233 |
| difference vs B1 | 31 | -0.267 | -0.666 | 0.174 |


B1: 1000 replications, each signal matched on direction, time of day +-15 min, gap day, DTE bucket and VIX tercile (levels used: {'gap+dte+vix': 31}). Replication means: 0.004 (95% of replications between -0.427 and 0.471); p-value of the strategy's mean against them: 0.8731.

B3 enters every sweep-reclaim setup at its 5M close with the same stop, target and time stop, with no 1M CHOCH, FVG or retest (70 trades). If the full rule is no better than B3, the 1M confirmation is not adding value. B3 and B4 are reported, not gates.

P(target before stop): 0.194

**Sample size:** only 31 completed trades (minimum 100); trades on only 31 distinct days (minimum 60).

## Gate 1: INCONCLUSIVE (sample too small) -> no verdict; more data (or the forward paper period) is needed
