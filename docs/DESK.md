# The desk: a paper trader that never clocks off

**Paper money only.** Accounts marked as real money are refused, and nothing here can send an order to a broker.

```bash
python -m agentic.desk run          # leave it on: days, nights, weekends
python -m agentic.desk run --ai     # the same, and an AI reads the news (paid Claude API calls)
python -m agentic.desk once         # one look at the world now
python -m agentic.desk status       # accounts, carried trades, warnings
```

The computer must stay on and awake. After a stop, the desk finishes missed sessions from saved prices (Yahoo keeps 7 days) and marks them `late`.

## What it decides by itself

| When (IST) | Decisions |
|---|---|
| 09:45 - 15:10, every 5 minutes | Stand aside, enter, hold, tighten, exit, reverse ([TRADER.md](TRADER.md)) |
| 15:15 | Close the trade, or hold it overnight if the trend is still strong |
| 15:30 - 09:15, every 30 minutes, also on weekends and holidays | Reads the world, updates its forecast of the next open and its plan for a carried trade |
| 09:15 | Keep or close the carried trade |
| Any time | Raise a warning that stops new trades on one side or closes a trade |

NIFTY cannot be traded while it is shut. A decision made at night is carried out at the open.

## What it knows

- **Prices:** NIFTY every minute.
- **World:** US S&P 500 and Nasdaq futures, US volatility and 10-year yield, dollar, rupee, Brent crude, gold, Nikkei, Hang Seng, and the New York prices of an India fund, HDFC Bank, ICICI Bank and Infosys.
- **News:** headlines from Economic Times, Mint, RBI, CNBC and Google News. Without `--ai` they are only counted. No program can know every factor.

**Warnings only protect.** They come from sudden world moves (for example the S&P future down 1% within an hour closes longs), from the AI news reader, or from a file named `KILL` in the project folder. The AI may block or close; it cannot open, size or predict a trade. The limits for sudden moves are judgement, not tested: there is no free history for them. To resume after `KILL`, delete the file; its warning lasts up to a day.

## Relive a past day in about a minute

```bash
python -m agentic.simulate                          # the last finished session, as fast as possible
python -m agentic.simulate 2026-12-24 --minutes 3   # the same, slowed down so you can follow it
```

A virtual clock runs from 09:00 to 15:30 and gives the agent only candles that had closed by then. The desk's own accounts are not touched. News is left out: feeds only hold current headlines. Yahoo keeps 1-minute prices for about 7 days, so only recent days work.

## Three paper accounts

| | main | free | options |
|---|---|---|---|
| Trades | One futures lot | One futures lot | Buys at-the-money calls or puts with the full Rs 2,00,000 ([OPTIONS.md](OPTIONS.md)) |
| Holds overnight | Longs with a strong trend | Longs and shorts with a strong trend | Never |
| At the open | Always closes | Decides from what happened overnight | Nothing to decide |
| Why | Best on dev | The freer idea, to be judged forward | The owner's choice |

## What research says

Plan: `config/trader/trader_grid_v3.json`. Seven rules were compared on dev (41 configurations in total with v1 and v2).

- **The night explains the opening gap** (correlation 0.71 on dev) **but not what follows** (0.01 with the move from the open to 15:15). By 09:15 the news is in the price. It is worth having a position before the news, not trading after it.
- So the freedom to decide at the open did not beat simply closing at the open.

| One futures lot, after costs | Dec 2023 - Dec 2024 | 15 Oct - 24 Dec 2026 |
|---|---|---|
| Without holding overnight | Rs 1,10,184 | Rs 73,552 |
| **main** | **Rs 1,88,330** | **Rs 81,580** |
| Holding adds, R per day (95% interval) | +0.10 (+0.03 to +0.18) | +0.02 (-0.10 to +0.15) |
| Nights held | 44 | 6 |
| free | Rs 1,53,704 | not run |

**The pass mark for holding overnight was met on the first period.** Read it with care:

- **Second look.** Both periods had been opened for v2. Only days after 24 December 2026 are fresh.
- **Mostly the market, not skill.** NIFTY rose 0.15% on an average night in that period; on held nights it rose 0.22%. In a market that falls overnight this gain would turn into a loss.
- **Stops do not work at night.** The worst night cost Rs 8,170 in that period and Rs 12,007 on dev. A crash could cost many times that, and a gap is booked in full.
- **Futures cost something to hold.** Fills use the index. At an assumed 0.03% a night, holding would have cost about Rs 11,000 of the Rs 77,000 made overnight.

## Memory and records

`research/desk/state.json` holds the accounts, `log_*.jsonl` every decision in a sealed chain, `ai_news.jsonl` every AI answer. Judge the desk after at least 60 new sessions.
