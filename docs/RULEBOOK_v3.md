# Rulebook v3: liquidity sweep with the 15-minute trend

**Status: FROZEN on 22 December 2026.** The student approved these rules before any v3 result on real data existed. The frozen version is the one under the git tag `rulebook-v3`. Any change to a rule is v4.

The authority is `config/rulebook_v3.json` (fingerprint `b5446db9ea5c9c3a`). This page explains it in plain English. If the two differ, the JSON wins. Paper trading only.

## 1. In short

v3 writes down how the student trades by hand. When the 15-minute trend is up, NIFTY dips through a support zone and a 5-minute candle closes back above it, v3 buys a call. When the trend is down, it does the mirror image with a put. The question is whether the index then moves far enough to pay for the option, after spreads and costs.

| | |
|---|---|
| The trade | Buy one lot of the at-the-money NIFTY option. Same day in and out. Never sell options short |
| How often | About 21 setups a month, counted on the train window |
| Mostly at | 15-minute fair value gaps (68% of the train setups) and 15-minute swing highs and lows (21%) |
| Chance of passing the final test | Low, unless the advantage is large (section 8) |
| Real money | None. Live trading is switched off |

**What R means.** R compares a result with the risk taken.

- **Spot R** is measured on the index. If the stop is 20 points away, a gain of 40 points is +2 R, and a stopped trade is -1 R.
- **Net R** is measured on the option, in rupees: profit or loss after all costs, divided by the loss planned if the stop is hit.

The two are not the same. This page always says which one it means.

## 2. What changed from v2, and what had already been seen

| Version | Trades | Average, spot R | Compared with random entries | Verdict |
|---|---|---|---|---|
| v1 | 36 | -0.30 | -0.35 (95% interval -0.68 to +0.01) | INCONCLUSIVE, too few trades |
| v2 | 395 | -0.07 | -0.09 (97.5% interval -0.23 to +0.05) | FAIL |

Both used the index from 24 May 2021 to 9 Dec 2024.

| Topic | v2 | v3 | Why |
|---|---|---|---|
| Fair value gaps | Not a level | 15-minute gaps | The student trades them |
| Support and resistance | Only equal highs and lows | Also prices with 3 or more touches, and clear 15-minute swing highs and lows | The student trades them |
| Trend | Ignored | Only with the 15-minute trend | The student's rule |
| Error rate (alpha) | 0.025 | 0.0167 | Three versions are judged on the same data |

The previous day's high and low, equal highs and lows, round numbers, the 5-minute entry, the entry hours, the stop, the target and the 15:00 exit did not change.

**Read these three points before trusting a result.**

1. **This is the third version of the same basic idea, on the same data.** v2 had already tested sweeps of the previous day's high and low (83 trades, -0.16 spot R) and of equal highs and lows (79 trades, +0.04). Round numbers stay in at the student's request, although they lost in v2 (233 trades, -0.08). So Stage 1 is a screen, not independent proof. Only the test window is independent: no version has used it.
2. **v3 is mostly a fair-value-gap strategy.** Of the 633 train setups, 432 are at gaps, 130 at 15-minute swings, 35 at round numbers, 18 at the previous high or low, 13 at three-touch support or resistance and 5 at equal highs or lows. Equal levels and three-touch levels sit at a swing's price, so a sweep there is often counted under the swing. A pass or a fail will say little about the small groups.
3. **Before this draft, only setups were counted.** That was done on the train window. No profit or loss of a v3 setup was looked at.

## 3. The rules

### 3.1 The day and the bars

A session runs from 09:15 to 15:30, Indian time. Rows outside those hours are dropped before anything else. 5-minute and 15-minute bars are counted from 09:15 and used only after they close. Signals use the NIFTY 50 index, never futures. O, H, L and C are a bar's open, high, low and close.

### 3.2 The levels

