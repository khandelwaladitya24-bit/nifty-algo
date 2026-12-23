# v4: what is tested, and what counts as a pass

**Written on 23 December 2026, before the run.** No rule on this page changes afterwards.

## What v4 is

The author's method as he described it, turned into fixed rules, with nothing left out that could be written down:

- **Zones:** 15-minute swing highs and lows, equal highs and lows, the previous day's and week's high and low, and round numbers. A zone runs from the wick tip to the candle body, looks back 3 weeks (longer if price has not been there since), and can be used from the other side after a break.
- **Entry:** a 5-minute candle closes back out of the zone, between 09:30 and 14:30, with the 15-minute trend. Against the trend only at a strong zone after a move of at least 1.2% from the open.
- **Stop:** 2.5 points beyond the rejection wick.
- **Exit:** the next zone if the move is weak, let it run if it is strong. The stop moves to entry, then trails. Everything is closed at 15:00.

The search in `SEARCH_v4.md` had already tried these rules on 2021 and 2022: 942 trades, +0.04 R before costs, no better than random entries. They did not earn a test there. The author decided to run it anyway, to see the result on 2023 and 2024.

## The test

- **Period:** 2 January 2023 to 9 December 2024. One run.
- **PASS** if there are at least 200 trades, the 98.75% interval of the advantage over matched random entries is above zero, and the average after estimated option costs is above zero. Under 200 trades is INCONCLUSIVE, anything else is FAIL.
- The interval is 98.75% (error rate 0.05 / 4), because v1, v2 and v3 were tested on this period too.
- **Costs in R:** 3.6 points x (index / 17,000) / stop distance + 0.06. This is the lower of the project's two estimates.

## What follows

- v4 is not changed because of this result.
- The 200 replay trades (`REPLAY_PLAN.md`) may lead to changed rules. That page calls them v4. Because this run takes the name, they will be **v5**. They are chosen from what the author picks, never from this result, and are tested at a stricter 0.05 / 5.
- The final test period, 11 December 2024 to 2 July 2026, stays unused.

## Fingerprints (sha256)

- Rules file: `c9bc1b53354a3ec0a0061a7dbbafa0e3644fdf5c80c9f14c20247b567a65dd85`
- Program: `e837582ceb8b00ce94de2142f1463c869a65a782bcbad6fe496afafb49e427e8`

The full rules are published after the replay trades are finished, because reading them could change how the author plays.
