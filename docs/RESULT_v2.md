# Result of v2: Gate 1 FAIL

**v2 showed no edge.** Over 878 NIFTY sessions it took 395 trades and averaged -0.07 R a trade. Random entries at matched times averaged +0.02 R. By its own rules, written down before the run, v2 ends here.

R is a trade's profit or loss as a multiple of its planned risk. These results are measured on the index, before any option costs.

## The question

When NIFTY pokes through a well-known price level and closes back, does it then move far enough in the new direction to be worth trading? The levels were the previous day's high and low, 15-minute equal highs and lows, and round numbers. Full rules: `docs/RULEBOOK_v2.md`.

## The order of events, 22 December 2026 (IST)

| Time | Event |
|---|---|
| 21:20 | Rules frozen: commit `5a131ec`, tag `rulebook-v2`, rulebook hash `aed62a889cac6e9f` |
| 21:21 | Commit and tag uploaded to GitHub |
| 21:22 | Stage 1 finished, on exactly the tagged version. The verdict is from this run |

## The result

Train and validation data, 24 May 2021 to 9 Dec 2024. Intervals are 97.5%, because two versions were judged on the same data.

| Series | Trades | Mean R | 97.5% interval |
|---|---|---|---|
| **v2** | 395 | **-0.07** | -0.21 to +0.07 |
| Random entries, matched | 395 | +0.02 | 0.00 to +0.03 |
| **v2 minus random entries** | 395 | **-0.09** | -0.23 to +0.05 |
| Opposite trade (the breakout) | 395 | +0.08 | -0.08 to +0.24 |
| Same levels, with v1's 1-minute confirmation | 174 | -0.15 | -0.35 to +0.06 |
| Opening-range breakout (reference) | 542 | +0.08 | -0.05 to +0.22 |

To pass, the whole interval of "v2 minus random entries" had to lie above zero, with a p-value of 0.025 or less. It does not, and the p-value was 0.914.

**How the trades ended:** 266 at the stop, 114 at the +2 R target, 15 at the 15:00 time stop. 31.9% made money. With a 2 R target and a 1 R stop, about 33% is needed to break even before costs.

| Split | Trades | Mean R |
|---|---|---|
| 2021 (from May) | 63 | +0.07 |
| 2022 | 101 | -0.13 |
| 2023 | 108 | -0.10 |
| 2024 (to 9 Dec) | 123 | -0.09 |
| Train / validation | 264 / 131 | -0.07 / -0.07 |
| Previous day's high and low | 83 | -0.16 |
| Equal highs and lows | 79 | +0.04 |
| Round numbers | 233 | -0.08 |

These splits are for information. None of them is evidence for a rule: each has few trades and a wide interval.

## What it means

- **An edge large enough to trade is very unlikely.** The interval ends at +0.05 R above random entries. In simulations with modelled option prices, about +0.2 R was needed just to cover costs.
- **It is not a problem of too few trades.** v1 stopped at 36 trades without a verdict. v2 had 395, and simulations gave it a 70% chance of passing with a true edge of +0.2 R, and 97% with +0.3 R.
- **Waiting for confirmation did not help.** The version with v1's 1-minute confirmation took fewer trades and averaged less, as in v1.
- **The breakout is not a finding.** Its interval includes zero. Choosing it now would mean picking a rule from the data it was seen on.

## How the result was checked

- A second program, written by a separate AI reviewer from the rulebook text alone, gives the same 395 trades with the same results.
- Three trades (one stop, one target, one time stop) were rebuilt from the raw minute data and agree.
- 211 automated tests pass on the tagged version, and v1's 36 trades are unchanged.

## Limits

- v2 was designed after v1's result had been seen on the same data. v1's report already showed 58 trades with this setup and entry, at -0.15 R.
- Results are in index points, not option money. Real option trades would do worse, because of spreads, time decay and charges.
- The data is a public dataset, not an exchange record. It has gaps, and those days are not traded.
- No person outside the project has repeated the analysis.

## What happens next

- v2 is closed. Stage 2 (option prices) was not run.
- No real money: the first of the three conditions in the rulebook is not met.
- The test window, 10 Dec 2024 to 2 Jul 2026, was never used for v1 or v2. It is still available for one final test of a later version.
- The sweep-and-reclaim idea has now been tried twice without an edge. A v3 should start from a new idea with its own reason to work.

## Reproduce it

```bash
git checkout rulebook-v2
python tools/get_hf_data.py
python tools/hf_spot_to_csv.py
python -m algo.research stage1 --rulebook config/rulebook_v2.json --spot ../data/nifty_spot_1m.csv
```

The original report and all 395 trades are in `docs/stage1_reports/v2/`, and v1's are in `docs/stage1_reports/v1/`. Data: `thetrademarkk/india-index-options-1m` on Hugging Face, CC BY-NC 4.0.