| Level | What it is | Valid for |
|---|---|---|
| 15-minute fair value gap | A price range that three candles in a row left empty | The rest of that session and the next 3 |
| Support or resistance | 3 or more 15-minute swings within 8 points of each other | The same |
| Clear swing high or low | Any swing high or low on the 15-minute chart, about 6 or 7 new ones a day | The same |
| Equal highs, equal lows | Two 15-minute swings within 8 points of each other | The same |
| Previous high, previous low | Highest high and lowest low of the last regular session (at least 300 one-minute bars) | One session |
| Round number | Every multiple of 100 within 400 points of the day's first open, and at least 1 point from it | One session |

**Swings.** A swing high is a 15-minute bar whose high is at or above the highs of the 2 bars before it, and above the highs of the 2 bars after it. It is confirmed when the second later bar closes. The bars may belong to two neighbouring sessions. A swing low is the mirror image. Each swing high is resistance and each swing low is support, at its own price.

**Fair value gap.** Take three 15-minute candles in a row. If the low of the third is above the high of the first, the space between is a bullish gap, and it is support. If the high of the third is below the low of the first, it is a bearish gap, and it is resistance.

- The gap must be at least 0.5 points and at least 10% of the average 15-minute range (ATR 14).
- The three candles may belong to two sessions, so an overnight gap counts.
- The level is the edge that price reaches first: the top of a bullish gap, the bottom of a bearish one.

**Support and resistance.** Each time a 15-minute swing is confirmed, the program counts it together with the earlier swings of this and the last 3 sessions within 8 points of it. Highs and lows both count as touches, and touches must be at least 3 bars apart. With 3 or more touches:

- if the confirming candle closes below all of them, the highest is resistance;
- if it closes above all of them, the lowest is support;
- otherwise there is no level.

**Equal highs.** A new swing high is paired with the most recent earlier one that is at most 3 sessions back, at least 3 bars apart and within 8 points. No bar between the two may have gone above the higher one. The level is the higher of the two. Equal lows are the mirror image.

**No doubles.** No equal level or three-touch level is added if one of the same kind, still within its life, lies within 8 points. This holds even if the older one is used up. The exception: a 15-minute bar that closed before the confirming bar has gone at least 1 point beyond the older level and closed beyond it.

### 3.3 The trend, and long or short

**The 15-minute trend** turns up when a 15-minute candle closes above the most recently confirmed 15-minute swing high, if no candle has closed above that swing before. It turns down when a candle closes below the most recently confirmed swing low in the same way. It stays until the opposite happens, also overnight.

- **Trend up:** only longs, from a sweep of a level below the price.
- **Trend down:** only shorts, from a sweep of a level above the price.

A sweep against the trend gives no trade, but it uses the level up.

The side of a level is fixed when the level is made. For the previous high and low and for round numbers, "the price" is the day's first open. So after a gap up, the previous high can lie below the price, and a dip through it that closes back above is a long. Bullish gaps, support, swing lows and equal lows always give longs. Their mirror images always give shorts.

### 3.4 The setup, on each closed 5-minute bar

For a level below the price:

| What the bar does | Result |
|---|---|
| Goes at least 1.0 point below the level and closes above it | **Sweep.** The level is used up. It is a long setup if the wick is long enough and the trend is up |
| Goes at least 1.0 point below the level and closes below it | **Break.** The level is finished |
| Anything else, including a close exactly at the level | Nothing |

**A gap is different in one way.** A candle that closes inside the gap changes nothing. The gap is finished only when a candle closes beyond its far edge. So price may sit in the gap for a while, and the next candle that dips in and closes back out is still a setup.

The wick is long enough if (min(O, C) - L) / (H - L) is at least 0.35. For a level above, everything is mirrored, and the wick is (H - max(O, C)) / (H - L).

**The first sweep always uses the level up,** even if it is against the trend, the wick is too short, the time is outside entry hours, it is a no-trade day or another trade is open. A bar whose last minute is missing gives no setup, but it still uses up or breaks levels.

### 3.5 Entry

- The setup bar must close between 09:30 and 14:30, both included. The signal and the reference price E are its close.
- One trade at a time. A setup is skipped while a trade is open, and also in the minute in which that trade ends.
- One bar that sweeps several levels gives one trade.

### 3.6 Exit

