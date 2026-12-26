# The level-rejection setup with a trailing stop

**Paper money only.** Code: `agentic/rejection.py`. Rules, written before any run: `config/trader/rejection_plan_v1.json`. None was tuned.

It turns one trade of the owner (24 December 2026) into fixed rules: a 5-minute candle rejects a level that 15-minute swings touched at least twice, the stop goes just beyond the last candles, and once the trade is 3 R in profit the stop follows 1 R behind the best close. At-the-money options; at most 3 trades a day; flat at 15:15.

```bash
python -m agentic.rejection month 2026-11
python -m agentic.rejection long
```

## Verdict: November 2026 was profitable, the setup is not

| One lot, after costs | Trades | Won | Net | Per trade in R after costs (95% interval) |
|---|---|---|---|---|
| November 2026, real prices | 22 | 23% | +Rs 15,137 | -0.14 (-0.73 to +1.38) |
| November 2026, estimated weekly option | 22 | 23% | +Rs 8,890 | -0.19 (-0.75 to +1.23) |
| June 2022 - 1 December 2023 | 624 | 29% | -Rs 88,147 | -0.28 (-0.43 to -0.12) |
| 4 December 2023 - 9 December 2024 | 447 | 25% | -Rs 96,651 | -0.39 (-0.55 to -0.21) |

**The pass mark was missed on both long windows: the whole interval lies below zero.** On NIFTY itself, before costs, a trade made +0.12 R and +0.02 R on average. The option's spread, charges and time value cost more than that.

- **3 R was reached in 209 of 1071 trades, and 5 R was kept in 21.**
- **Trailing did not beat a fixed 3 R target** there: -Rs 88,147 against -Rs 57,675, and -Rs 96,651 against -Rs 90,364. In November it did.
- **With Rs 2,00,000 in every trade the account was emptied in both long windows** (about Rs 1,100 to 1,300 left).
- November rests on few trades: without the best one, one lot loses Rs 2,393.

## Whole years, starting with Rs 2,00,000

Real weekly at-the-money option prices, minute by minute (`python -m agentic.rejection year 2023`, then `year 2024`). 2024 stops on 9 December, where the sealed window begins; 2025 lies entirely inside it and was not run.

| Balance at the end | 2023 | 2024 |
|---|---|---|
| **Setup, everything in the account in each trade** | **Rs 1,292** | **Rs 1,027** |
| Setup, up to Rs 2,00,000 per trade | Rs 1,353 | Rs 1,273 |
| Setup, one lot | Rs 1,57,703 | Rs 1,08,601 |
| Trader agent, everything in the account | Rs 1,532 | Rs 876 |
| Trader agent, up to Rs 2,00,000 per trade | Rs 875 | Rs 17,15,933 |
| Trader agent, one lot | Rs 1,76,719 | Rs 2,38,253 |

- With everything in each trade the setup was below Rs 20,000 by 6 February 2023 and by 20 February 2024.
- The agent's Rs 17 lakh in 2024 is not a strength: without its best 5 days that year loses Rs 10,79,000, and the same rules emptied the account in 2023.
- All 1,199 trades of the setup in these runs were recounted from raw candles: no differences.

## November 2026

| | Setup, trailing | Setup, fixed 3 R | Trader agent |
|---|---|---|---|
| One lot, real prices | +Rs 15,137 | +Rs 5,113 | +Rs 23,418 |
| One lot, estimated weekly | +Rs 8,890 | -Rs 1,865 | +Rs 38,385 |
| Rs 2,00,000 per trade, real prices | +Rs 1,38,030 | +Rs 80,834 | +Rs 2,01,455 |
| Rs 2,00,000 per trade, estimated weekly | +Rs 5,01,224 | +Rs 2,37,886 | +Rs 6,18,855 |

Every trade of the setup, one lot, real prices:

