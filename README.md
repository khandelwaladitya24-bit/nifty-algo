# nifty-algo: testing a NIFTY 50 options-buying strategy

The idea is a "liquidity sweep": NIFTY dips through a support or resistance zone and closes back, and I buy an option in the direction of the rejection. This project turns that idea into fixed rules and tests whether it makes money.

**It doesn't, at least not as fixed rules.** Four versions were tested on 3.5 years of 1-minute data. None beat random entries by more than luck explains, and none earned enough to pay for the options. Two later ideas, v6 and v7, failed as well, and so did a computer search through 551,568 versions.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/results_dark.svg">
  <img alt="Average result per trade before costs: v1 -0.30 R, v2 -0.07 R, v3 +0.06 R, v4 +0.04 R. Option costs need +0.29 to +0.43 R." src="docs/img/results_light.svg">
</picture>

| Version | What it trades | Trades | Average | Compared with random entries | Verdict |
|---|---|---|---|---|---|
| [v1](docs/RESULT_v1.md) | Previous day's high and low, with a 1-minute confirmation | 36 | -0.30 R | -0.35 R | Too few trades to judge |
| [v2](docs/RESULT_v2.md) | More levels, simpler entry | 395 | -0.07 R | -0.09 R | Fail |
| [v3](docs/RESULT_v3.md) | The way I trade it by hand: fair value gaps, swings, support and resistance, with the trend | 865 | +0.06 R | +0.04 R | Fail |
| [Search after v3](docs/SEARCH_v4.md) | 20 more variants on 2021 and 2022 | up to 1,279 each | up to +0.35 R | none passed the bar | None earned a test |
| [v4](docs/RESULT_v4.md) | My whole method, with my way of taking profit and trailing the stop, on 2023 and 2024 | 1,039 | +0.04 R | +0.01 R | Fail |
| [v6](docs/AFTER_v4.md) | The same idea, only with the trend, with wider stops, on 2021 and 2022 | 363 | +0.05 R | +0.03 R | Closed |
| [v7](docs/AFTER_v4.md) | Buy a call and a put in the morning, sell both at 15:00, on 2021 and 2022 | 380 days | -1.6% of the premium | not compared | Closed |
| [Big search](docs/AFTER_v4.md#the-big-search) | 551,568 combinations of entry, selection, stop and exit, on 2021 and 2022 | 238 (best one) | 99.7% lost after costs | best one no better than luck | Closed |
| [Daily candles](docs/DAILY_SWEEP.md) | The setup on daily candles of 16 indices, trailing stop, held up to 3 days, exam on 2005 to 2016 | 2,991 | +0.14 R | +0.08 R | Not shown: the edge barely covers the option's cost. One more round of changes did not help enough |

v5 is kept for a version built from my replay trades (see below).

R is the result of a trade divided by the risk planned for it. Results are before option costs. On real option prices, a trade with v3's stops needs about +0.3 to +0.4 R just to break even.

## How it was tested

- **Rules before results.** Each version was written down, tagged in git and given a fingerprint before it was run. For v2 and v3 the rules, and for v4 their fingerprint and the pass mark, were on GitHub first. After the run, nothing in that version could change.
- **Compared with luck.** Every trade is matched with 1,000 random entries with the same direction, stop and target, at a similar time of day.
- **Stricter with every try.** v1 had to clear a 5% error rate, v2 2.5%, v3 1.67% and v4 1.25%, because they share the same data.
- **A test period that is still sealed.** 11 Dec 2024 to 2 Jul 2026 (the window starts on 10 Dec in `config/`, and its first day is left out as a gap) can be run once in total, and only after a version passes the first gate. None did, so it has never been used.
- **Checked twice.** A second program, written from the rulebook text, gives the same trades for v2, v3 and v4. There are 222 automated tests, including tests that no signal uses future prices.

## What I learned

1. **Costs decide more than the entry.** With a 15-point stop, option costs eat about 0.35 to 0.60 R of every trade at today's index level. With a 45-point stop it is 0.15 to 0.27 R.
2. **Few trades can look like anything.** v1's 36 trades could have been read as a disaster or as bad luck. It took hundreds to see that there was simply no clear edge.
3. **More tries make a lucky winner more likely.** After v3, 20 further variants were tried on 2021 and 2022. The best-looking one owed its gain to 10 trades.
4. **The pattern also appears in noise.** v4's rules find 942 trades in real prices and 947 on average in random ones.

## What happens now

Fixed rules can't test my own judgement about which setups to take. So I'm replaying old days one candle at a time, with the future hidden, until I have 200 trades. How they will be judged was written down first: [docs/REPLAY_PLAN.md](docs/REPLAY_PLAN.md).

This is paper trading only. The code refuses live orders.

## The trader agent (new)

The versions above decide once and then wait. `agentic/trader.py` looks again every 5 minutes and can stand aside, enter, hold, tighten the stop, exit or reverse. On two periods it had not been tuned on it made a paper profit, but it **missed the pass mark written beforehand**: promising, not proven. Results, limits and commands: [docs/TRADER.md](docs/TRADER.md).

`agentic/desk.py` keeps it running day and night on paper: it can hold a trade overnight, follows world markets and headlines, and plans for the next open: [docs/DESK.md](docs/DESK.md). A third paper account buys at-the-money options on the same decisions; with its current size it emptied the account in both long tests: [docs/OPTIONS.md](docs/OPTIONS.md).

Setup and data: [docs/TRADER_SETUP.md](docs/TRADER_SETUP.md). Result files: [docs/trader_reports](docs/trader_reports).

## Where to look

| If you have | Read |
|---|---|
| 2 minutes | This page |
| 10 minutes | [Result of v4](docs/RESULT_v4.md) and [what came after it](docs/AFTER_v4.md) |
| 30 minutes | [Rulebook v3](docs/RULEBOOK_v3.md), the full pre-registered rules in plain English |
| An interest in the code | `smc_engine/` (signals), `algo/research.py` (the test protocol), `algo/option_risk.py` (option costs), `tests/` |

[Technical notes](docs/TECHNICAL_NOTES.md) cover the commands for real data, the data itself, the design decisions and the folder layout.

## Try it

This runs the whole test on made-up prices, so you need no data. The numbers mean nothing; it only shows that the machinery works.

```bash
pip install -r requirements.txt      # Python 3.10+
python -m pytest -q                  # 222 tests, 1 to 2 minutes
python -m algo.research stage1 --rulebook config/rulebook_v3.json --synthetic 900
```

## Credits

- **Data:** [`thetrademarkk/india-index-options-1m`](https://huggingface.co/datasets/thetrademarkk/india-index-options-1m) on Hugging Face, licensed CC BY-NC 4.0. The price files are not in this repository.
- **AI assistance:** built with Claude. The trading method and the approval of each version's rules before its run are mine. The code, tests and write-ups were produced with AI under my direction. The two background documents in `docs/reference` are my notes, edited and formatted with ChatGPT.

This is a student research project, not investment advice.