| | Long | Short |
|---|---|---|
| Stop | Setup bar's low - 2.5 points | Setup bar's high + 2.5 points |
| R | E - stop | stop - E |
| Target | E + 2 x R | E - 2 x R |

These prices never move. They are watched on 1-minute index bars from the minute after the signal, and an exact touch counts. If one minute touches both, the stop counts. A trade still open at 15:00 is closed then, but a stop or target touched in that last minute counts first. The whole lot is sold at once.

### 3.7 Days that are skipped

Three files list them: events (RBI policy, Union Budget, election results, special sessions, larger data gaps), NSE holidays, and an extra file made for v2. The extra file has one missing special session and 22 dates on which the option that the rule would buy is missing from the data: 4 in train and 18 in the test window. The rulebook stores a fingerprint of all three files, and a changed date stops the program. Only dates after 7 Jul 2026 may still be added.

## 4. Two worked examples (invented prices)

These are not market data and not results. A test in the project checks that the program gives the same sweep, stop and target.

| | Example 1: long, trend up | Example 2: short, trend down |
|---|---|---|
| Level | Bullish gap from 24,610.00 to 24,628.00. The level is its top, 24,628.00 | Three touches at 24,795.00, 24,801.50 and 24,798.00. The level is the highest, 24,801.50 |
| Setup bar | 10:20 to 10:25 | 13:40 to 13:45 |
| O, H, L, C | 24,636.00, 24,641.00, 24,619.00, 24,633.00 | 24,792.00, 24,809.00, 24,786.00, 24,790.00 |
| At least 1.0 beyond the level? | 24,619.00 is below 24,627.00: yes | 24,809.00 is above 24,802.50: yes |
| Closed back? | 24,633.00 is above the gap: yes | 24,790.00 is below the level: yes |
| Wick | 14.00 / 22.00 = 0.64, enough | 17.00 / 23.00 = 0.74, enough |
| Entry reference E | 24,633.00 | 24,790.00 |
| Stop | 24,619.00 - 2.5 = 24,616.50 | 24,809.00 + 2.5 = 24,811.50 |
| R | 16.50 points | 21.50 points |
| Target | 24,633.00 + 33.00 = 24,666.00 | 24,790.00 - 43.00 = 24,747.00 |
| Option | 24,650 call | 24,800 put |
| Entry dropped if the next minute opens at | 24,641.25 or higher, or 24,616.50 or lower | 24,779.25 or lower, or 24,811.50 or higher |

**+2 R on the index is not +2 R on the option.** In simulations with modelled option prices, a trade that reached its target made about +0.86 net R on average, and a stopped trade lost about 0.60 net R.

## 5. The option and the prices used

| Rule | Value |
|---|---|
| Which option | Long signal: call. Short signal: put |
| Expiry | The nearest one. On its expiry day, the next one |
| Strike | The listed strike nearest to E. If two are equally near, the lower |
| No trade if | The mid price is outside Rs 20 to Rs 400, the spread is above the larger of Rs 0.50 and 1% of the mid, or the quote is older than 15 seconds |

The past data has one candle a minute and no bid or ask. The tests therefore use these prices:

| Event | Price in the tests |
|---|---|
| Spread | Assumed: the larger of Rs 0.10 and 0.2% of the price |
| Entry | In the next minute, at about the ask of the higher of two prices: the signal minute's close and the next open. Missed if the option did not trade in that minute |
| Entry dropped | If the index opens the next minute 0.5 R or more in the trade's favour, or at or beyond the stop |
| Stop | The bid at the minute's low, less 2 ticks (a tick is Rs 0.05) |
| Target | The bid at the minute's close, less 2 ticks |
| 15:00 exit | The bid at the minute's close |

The index test does not drop entries this way, so it can count trades that the option tests do not take. Live paper orders are limit orders, repriced every 2 seconds and given up after 15 seconds. Minute data cannot test that.

## 6. The accounts

