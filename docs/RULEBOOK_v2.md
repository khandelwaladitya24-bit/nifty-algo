# Rulebook v2: NIFTY sweep-and-reclaim

**Status: FROZEN on 22 December 2026.** The student approved these rules before any v2 result on real data existed. The frozen version is the one under the git tag `rulebook-v2`. Any change to a rule is v3.

The authority is `config/rulebook_v2.json` (fingerprint `aed62a889cac6e9f`). This page explains it in plain English. If the two differ, the JSON wins. Paper trading only.

## 1. In short

v2 asks one question. When NIFTY pokes through a well-known price level and closes back on the side it came from, does it then move far enough to pay for an option, after spreads and costs?

| | |
|---|---|
| The trade | Buy one lot of the at-the-money NIFTY option. Same day in and out. Never sell options short |
| How often | About 9 setups a month, counted on the train window |
| Mostly at | Round numbers: 58% of the train setups |
| Chance of passing the final test | Low, unless the advantage is large (section 8) |
| Real money | None. Live trading is switched off |

**What R means.** R compares a result with the risk taken.

- **Spot R** is measured on the index. If the stop is 20 points away, a gain of 40 points is +2 R, and a stopped trade is -1 R.
- **Net R** is measured on the option, in rupees: profit or loss after all costs, divided by the loss planned if the stop is hit.

The two are not the same. This page always says which one it means.

## 2. What changed from v1, and what had already been seen

v1 was tested once on the index, from 24 May 2021 to 9 Dec 2024. It made 36 trades in 878 sessions and averaged -0.30 spot R (95% interval -0.62 to +0.05). Matched random entries averaged +0.05. The test needed 100 trades, so there was no verdict. The result leaned negative.

| Topic | v1 | v2 | Why |
|---|---|---|---|
| Levels | Previous day's high and low | Also equal highs and lows, and round numbers | v1 traded too rarely to be judged |
| Entry | After a further 1-minute signal | At the close of the 5-minute setup bar | More trades |
| Entry hours | 09:30 to 11:30 | 09:30 to 14:30 | More trades |
| No-trade days, one trade at a time | Not applied in the index test | Applied everywhere | Closes a gap in v1's test |
| Error rate (alpha) | 0.05 | 0.025 | Two versions are judged on the same data |
| Smallest final test | 50 trades on 40 days | 100 trades on 60 days | A small test settles little |

The stop, the target, the 15:00 exit and the numbers of the 5-minute setup did not change.

**v2 was designed after seeing v1's result, on the same data.** That matters, because a new idea can fit old data by luck. v1's report also showed a comparison called "setup alone" (row B3): v2's setup and entry, but only at the previous day's high and low and only until 11:30. It had 58 trades and averaged -0.15 spot R (95% interval -0.47 to +0.18). Of v2's 264 train setups, 28 are of that kind. So the first stage is a screen, not independent proof. Only the test window is independent: no version has used it.

**v2 is mostly a round-number strategy.** Of the 264 train setups, 153 (58%) are at round numbers, 31 at equal lows, 30 at the previous low, 26 at the previous high and 24 at equal highs. This counts setups after the no-trade days and before the one-trade-at-a-time rule. A pass or a fail will say little about the other levels.

## 3. The rules

### 3.1 The day and the bars

A session runs from 09:15 to 15:30, Indian time. Rows outside those hours are dropped before anything else. 5-minute and 15-minute bars are counted from 09:15 and used only after they close. Signals use the NIFTY 50 index, never futures. O, H, L and C are a bar's open, high, low and close.

### 3.2 The levels

| Level | What it is | Valid for |
|---|---|---|
| Previous high, previous low | Highest high and lowest low of the last regular session (at least 300 one-minute bars) | One session |
| Round number | Every multiple of 100 within 400 points of the day's first open, and at least 1 point from it | One session |
| Equal highs, equal lows | Two 15-minute swings at nearly the same price | The rest of that session and the next 3 |

**How equal highs are found.** Equal lows are the mirror image.

