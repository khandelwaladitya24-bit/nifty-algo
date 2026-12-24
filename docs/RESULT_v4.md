# Result of v4: FAIL

**v4 showed no edge.** Over 478 NIFTY sessions it took 1,039 trades and averaged +0.04 R a trade before costs. Random entries with the same exits averaged +0.03 R. On real option prices it lost about Rs 210 per trade with one lot.

R is a trade's profit or loss as a multiple of its planned risk.

## The question

v4 is the author's whole method as he described it: his zones, his entry, his stop, and his way of taking profit and trailing. Does it make money when every setup that fits is taken? What v4 is and what counts as a pass were fixed before the run, in `docs/PLAN_v4.md`.

## The order of events, 23 December 2026 (IST)

| Time | Event |
|---|---|
| Before 12:09 | Plan and fingerprints committed: `d01e720`, tag `rulebook-v4` |
| 12:09 | Uploaded to GitHub |
| 12:12 | The one run |
| 12:18 | Independent check finished |

## The result, 2 January 2023 to 9 December 2024

| | Average per trade | Interval |
|---|---|---|
| **v4, before costs** | **+0.036 R** | -0.05 to +0.13 (95%) |
| Random entries, same exits | +0.028 R | |
| **v4 minus random** | **+0.008 R** | -0.10 to +0.12 (98.75%) |
| After the lower cost estimate | -0.32 R | -0.40 to -0.22 (95%) |

To pass, the whole interval of "v4 minus random" and the average after costs had to be above zero. Neither is.

**On real option candles** (at the money, one lot of 65, 2026 charges, assumed spread, stops filled at the minute's low): 1,035 of the 1,039 trades could be priced. The average was -0.21 of the planned loss, or about Rs -210 per trade (95% interval Rs -283 to Rs -138).

| Split, for information | Trades | Average before costs | v4 minus random |
|---|---|---|---|
| 2023 | 523 | +0.05 R | +0.02 |
| 2024 | 516 | +0.02 R | -0.01 |
| Long | 565 | +0.01 R | -0.02 |
| Short | 474 | +0.07 R | +0.05 |
| 2021 and 2022, known before | 942 | +0.04 R | +0.01 |

## What it means

- **The method, taken mechanically, enters about as well as chance.** Two separate periods of about 1,000 trades each give almost the same answer.
- **Costs do the damage.** With a typical stop of 17 points, option costs were about 0.35 R per trade. An advantage of +0.15 R would probably have been found, and would still have lost money.
- **It does not test the author's own selection.** v4 took about 2.6 trades on each day it traded. A person picks a few. That question is open, see `docs/REPLAY_PLAN.md`.

## How it was checked

An AI worker that had not written the run program recomputed it with its own code: the same 1,039 trades with the same results, a new draw of random entries (+0.006 R instead of +0.008), and 40 trades repriced from the raw option candles, all equal. It found one small fault: 8 trades on a weekend session were compared with slightly less well matched random entries. The effect is 0.0004 R.

## Limits

- v1, v2 and v3 had been tested on this period before, and the same rules had shown nothing on 2021 and 2022.
- The option spread is assumed. The data has none.
- Some numbers in the rules, such as when a move is "strong", were set for the test and not by the author.
- The list of trades and the full rules are published after the replay trades are finished.

## What happens next

v4 is closed and is not adjusted to this result. The final test period, 11 December 2024 to 2 July 2026, is still unused.

**Note, 24 December 2026.** The rupee loss assumes that stops are sold at the lowest price of the minute. That was too strict. With stops filled at their price it is about half: on 2021 and 2022, Rs 157 per trade and lot instead of Rs 304. v4 still loses, even without any spread and charges (Rs 61). The verdict does not change, because it rests on index prices.