| | Research account | Paper account |
|---|---|---|
| Purpose | Measures every signal. **Every verdict uses it** | Shows what strict limits would allow |
| Capital (hypothetical), size | Rs 2,00,000, 1 lot | Rs 2,00,000, 1 lot |
| Largest planned loss per trade | Recorded only | Rs 500 |
| Largest loss per day | Recorded only | Rs 1,000 |
| Largest premium at risk | Recorded only | Rs 15,000 |
| Trades a day | No limit | 2 |

In both accounts there is an emergency close. If selling at the bid at the close of a minute would lose more than 2 times the planned loss, the lot is sold at that bid, and there are no more entries that day. A candle's low does not count. In simulations almost every setup has a planned loss above Rs 500, and the middle value is about Rs 970. So the paper account would skip nearly all of them.

**Planned loss** is what the lot would lose if the stop were hit 30 minutes later. An option model works it out, with volatility 0.5 points lower, the spread, a little slippage and all costs. The real loss can be larger, up to the whole premium.

## 7. How v3 will be judged

### 7.1 The data

| Window | Dates | Usable days |
|---|---|---|
| Train | 24 May 2021 to 1 Dec 2023 | 625 |
| Validation | 4 Dec 2023 to 9 Dec 2024 | 250 |
| Test | 10 Dec 2024 to 2 Jul 2026 | 375 |

All six dates are fixed in the program, and every stage accepts only the one index price file that the split was made from. Apart from the final test, no command that looks for trades accepts days in the test window. The first test day is left out as a buffer, so the test starts on 11 Dec 2024.

### 7.2 The steps

| Step | Prices | Window | Decides |
|---|---|---|---|
| 1. Stage 1 | Index | Train + validation | Gate 1 |
| 2. Stage 2, with stress tests | Options | Validation | Nothing, but it must be done before the test |
| 3. Stability, in 2-month blocks | Options | Train + validation | One condition of the final verdict |
| 4. Final test | Options | Test, once | The final verdict |

A sensitivity table and four comparisons are also reported: the opposite trade, the same rules without the trend, an opening-range breakout, and results by type of level. None of them can change a rule or a verdict.

### 7.3 Gate 1: is the signal better than a random entry?

Each trade is compared with 1,000 random entries on other days. They have the same direction, stop distance and target, about the same time of day (within 15 minutes), and the same kind of day (gap or no gap, days to expiry).

| Verdict | Condition |
|---|---|
| INCONCLUSIVE | Fewer than 100 trades, 60 trade days or 120 days in the window |
| PASS | The whole 98.33% interval of the difference in spot R is above zero, and the p-value is 0.0167 or less |
| FAIL | Anything else |

The interval is the range that chance leaves open. The p-value is the share of the random sets that do at least as well. The limit of 0.0167 is 0.05 divided by 3, because three versions use the same data. That is a minimum correction. It does not cover the fact that v3 was designed after reading the reports of v1 and v2.

The random entries are not matched on the trend. So Gate 1 judges the sweep and the trend rule together, and the comparison without the trend shows what the trend rule adds.

### 7.4 The final test: does the option make money after costs?

The first line that applies gives the verdict.

| | Condition on the test window | Verdict |
|---|---|---|
| 1 | Fewer than 100 trades, 60 trade days or 120 days | INCONCLUSIVE |
| 2 | Average net R is zero or less, or becomes so with spreads doubled | FAIL |
| 3 | The 98.33% interval of average net R is not wholly above zero | INCONCLUSIVE |
| 4 | Half the interval's width is above 0.3 net R | INCONCLUSIVE |
| 5 | Fewer than 60% of the 2-month blocks in train + validation have a positive average | INCONCLUSIVE |
| 6 | Average net R is zero or less with every fill Rs 0.05 worse, with 20% of entries missed, or with statutory charges 25% higher | INCONCLUSIVE |
| 7 | Total profit is zero or less, or one month gives more than 40% of it | INCONCLUSIVE |
| 8 | None of these | PROMISING FOR PAPER |

**FAIL means "not shown", at both gates.** It does not prove that there is no advantage.

### 7.5 One run in total

