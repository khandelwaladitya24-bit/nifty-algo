# The search for a v4: no version proposed

**After v3 failed, 20 further variants were tried on data from 24 May 2021 to 30 December 2022. None showed an edge, so there is no v4.** No rules were frozen. The year 2023 was held back for a check that was never needed, and the final test window (10 Dec 2024 to 2 Jul 2026) is still unused.

R is a trade's profit or loss as a multiple of its planned risk. "Edge" is the average R minus that of random entries with the same direction, stop size and exit, at similar times.

## Rules of the search

- Results only on 2021 and 2022. The option prices used were from the same period.
- Every variant was written down with a reason before it was computed, and all 20 are listed here.
- To count, a variant had to beat random entries by more than the best of 20 useless variants would by luck, on at least 225 trades, and still be above zero after option costs.

## What an option trade costs

v3's 383 trades in this period were priced on real option candles, with 2026 charges. The spread is assumed, because the data has none.

- A bought at-the-money option needs about +0.3 to +0.4 R on the index to break even. The first number assumes that stops fill at their price, the second that they fill at the minute's low.
- v3 made +0.08 R on these trades, so it would have lost about 0.2 R per trade after costs.
- Wider stops cost less in R: about 0.35 to 0.60 R at 15 points and 0.15 to 0.27 R at 45 points, at today's index level.
- Next week's expiry did not help. Futures cost about 5.5 points more per trade, mostly tax.

## The author's whole method

Zones from the wick tip to the candle body on the 15-minute chart, looking back 3 weeks, or longer if price had not been there since. "Strong" means 3 or more rejections, or an order block. Trades go with the 15-minute trend, or against it at a strong zone after a move of 1.2% from the open. His exits: target the next zone if the move is weak, let it run if it is strong, stop to entry, then trail.

| Variant | Trades | Average R | Edge | 95% interval of the edge | After the lower cost estimate |
|---|---|---|---|---|---|
| All zones, 2 R target | 888 | -0.01 | -0.03 | -0.11 to +0.06 | -0.31 |
| All zones, his exits | 942 | +0.04 | +0.01 | -0.08 to +0.10 | -0.26 |
| Strong zones, 2 R target | 487 | -0.02 | -0.03 | -0.17 to +0.12 | -0.32 |
| Strong zones, his exits | 511 | +0.01 | -0.02 | -0.17 to +0.14 | -0.30 |

## The other 16

| Tried on | Variants | Best result |
|---|---|---|
| v3's entries, other exits | 1.5 R, 3 R, next level, stop to entry at 1 R, out after 30 minutes, no target, skip stops under 15 points, skip if a level is near | No target: +0.27 R better than v3, but -0.02 without its 10 best trades |
| Zones used once | Full map, no flip, with the trend, first flip, rested an hour, stops of 20+ points, previous day and week only, plus round numbers | Previous day and week: edge +0.14 (-0.02 to +0.32), below zero after costs |

## What this does not show

- The program takes every zone that fits. It cannot test which few zones and trades a person picks by eye.
- "Exits early if it looks wrong" could not be written as a rule.
- Some numbers, such as "strong" = +1 R within 15 minutes, were set for the test, not given by the author.
- Trades against the trend after a big move were only 24 to 26, too few to judge.

## Checks

The engine gave v3's 383 trades and an earlier variant's 1,279 trades exactly. Cutting off or changing later prices never changed an earlier trade. On random price series it showed no edge. All 1,375 trades with the 2 R target were recounted from the raw minute data by a separate script, with the same results.

The search was done with AI workers under the author's direction. No person outside the project has repeated it.
