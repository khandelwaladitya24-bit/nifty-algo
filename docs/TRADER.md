# The trader agent: deciding again after the entry

**Paper money only.** Code: `agentic/trader.py` (decisions, exams, live), `agentic/views.py` (what it sees). Plan: `config/trader/trader_grid_v2.json`. Frozen choice: `config/trader/trader_v2_frozen.json`.

## The problem

The earlier agents decided once, for example at 09:45. After that only a fixed stop, a mechanical trail or the 15:15 exit could act. If the market turned at noon, nobody looked.

No agent can know what comes after the entry. It can look again as it happens. This one does so every 5 minutes from 09:45 to 15:10, and a hard stop is checked every minute.

| Situation | What it can do |
|---|---|
| No trade | **Stand aside**, or **enter** when the trend is clear (score of at least 0.55 out of 1) |
| In a trade, trend fine or only slightly doubtful | **Hold** |
| In profit by 0.5 R, push fading | **Tighten** the stop to break-even, or to 1 R behind the best close if that is better |
| Trend clearly against the trade (0.75 or more) | **Reverse**, or **exit** if it is too late or there were already 3 entries |
| 15:15 | Always out |

A decision made at a candle's close is filled at the next candle's open.

**The trend score** is the average of five readings: the last 30 minutes, the side of the day's average price, the slope of that average, the place in the day's range, and higher or lower swings.

**What happens after the market closes** is seen the next morning: the US close, India VIX and the opening gap. These feed a forecast model, refitted monthly on past days only. The frozen choice trades on the trend score alone; the forecast is only shown in the log.

## What dev taught (June 2022 to 1 December 2023)

The first version (v1) left a trade at mild doubt or lack of progress. In 15 of 16 configurations that was worse than leaving the trade alone, because it cut winners. v2 ignores mild doubt and acts on clear change. 34 configurations were tried in total, all on dev. v1 was never examined.

## Results, one futures lot, after costs

Each exam was run once with the frozen choice. R is a trade's result divided by its planned risk.

| | Validation, 4 Dec 2023 - 9 Dec 2024 | Forward, 15 Oct - 24 Dec 2026 |
|---|---|---|
| Days, trades | 250, 388 | 48, 58 |
| **Net** | **+Rs 1,10,184** | **+Rs 73,552** |
| Winning trades | 44% | 50% |
| Net R per day (95% interval) | +0.11 (-0.02 to +0.25) | +0.17 (-0.05 to +0.39) |
| Worst fall from a peak | -Rs 35,409 | -Rs 41,881 |
| Same agent, one decision a day | +Rs 57,875 | +Rs 67,303 |
| Managing adds per trade (95% interval) | +0.01 R (-0.03 to +0.04) | +0.01 R (-0.09 to +0.09) |
| Chance of doing as well with another day's opinions | 1.3% | 1.0% |
| Same decisions, buying the at-the-money option | +Rs 33,568, 0.03 R a trade, interval includes zero | not run |

## Verdict: PROMISING, NOT PROVEN

The pass mark was written before the runs. **It was not met**: both 95% intervals (profit, and what managing adds) had to lie above zero on validation, and neither does. Only the comparison with shuffled opinions passed.

- **The entry does most of the work.** Changing its mind neither helps nor hurts a given trade measurably. The extra rupees come mostly from second and third trades after an exit or a reversal.
- **Few days carry it.** Without the best 5 days, validation falls from Rs 1,10,184 to Rs 28,417. The first half made Rs 94,119, the second Rs 16,065.
- **Slippage matters.** With 1 more point per side, validation is Rs 83,534; with 2 more, Rs 56,884.
- **Fills are on the spot index**, because the data has no futures prices for these years. Real futures fills will differ.
- **One lot is large for Rs 2,00,000.** The forward fall of Rs 41,881 is 21% of that account.
- The validation year had already been used to judge v1 to v4, and earlier trials had looked at parts of the forward period.

The sealed periods (2017-2020, and 10 December 2024 to 2 July 2026) are cut off before anything is computed. They remain unused by this code.

## Checks

- Cutting a day at arbitrary minutes never changes an earlier decision, in tests and on 24 December 2026.
- On random prices the agent makes no profit before costs.
- All 388 validation trades were recounted from the raw prices with separate code: no differences.

## Use

```bash
python -m agentic.trader live              # start before 09:15 IST: follows the day, prints and seals each decision
python -m agentic.trader day 2026-12-24    # any recent day, decision by decision
python -m agentic.trader dev               # only for a new plan: the choice is frozen
```

Live prices come from Yahoo, which is free, unofficial and sometimes late. Price files are looked for in `data/`, in `$AGENTIC_DATA_ROOT`, and in the older project next to `v2/`. A change to any rule is a new version with a new plan. Days from 28 December 2026 on are the next honest test; at least 60 sessions are needed.
