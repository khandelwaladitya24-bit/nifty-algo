# After v4: v6, v7 and why there is no v8

**After [v4 failed](RESULT_v4.md), two more ideas were tested on 2021 and 2022. Both lost money after option costs and were closed.** Five questions about why every version fails were then checked one by one. None led to a rule worth testing, so there is no v8.

The number v5 is kept for a version built from my 200 replay trades ([REPLAY_PLAN.md](REPLAY_PLAN.md)). R is a trade's profit or loss as a multiple of its planned risk.

## The two tests

Rules and pass marks were written down before each run, and each was run once. They were not published on GitHub first. These were tries 21 and 22 on the period 24 May 2021 to 30 December 2022.

**v6: the sweep again, more careful.** Only with the 15-minute trend, entry once price is clearly away from the zone, stops of 0.10 to 0.25% of the index, target 2 R, or 3 R if the first target is reached quickly.

| | v6 |
|---|---|
| Trades | 363 |
| Average before costs | +0.05 R |
| Edge over random entries (95% interval) | +0.03 R (-0.13 to +0.18) |
| Average after option costs | -0.15 R |
| Trades that reached 2 R or more | 34% |

Wider stops did cut the cost, from about 0.35 to 0.20 R a trade. The entries were still no better than random.

**v7: no direction at all.** Buy an at-the-money call and put at 09:30, sell both at 15:00, every day.

| | v7 |
|---|---|
| Days | 380 |
| Average before costs (95% interval) | -1.6% of the premium (-2.8 to -0.3) |
| Average after costs (95% interval) | -2.7% of the premium (-3.9 to -1.4), about Rs 430 a day per lot |
| Days that made money | 28% |

## Why the versions fail

| Question | Answer |
|---|---|
| Can the sweep entry be repaired? | No rule for it was found. Price closed back out of the program's zones 51.7% of the time, and out of similar random bands 54.1%. The rules find 942 trades in the real data and 947 on average in random price series. |
| Is there a cheaper way to buy the option? | Not by enough. With the index near 17,000, a weekly at-the-money option costs about 3 index points for an hour, 5 until 15:00 and 6 (1 to 12) overnight. Two strikes in the money saves 0.2 to 3 points. |
| Would holding for days help? | No published rule was found that beats both holding the index and the option's cost. Overnight came closest, with about 16 points a night where 18 were needed, at an index of 25,450. |
| Could the program choose its trades better? | Only my own choices can show that. This waits for the 200 replay trades. |
| Which tests can still be believed? | After 22 tries, 2021 and 2022 can rule an idea out, but no longer support one. |

The published figures were read through summaries, not in full, so they are rough. The option spread is assumed, because the data has none.

## Data still held back

- **2017 to 2020**, 1-minute index data: checked for quality only. No rule has been run on it. It is kept for v5.
- **11 December 2024 to 2 July 2026:** the final test, once.

## Checks

All 363 trades of v6 were recounted from the raw minute data by a separate script, with no differences. A separate, simpler script for v7, which buys at a slightly better price, gives -1.2% before and -2.3% after costs, so the same verdict.

The work was done with AI workers under the author's direction. No person outside the project has repeated it.