The final test is run **once**, whatever the version of the rulebook. It may start only after a Gate 1 PASS, steps 2 and 3 on the same files, and a check of the official documents in section 11. A refusal does not use the test up. If the program crashes before any result is shown or saved, the same version may be started again, and the report says so. If it stops after the trade list is saved but before the report, the test is used up without a verdict.

### 7.6 What may follow

| Verdict | What happens next |
|---|---|
| Gate 1 FAIL | v3 ends |
| Gate 1 INCONCLUSIVE | No verdict. The test window stays closed. The 12-week paper run may go ahead, only to check the software |
| Final test FAIL | v3 ends |
| Final test INCONCLUSIVE | This is final. The test is not extended or repeated. The paper run may go ahead, only to check the software |
| Final test PROMISING FOR PAPER | The 12-week paper run. This is also the first condition in section 9 |

The paper run uses live prices and pretend orders. It never counts as evidence of profit.

## 8. The odds, published before the start

These figures come from made-up random price series with a known advantage added. No real result was used. A real market can behave differently.

**Gate 1** (about 880 trades, 196 series). "Choppier" means that calm and wild periods alternate (about 830 trades, 123 series). Each figure can be off by up to 9 points.

| True advantage over random entries, spot R | Chance of PASS | Chance of PASS, choppier market |
|---|---|---|
| None | about 1% | about 1% or less |
| +0.1 | 39% | 36% |
| +0.2 | 98% | 98% |
| +0.3 | almost 100% | almost 100% |

**Final test** (about 350 trades, 60 series, modelled option prices, conditions 2 to 4 only). Each figure can be off by up to 13 points.

| True advantage, spot R | PASS | FAIL | INCONCLUSIVE |
|---|---|---|---|
| +0.1 | 0% | 98% | 2% |
| +0.2 | 0% | 69% | 31% |
| +0.3 | 15% | 22% | 63% |
| +0.4 | 57% | 5% | 38% |
| +0.5 | 90% | 0% | 10% |
| +0.6 | almost 100% | 0% | 0% |

- **An advantage of about +0.2 spot R only breaks even** once modelled option costs are paid. With no advantage, the average is about -0.10 net R.
- So v3 can pass Gate 1 with a real advantage that is still too small to pay for the options.
- The real chance of a final PASS is slightly lower than the table says, because the other conditions also apply.

## 9. Before any real money

v3 does not allow real money. The rulebook sets three minimum conditions, in this order:

1. The one final test ends in PROMISING FOR PAPER.
2. The 12-week paper run passes, with live spreads, fills and costs no worse than assumed.
3. A pilot trades one lot at a time. Its total loss limit is written down beforehand, and it is an amount the student can afford to lose completely. When that limit is reached, trading stops for good.

**Meeting all three does not show that money will be made.** A pass can be luck, and markets change. A bought option can lose its whole premium. Going live would be a separate decision by the student, with a new version of the rulebook.

## 10. Known limits

**What no program can prevent**

- The final test is locked by a file, `config/test_runs/test_2024-12-10_2026-07-02.lock`. A program cannot notice that this file was deleted, or that a copy of the project does not have it. It must be committed to git right after the test starts, and again when it ends. Beyond that, "once" is the student's promise.
- The files that record a Gate 1 PASS and the other steps are plain text. They could be written by hand.
- After a Gate 1 FAIL, the Stage 2 command still runs. "FAIL ends v3" is a promise too.
- No program calculates whether the 12-week paper run has passed.

**The data and the prices**

- The spreads are assumed. They have not been checked against real quotes. Half of the train setups have a stop within about 14 points of the entry, so spreads and costs weigh heavily.
- Prices come from a public dataset on Hugging Face, not from the exchange. It has gaps.
- The option files are recognised by their names and sizes, not by their content.
- Some event dates rest on news coverage and not on an official page.
- The index file has no India VIX, so random entries are not matched on market nervousness.

**The method**

- The final test compares the average with zero, not with random entries.
- The settings of the round numbers, gaps, touches, swings and the trend have no sensitivity run.
- The limit of 0.3 net R in line 4 is not a safeguard. In simulations, half the width was about 0.09.
- The stress test with higher charges does not raise the GST on brokerage.
- The live paper program is not finished. It has no price feed yet, and it takes wrong trades if it is restarted without past bars.

