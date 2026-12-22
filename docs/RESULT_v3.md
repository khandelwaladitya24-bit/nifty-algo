# Result of v3: Gate 1 FAIL

**v3 did not show an edge.** Over 878 NIFTY sessions it took 865 trades and averaged +0.06 R a trade. Random entries at matched times averaged +0.02 R. The difference is small enough to be chance, and too small to pay for options. By its own rules, written down before the run, v3 ends here.

R is a trade's profit or loss as a multiple of its planned risk. These results are measured on the index, before any option costs.

## The question

When NIFTY sweeps a support or resistance zone in the direction of the 15-minute trend and closes back on the 5-minute chart, does it then move far enough to be worth trading? The zones were 15-minute fair value gaps, swing highs and lows, support and resistance with 3 or more touches, equal highs and lows, round numbers, and the previous day's high and low. This is how the author trades by hand. Full rules: `docs/RULEBOOK_v3.md`.

## The order of events, 22 December 2026 (IST)

| Time | Event |
|---|---|
| 22:44 | Rules approved by the author |
| 22:46 | Rules frozen: commit `6db2cca`, tag `rulebook-v3`, rulebook hash `b5446db9ea5c9c3a` |
| 22:47 | Commit and tag uploaded to GitHub |
| 22:48 | Stage 1 finished, on exactly the tagged version. The verdict is from this run |

## The result

Train and validation data, 24 May 2021 to 9 Dec 2024. Intervals are 98.33%, because three versions were judged on the same data.

| Series | Trades | Mean R | 98.33% interval |
|---|---|---|---|
| **v3** | 865 | **+0.06** | -0.05 to +0.17 |
| Random entries, matched | 865 | +0.02 | +0.01 to +0.03 |
| **v3 minus random entries** | 865 | **+0.04** | -0.07 to +0.15 |
| Opposite trade | 865 | 0.00 | -0.11 to +0.11 |
| Same rules without the 15-minute trend | 1,601 | 0.00 | -0.08 to +0.08 |
| Opening-range breakout (reference) | 542 | +0.08 | -0.06 to +0.23 |

To pass, the whole interval of "v3 minus random entries" had to lie above zero, with a p-value of 0.0167 or less. It does not, and the p-value was 0.202.

**How the trades ended:** 540 at the stop, 287 at the +2 R target, 38 at the 15:00 time stop. 35.8% made money. The longest losing run was 14 trades, and the deepest fall from a peak was 25 R.

| Split | Trades | Mean R |
|---|---|---|
| 2021 (from May) | 150 | +0.01 |
| 2022 | 233 | +0.12 |
| 2023 | 260 | 0.00 |
| 2024 (to 9 Dec) | 222 | +0.09 |
| Train / validation | 622 / 243 | +0.05 / +0.07 |
| Fair value gaps | 583 | +0.11 |
| 15-minute swings | 176 | -0.03 |
| Round numbers | 58 | +0.09 |
| Previous day's high and low | 24 | -0.33 |
| Support and resistance, 3+ touches | 17 | -0.36 |
| Equal highs and lows | 7 | -0.14 |

These splits are for information. None of them is evidence for a rule: the interval of every zone includes zero.

## What it means

- **An edge large enough to trade is unlikely.** The interval ends at +0.15 R above random entries. In simulations with modelled option prices, about +0.2 R was needed just to cover costs.
- **After costs, v3 would probably have lost money.** The same simulations turn an average of +0.06 R on the index into about -0.09 R on the option. This is a model, not a test on real option prices.
- **A small edge is still possible.** Simulations gave v3 a 98% chance of passing with a true edge of +0.2 R, but only 39% with +0.1 R. An edge that small would not cover option costs.
- **Fair value gaps and the trend rule looked helpful, but not clearly.** Gaps averaged +0.11 R, with an interval from -0.03 to +0.25. The rules without the trend averaged 0.00. Picking the best parts now would mean choosing a rule from the data it was seen on.

## How the result was checked

- A second program gives the same 865 trades with the same results. A separate AI reviewer wrote it from the rulebook text alone. It was then updated by the project's own AI assistant for the last two rule changes, round numbers and 15-minute swings.
- Three trades (two targets and one stop) were rebuilt from the raw minute data and agree.
- 222 automated tests pass on the tagged version, and v1's 36 and v2's 395 trades are unchanged.

## Limits

- v3 was designed after the results of v1 and v2 had been seen on the same data.
- Results are in index points, not option money. Real option trades would do worse, because of spreads, time decay and charges.
- The program takes every setup that fits the rules. A person trading by hand may skip some of them for reasons that are not written down. This test says nothing about that.
- The data is a public dataset, not an exchange record. It has gaps, and those days are not traded.
- No person outside the project has repeated the analysis.

## What happens next

- v3 is closed. Stage 2 (option prices) was not run.
- No real money: the first of the three conditions in the rulebook is not met.
- The test window, 10 Dec 2024 to 2 Jul 2026, was never used. It is still available for one final test of a later version.

## Reproduce it

```bash
git checkout rulebook-v3
python tools/get_hf_data.py
python tools/hf_spot_to_csv.py
python -m algo.research stage1 --rulebook config/rulebook_v3.json --spot ../data/nifty_spot_1m.csv
```

The original report and all 865 trades are in `docs/stage1_reports/v3/`. Data: `thetrademarkk/india-index-options-1m` on Hugging Face, CC BY-NC 4.0.