1. A swing high is a 15-minute bar whose high is at or above the highs of the 2 bars before it, and above the highs of the 2 bars after it. It is confirmed when the second later bar closes. The bars may belong to two neighbouring sessions.
2. A new swing high is paired with the most recent earlier one that is at most 3 sessions back, at least 3 bars apart and within 8 points. No bar between the two may have gone above the higher one.
3. The level is the higher of the two highs. It can be used from the next 5-minute bar.
4. No level is added if an older equal high, still within its life, lies within 8 points. This holds even if the older one is used up. The exception: a 15-minute bar that closed before the confirming bar has gone at least 1 point beyond the older level and closed beyond it.

### 3.3 Long or short

The side of a level is fixed when the level is made.

- **Level above the price:** a sweep of it is a **short**.
- **Level below the price, or exactly at it:** a sweep of it is a **long**.

For the previous high and low and for round numbers, "the price" is the day's first open. So after a gap up, the previous high can lie below the price, and a dip through it that closes back above is a long. Equal highs always give shorts and equal lows always give longs.

### 3.4 The setup, on each closed 5-minute bar

For a level above the price:

| What the bar does | Result |
|---|---|
| Goes at least 1.0 point above the level and closes below it | **Sweep.** The level is used up. It is a short setup if the wick is long enough |
| Goes at least 1.0 point above the level and closes above it | **Break.** The level is finished |
| Anything else, including a close exactly at the level | Nothing |

The wick is long enough if (H - max(O, C)) / (H - L) is at least 0.35. For a level below, everything is mirrored, and the wick is (min(O, C) - L) / (H - L).

**The first sweep always uses the level up,** even if the wick is too short, the time is outside entry hours, it is a no-trade day or another trade is open. A bar whose last minute is missing gives no setup, but it still uses up or breaks levels.

### 3.5 Entry

- The setup bar must close between 09:30 and 14:30, both included. The signal and the reference price E are its close.
- One trade at a time. A setup is skipped while a trade is open, and also in the minute in which that trade ends.
- One bar that sweeps several levels in the same direction gives one trade. A bar with setups in both directions gives none.

### 3.6 Exit

| | Long | Short |
|---|---|---|
| Stop | Setup bar's low - 2.5 points | Setup bar's high + 2.5 points |
| R | E - stop | stop - E |
| Target | E + 2 x R | E - 2 x R |

These prices never move. They are watched on 1-minute index bars from the minute after the signal, and an exact touch counts. If one minute touches both, the stop counts. A trade still open at 15:00 is closed then, but a stop or target touched in that last minute counts first. The whole lot is sold at once.

### 3.7 Days that are skipped

Three files list them: events (RBI policy, Union Budget, election results, special sessions, larger data gaps), NSE holidays, and a new v2 file. The new file has one missing special session and 22 dates on which the option that the rule would buy is missing from the data: 4 in train and 18 in the test window. The rulebook stores a fingerprint of all three files, and a changed date stops the program. Only dates after 7 Jul 2026 may still be added.

## 4. Two worked examples (invented prices)

These are not market data and not results. The project's engine gives the same trades on bars built from these numbers.

| | Example 1: long | Example 2: short |
|---|---|---|
| Level | Previous low 24,560.00, below the day's open of 24,612.40 | Round number 24,800, above the day's open of 24,742.10 |
| Setup bar | 10:20 to 10:25 | 13:40 to 13:45 |
| O, H, L, C | 24,566.00, 24,571.00, 24,551.00, 24,568.00 | 24,790.00, 24,806.00, 24,782.00, 24,788.00 |
| At least 1.0 beyond the level? | 24,551.00 is below 24,559.00: yes | 24,806.00 is above 24,801.00: yes |
| Closed back? | 24,568.00 is above the level: yes | 24,788.00 is below the level: yes |
| Wick | 15.00 / 20.00 = 0.75, enough | 16.00 / 24.00 = 0.67, enough |
| Entry reference E | 24,568.00 | 24,788.00 |
| Stop | 24,551.00 - 2.5 = 24,548.50 | 24,806.00 + 2.5 = 24,808.50 |
| R | 19.50 points | 20.50 points |
| Target | 24,568.00 + 39.00 = 24,607.00 | 24,788.00 - 41.00 = 24,747.00 |
| Option | 24,550 call | 24,800 put |
| Entry dropped if the next minute opens at | 24,577.75 or higher, or 24,548.50 or lower | 24,777.75 or lower, or 24,808.50 or higher |