## 11. Before the final test: nine circulars for a person to read

Costs, lot sizes and expiry days changed inside the test window. The program refuses to run the final test until 12 rows in `config/reference_data.csv` are marked as verified. So far, eight of these documents were read only through a software summary, and the last could not be opened at all. That is not enough.

Open each link, compare it with the row, and change `no` to `yes` only if it matches. If a value is wrong, correct it from the document. It is best to do this before Stage 2, which uses the same costs.

| Circular | What the file says |
|---|---|
| [NSE/FAOP/61415](https://nsearchives.nseindia.com/content/circulars/FAOP61415.pdf) | Lot of 25 from 26 Apr 2024 |
| [NSE/FAOP/64625](https://nsearchives.nseindia.com/content/circulars/FAOP64625.pdf) | Lot of 75 from the 2 Jan 2025 expiry; the 30 Jan 2025 expiry stays at 25 (2 rows) |
| [NSE/FAOP/70616](https://nsearchives.nseindia.com/content/circulars/FAOP70616.pdf) | Lot of 65 from the 6 Jan 2026 expiry; the 30 Dec 2025 expiry stays at 75 (2 rows) |
| [NSE/FAOP/68685](https://nsearchives.nseindia.com/content/circulars/FAOP68685.pdf) | Thursday expiry until 28 Aug 2025, Tuesday from trade date 29 Aug 2025 (2 rows) |
| [NSE/FATAX/63809](https://nsearchives.nseindia.com/content/circulars/FATAX63809.pdf) | Tax on option sales (STT) 0.10% from 1 Oct 2024 |
| [NSE/FATAX/73524](https://nsearchives.nseindia.com/content/circulars/FATAX73524.pdf) | STT 0.15% from 1 Apr 2026 |
| [NSE/FA/64232](https://nsearchives.nseindia.com/content/circulars/FA64232.pdf) | NSE charge 0.03503% from 1 Oct 2024 |
| [NSE/FA/73061](https://nsearchives.nseindia.com/content/circulars/FA73061.pdf) | NSE charge 0.03553% from 1 Mar 2026 |
| [NSE/FAOP/67775](https://nsearchives.nseindia.com/content/circulars/FAOP67775.pdf) | The futures and options market closes at 15:30 |

These rates are not part of the rulebook's fingerprint, so a wrong value can still be corrected. Every report prints a separate fingerprint of them.

## 12. Choices

**Answered by the student on 22 December 2026**

| Question | Answer |
|---|---|
| Which direction? | Only with the 15-minute trend |
| Which chart for fair value gaps? | 15-minute |
| When does a gap give an entry? | Price dips in and a 5-minute candle closes back outside |
| What is obvious support or resistance? | 3 or more touches on the 15-minute chart, the previous day's high or low, or a clear swing high or low |
| Are round numbers used? | Yes, every 100 points, as in v2 |
| Which chart for clear swings? | 15-minute or 1-hour, whichever fits better |
| Where is the stop? | 2 to 3 points beyond the rejection wick. v3 uses 2.5, the same as v1 and v2 |

**Chosen while writing the rules down, and approved by the student together with this page**

| Detail | Rule |
|---|---|
| "Clear" swing high or low | A 15-minute swing with 2 bars on each side. On train it gives 130 setups. A 1-hour swing gives 5, and using both charts gives no more than the 15-minute chart alone. No result was looked at |
| Touches | Within 8 points, over this session and the 3 before it, highs and lows together |
| How the 15-minute trend is read | The last 15-minute close beyond the latest swing high or low |
| How long gaps, support, resistance and swings last | Their own session and 3 more, one use |
| Smallest gap | 0.5 points and 10% of the average 15-minute range |
| Smallest dip into a gap or beyond a level, and smallest wick | 1 point and 35% of the candle, as in v2 |

Everything else was settled for v2 and stays: one trade at a time, one use per level, the 22 skipped days with a missing option, one final test ever, and what may follow each verdict.
