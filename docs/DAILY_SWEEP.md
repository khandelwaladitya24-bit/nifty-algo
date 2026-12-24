# The same setup on daily candles

**Result: not shown.** On daily candles the setup, with a trend filter and a trailing stop, beat random entries by 0.08 R a trade. This held on years that had not been used before. But almost all of it goes to the cost of the option, so it is not worth trading.

R is a trade's profit or loss as a multiple of its planned risk. "Edge" is the average R minus that of random days in the same market, with the same direction, stop and exit and similar volatility.

## Why daily candles

All [intraday versions](AFTER_v4.md) lost to option costs of about 0.2 to 0.35 R a trade. A daily stop is much wider, so a bought option held for one to five days costs only about 0.03 to 0.08 R, measured on NIFTY options of 2021 and 2022. Daily prices also exist for many markets, which gives thousands of trades instead of hundreds.

## How it was done

- **Prices:** daily candles of 16 stock indices, among them NIFTY from 2007.
- **Development, to 2003, without India:** 144 versions of the rules, then rounds of changes, each with a written reason first. One change of three was accepted, a stop trailed to each day's low.
- **Exam, 2005 to 2016, all markets:** one locked version, one run on 24 December 2026.
- **A version had to trade at least 12 times a year,** or buying options with this setup would have been called impossible. That limit was set before any result.
- The plan, the pass marks and the program were fixed first, and a second worker rebuilt the calculations with the same results. The plan was not published on GitHub before the run.

## Results

| | Development, to 2003 | Exam, 2005 to 2016 |
|---|---|---|
| Trades | 1,809 | 2,991 |
| Edge over random days (90% interval) | +0.083 R (+0.023 to +0.147) | **+0.081 R (+0.021 to +0.141)** |
| Cost of the option, estimated | 0.062 R | 0.064 R |
| Edge minus cost, for a year of 15 trades | +0.3 R | **+0.25 R** |

A pass needed the lower limit of the edge above the cost and at least 3 R a year after costs. Neither was reached.

- **NIFTY alone:** +0.08 R on 149 trades, too few to say anything by itself.
- **The edge shrank:** +0.12 R in 2005 to 2010, +0.04 R in 2011 to 2016.
- **The sweep alone shows nothing.** Without the trend filter and the trailing stop the edge was -0.02 R in both periods. The trend alone does not explain it either: a later count on the same years, against random days in the same trend, still gave an edge of about 0.05 to 0.1 R. It takes both, the sweep and the trend.

## A second attempt, ended after one round

The plan had closed the idea after the exam. I still wanted to try to improve the one result that had repeated, so this counts as a second attempt, with a stricter pass mark and no third exam. All years to 2016 were used as development data this time. Prices of 14 markets from 2017 on were kept unread for one last exam, to be opened only if the improved version earned at least 3 R a year after costs.

Four AI workers looked for improvements in entry, exit, option cost and in what losing trades have in common. Limits were set before anything was run: a gain of at least 3 of its own standard errors, better or equal in three of four periods, and an end after round 1 unless the new version earned 1.5 R a year.

| Version | Trades a year | Edge | Edge minus option cost | A year | Gain, in standard errors | Decision |
|---|---|---|---|---|---|---|
| As in the exam | 16 | +0.084 R | +0.020 R | 0.3 R | | |
| Stricter entry | 12 | +0.134 R | +0.065 R | 0.8 R | 1.8 | Rejected |
| Held up to 5 days | 16 | +0.112 R | +0.037 R | 0.6 R | 1.5 | Rejected |

- **Cost:** no other contract was clearly cheaper than the weekly at-the-money option. Without any cost the bot would earn 1.3 R a year.
- **Losing trades:** 77 ways to skip trades were looked at. The best did no better than luck.
- **The last exam was not opened.** The prices from 2017 on stay unread.

Both changes looked better in all four periods, so they may help a little. But they were picked after looking at the same trades, and even at face value they earn about a quarter of what was needed.

## Checked again, and closed

On 24 December 2026 the version of the exam was recomputed in other ways on the same years. Without its stops the edge disappears, and from 2011 to 2016 it does not pay the cost of a NIFTY future either. The idea is closed.

## Limits

- The rules can be coded in more than one way. A second programmer who had only the words found about half of the same trades. The result holds for this version only.
- Markets move together, so the trades are worth fewer independent ones. The interval takes this into account.
- Many old index files contain invented opening prices. Entries are at the close for that reason.
- Option costs are measured on two calm years.

The work was done with AI workers under the author's direction. No person outside the project has repeated it.