**Why +2 R on the index is not +2 R on the option.** Say the call in Example 1 is quoted at 170.00 / 170.40, with four trading days to expiry and a lot of 65. The project's model gives a planned loss of about Rs 1,385. If the target is reached 30 minutes later, the model's profit after costs is about Rs 1,309. That is +0.95 net R. The put in Example 2, quoted at 160.00 / 160.35, gives about Rs 1,264, Rs 1,149 and +0.91 net R.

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

In both accounts there is an emergency close. If selling at the bid at the close of a minute would lose more than 2 times the planned loss, the lot is sold at that bid, and there are no more entries that day. A candle's low does not count. Both examples in section 4 have a planned loss above Rs 500, so the paper account would skip them.

**Planned loss** is what the lot would lose if the stop were hit 30 minutes later. An option model works it out, with volatility 0.5 points lower, the spread, a little slippage and all costs. The real loss can be larger, up to the whole premium.

## 7. How v2 will be judged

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

A sensitivity table and four comparisons are also reported: the opposite trade, v1's 1-minute trigger, an opening-range breakout, and results by type of level. None of them can change a rule or a verdict.

### 7.3 Gate 1: is the signal better than a random entry?

Each trade is compared with 1,000 random entries on other days. They have the same direction, stop distance and target, about the same time of day (within 15 minutes), and the same kind of day (gap or no gap, days to expiry).

| Verdict | Condition |
|---|---|
| INCONCLUSIVE | Fewer than 100 trades, 60 trade days or 120 days in the window |
| PASS | The whole 97.5% interval of the difference in spot R is above zero, and the p-value is 0.025 or less |
| FAIL | Anything else |

The interval is the range that chance leaves open. The p-value is the share of the random sets that do at least as well. The limit of 0.025 is 0.05 divided by 2, because two versions use the same data. That is a minimum correction. It does not cover the fact that v2 was designed after reading v1's report.

### 7.4 The final test: does the option make money after costs?

The first line that applies gives the verdict.

| | Condition on the test window | Verdict |
|---|---|---|
| 1 | Fewer than 100 trades, 60 trade days or 120 days | INCONCLUSIVE |
| 2 | Average net R is zero or less, or becomes so with spreads doubled | FAIL |
| 3 | The 97.5% interval of average net R is not wholly above zero | INCONCLUSIVE |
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
| Gate 1 FAIL | v2 ends |
| Gate 1 INCONCLUSIVE | No verdict. The test window stays closed. The 12-week paper run may go ahead, only to check the software |
| Final test FAIL | v2 ends |
| Final test INCONCLUSIVE | This is final. The test is not extended or repeated. The paper run may go ahead, only to check the software |
| Final test PROMISING FOR PAPER | The 12-week paper run. This is also the first condition in section 9 |

The paper run uses live prices and pretend orders. It never counts as evidence of profit.

## 8. The odds, published before the start

These figures come from made-up random price series with a known advantage added. No real result was used. A real market can behave differently.

**Gate 1** (368 trades). "Choppier" means that calm and wild periods alternate.

| True advantage over random entries, spot R | Chance of PASS | Chance of PASS, choppier market (315 trades) |
|---|---|---|
| None | 1.4% | 1.1% |
| +0.1 | 19% | 18% |
| +0.2 | 70% | 64% |
| +0.3 | 97% | 95% |

**Final test** (159 trades, modelled option prices, conditions 2 to 4 only)

