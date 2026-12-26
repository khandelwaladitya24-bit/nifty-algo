# A stop on the option's own price

**Paper money only.** Code: `agentic/stops.py`. Plan, written before any run: `config/trader/options_grid_v5.json`. Result: `config/trader/options_v6_frozen.json`. **Not switched on in the desk.**

**Why.** The 12 biggest losses of 2024 (up to Rs 2,00,000 per trade) each took 50% to 67% of the money in the trade. The stop sits on NIFTY; near expiry an at-the-money option loses more than half its price before NIFTY gets there.

**What was chosen on dev (June 2022 - 1 December 2023):** sell once the option is 30% below its buy price. Six rules were compared; four met the loss condition, this one had the best Sharpe of the four.

| Rs 2,00,000 in every trade | Dev, before | Dev, new | Validation, before | Validation, new |
|---|---|---|---|---|
| Worst trade | -Rs 1,32,484 | -Rs 87,845 | -Rs 1,32,095 | -Rs 82,995 |
| Ten worst days, average | -Rs 1,10,296 | -Rs 75,730 | -Rs 1,14,369 | -Rs 76,136 |
| Net | +Rs 5,05,938 | -Rs 478 | +Rs 13,95,155 | +Rs 3,96,402 |

- **Smaller losses: passed. Ready for real money: failed** (daily net, 95% interval -Rs 9,981 to +Rs 14,625).
- A real Rs 2,00,000 account with the new stop was emptied in 2023 and in 2024.
- **Trade size cuts the biggest loss far more.** Existing stops, 3% of the balance at risk (at most Rs 6,000): worst trade of 2024 -Rs 10,962, end balance Rs 3,08,013; 2023 ended at Rs 1,86,368.

**Trailing stops checked.** All 254 agent trades and 114 trades of the rejection setup in 2024 were replayed from raw NIFTY minutes with separate code: every level, every exit minute, no differences. The trailing works as written. But a stop at break-even on NIFTY is not break-even on the option: of 25 trades closed by the agent's moved stop, 14 lost money.
