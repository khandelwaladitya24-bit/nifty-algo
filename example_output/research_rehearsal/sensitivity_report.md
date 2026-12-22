# Sensitivity -- rulebook-v1 [074c0db0951df911]

Data: SYNTHETIC random walk (900 sessions, seed 7) with MODELLED option prices; train + validation only.

Each parameter moved alone to its pre-registered neighbours; the others stay at v1. This shows how fragile v1 is. It is NOT used to pick parameters: v1 stays v1.

| params | signals | spot_R | spot_vs_random | trades | net_R |
|---|---|---|---|---|---|
| {} | 31 | -0.263 | -0.267 | 31 | -0.328 |
| {"sweep_min_penetration_pts": 0.5} | 33 | -0.308 | -0.316 | 33 | -0.356 |
| {"sweep_min_penetration_pts": 2.0} | 33 | -0.308 | -0.312 | 33 | -0.354 |
| {"rejection_wick_min_frac": 0.25} | 34 | -0.151 | -0.154 | 34 | -0.210 |
| {"rejection_wick_min_frac": 0.5} | 22 | -0.201 | -0.189 | 22 | -0.281 |
| {"stop_buffer_pts": 1.5} | 31 | -0.262 | -0.267 | 31 | -0.329 |
| {"stop_buffer_pts": 5.0} | 33 | -0.234 | -0.232 | 33 | -0.312 |
| {"target_r": 1.5} | 31 | -0.249 | -0.248 | 31 | -0.318 |
| {"target_r": 3.0} | 31 | -0.195 | -0.202 | 31 | -0.293 |


Distinct parameter sets in the variants log: 9. Bonferroni-adjusted alpha for any claim about one of them: 0.0056.