| True advantage, spot R | PASS | FAIL | INCONCLUSIVE |
|---|---|---|---|
| +0.1 | 0% | 84% | 16% |
| +0.2 | 1% | 58% | 41% |
| +0.3 | 13% | 29% | 59% |
| +0.4 | 38% | 6% | 56% |
| +0.5 | 67% | 0% | 33% |
| +0.6 | 91% | 0% | 9% |

- **An advantage of about +0.2 spot R only breaks even** once modelled option costs are paid. With no advantage, the average is about -0.10 net R.
- The real chance of a PASS is slightly lower than the table says. The other conditions also apply, and at the train rate the test window should give about 150 setups, not 159.
- Unless the true advantage is about +0.5 spot R or more, a PASS is less likely than not. Before deciding, the student was told that a real advantage of +0.3 R passed only 13% of the time, and chose to go ahead.

## 9. Before any real money

v2 does not allow real money. The rulebook sets three minimum conditions, in this order:

1. The one final test ends in PROMISING FOR PAPER.
2. The 12-week paper run passes, with live spreads, fills and costs no worse than assumed.
3. A pilot trades one lot at a time. Its total loss limit is written down beforehand, and it is an amount the student can afford to lose completely. When that limit is reached, trading stops for good.

**Meeting all three does not show that money will be made.** A pass can be luck, and markets change. A bought option can lose its whole premium. Going live would be a separate decision by the student, with a new version of the rulebook.

## 10. Known limits

**What no program can prevent**

- The final test is locked by a file, `config/test_runs/test_2024-12-10_2026-07-02.lock`. A program cannot notice that this file was deleted, or that a copy of the project does not have it. It must be committed to git right after the test starts, and again when it ends. Beyond that, "once" is the student's promise.
- The files that record a Gate 1 PASS and the other steps are plain text. They could be written by hand.
- After a Gate 1 FAIL, the Stage 2 command still runs. "FAIL ends v2" is a promise too.
- No program calculates whether the 12-week paper run has passed.

**The data and the prices**

- The spreads are assumed. They have not been checked against real quotes. Half of the train setups have a stop within 13.9 points of the entry, so spreads and costs weigh heavily.
- Prices come from a public dataset on Hugging Face, not from the exchange. It has gaps.
- The option files are recognised by their names and sizes, not by their content.
- Some event dates rest on news coverage and not on an official page.
- The index file has no India VIX, so random entries are not matched on market nervousness.

**The method**

- The final test compares the average with zero, not with random entries.
- The settings that are new in v2 have no sensitivity run.
- The limit of 0.3 net R in line 4 is not a safeguard. In simulations, half the width was about 0.13.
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

## 12. Choices settled before the freeze

**Answered by the student on 22 December 2026**

| Question | Answer |
|---|---|
| Does the first sweep use a level up, even if it gives no trade? | Yes |
| How long do equal highs and lows last? | Their own session and 3 more, one use |
| May a 15-minute swing use bars from two neighbouring days? | Yes |
| Is a setup skipped in the minute in which a trade ends? | Yes |
| How often may the final test run? | Once ever. A crash before any result is the only exception |
| What about the 22 days with a missing option? | Skip them in every step |
| Go ahead, although a real advantage of +0.3 R passed only 13% of the time in simulations? | Yes, and publish the odds |

**Written down the way the tested code already works.** The student was not asked about these one by one, and approved them together with v2 on 22 December 2026.

| Detail | Rule |
|---|---|
| Session hours | 09:15 to 15:30. Earlier and later rows are ignored |
| Levels at the start of a window | Stage 1 and stability run train and validation as one stretch, so levels carry over. Stage 2 and the final test start with no levels |
| The 15-minute bar that confirms a new equal level | It does not count as the bar that clears an older level nearby |
| The 2-month blocks | They start on the first of the month: May and June 2021, then July and August 2021, and so on |
| The next minute opens too far away | With option prices, the entry is dropped (section 5) |

What may follow each verdict (section 7.6) and the conditions before real money (section 9) were approved in the same way.