| Day | In | Out | Option | NIFTY in | First stop | Paid | Sold | R on NIFTY | Net | Exit |
|---|---|---|---|---|---|---|---|---|---|---|
| 02 Nov | 12:50 | 12:55 | 23300CE | 23,298.6 | 23,283.7 | 615.77 | 599.3 | -1.00 | -Rs 1,210 | first stop hit |
| 06 Nov | 11:05 | 15:15 | 24650CE | 24,630.4 | 24,561.3 | 545.64 | 817.88 | +4.47 | +Rs 17,530 | end of day |
| 13 Nov | 09:55 | 09:57 | 25200PE | 25,203.0 | 25,217.3 | 413.71 | 401.5 | -1.00 | -Rs 903 | first stop hit |
| 13 Nov | 10:15 | 10:35 | 25200PE | 25,202.5 | 25,225.5 | 411.26 | 395.95 | -1.00 | -Rs 1,104 | first stop hit |
| 13 Nov | 10:50 | 11:00 | 25250CE | 25,242.4 | 25,200.3 | 573.42 | 563.99 | -1.00 | -Rs 748 | first stop hit |
| 16 Nov | 09:35 | 10:47 | 25250CE | 25,264.4 | 25,206.7 | 561.51 | 544.75 | -1.00 | -Rs 1,221 | first stop hit |
| 16 Nov | 11:05 | 14:01 | 25250CE | 25,242.9 | 25,196.2 | 552.15 | 532.37 | -1.00 | -Rs 1,416 | first stop hit |
| 16 Nov | 14:15 | 15:15 | 25200CE | 25,192.3 | 25,170.1 | 562.31 | 567.78 | +1.25 | +Rs 221 | end of day |
| 17 Nov | 10:00 | 10:09 | 25350PE | 25,374.0 | 25,384.5 | 356.81 | 354.54 | -1.00 | -Rs 249 | first stop hit |
| 17 Nov | 10:55 | 13:11 | 25400CE | 25,404.7 | 25,370.8 | 563.61 | 521.13 | -1.00 | -Rs 2,890 | first stop hit |
| 17 Nov | 13:25 | 13:39 | 25400PE | 25,377.9 | 25,404.7 | 373.02 | 356.54 | -1.00 | -Rs 1,174 | first stop hit |
| 18 Nov | 09:35 | 09:40 | 25300CE | 25,296.4 | 25,279.8 | 539.79 | 519.38 | -1.00 | -Rs 1,454 | first stop hit |
| 18 Nov | 09:55 | 12:31 | 25250CE | 25,273.8 | 25,204.2 | 552.65 | 518.03 | -1.00 | -Rs 2,378 | first stop hit |
| 18 Nov | 12:45 | 13:54 | 25200PE | 25,186.2 | 25,219.0 | 388.49 | 371.98 | -1.00 | -Rs 1,178 | first stop hit |
| 19 Nov | 09:40 | 15:15 | 25200CE | 25,188.8 | 25,102.8 | 509.46 | 743.66 | +3.66 | +Rs 15,068 | end of day |
| 23 Nov | 12:10 | 12:42 | 25500CE | 25,519.9 | 25,489.3 | 549.55 | 533.37 | -1.00 | -Rs 1,182 | first stop hit |
| 26 Nov | 09:30 | 09:42 | 25800CE | 25,815.0 | 25,766.2 | 524.87 | 484.56 | -1.00 | -Rs 2,743 | first stop hit |
| 26 Nov | 14:10 | 15:15 | 25850CE | 25,830.6 | 25,769.2 | 507.61 | 541.61 | +1.09 | +Rs 2,080 | end of day |
| 27 Nov | 10:50 | 10:55 | 25800CE | 25,796.8 | 25,753.0 | 482.28 | 457.29 | -1.00 | -Rs 1,743 | first stop hit |
| 27 Nov | 11:10 | 11:21 | 25750CE | 25,752.5 | 25,708.8 | 489.39 | 458.29 | -1.00 | -Rs 2,140 | first stop hit |
| 27 Nov | 11:45 | 12:01 | 25700PE | 25,688.6 | 25,722.4 | 402.4 | 374.52 | -1.00 | -Rs 1,918 | first stop hit |
| 30 Nov | 10:10 | 14:24 | 25800CE | 25,788.3 | 25,749.0 | 448.25 | 540.81 | +3.37 | +Rs 5,889 | trailing stop hit |

## How far the November prices can be trusted

- **Real prices are those of the 29 December contract.** Prices of the weekly options that expired in November are no longer served. A contract weeks from expiry costs four to five times as much, so Rs 2,00,000 buys fewer lots and it reacts differently.
- **It was hardly traded early in November.** In 4 of 22 entries the option did not trade at different prices in that minute, and on 6 November, the best trade, its price stood still in 84% of the minutes.
- **The weekly estimates are too optimistic.** Tested on 2023, where real prices exist, the same method gave the trader agent +Rs 69,561 with one lot; real prices gave -Rs 23,281. For the setup it was -Rs 3,672 against -Rs 42,297. Do not rely on the weekly rows.
- **How the weekly column was made:** Black-76 on NIFTY at 13.5% volatility, the level implied by the December contract. At 12% and 15% the one-lot result is Rs 10,107 and Rs 7,833.
- All 35 trades of the setup at real prices (both sizes) were recounted from raw candles with separate code: no differences.
- No setup trade was found on 8 of the 19 days: after the jump on 3 to 5 November and at new highs there was no level with two touches nearby. The short Diwali session on 8 November is left out.
