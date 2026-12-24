# Results of the paper trader

Written by the programs, copied here unchanged. They hold totals only, no price data and no list of trades by date, except the replay of 24 December 2026.

| File | Made by | Holds |
|---|---|---|
| `exam_validation_*.json`, `exam_forward_*.json` | `agentic.trader exam` | Futures trader ([TRADER.md](../TRADER.md)) |
| `check_7a26d78313f0e724.json` | `agentic.overnight check` | Holding overnight ([DESK.md](../DESK.md)) |
| `check_options_v1.json` | `agentic.options check` | Options 100 points in the money, one lot |
| `check_options_v2.json` | the same | At the money, one lot |
| `check_options_v3.json` | the same | At the money, 3% risk per trade, target |
| `check_options_v4.json` | the same | At the money, Rs 2,00,000 per trade ([OPTIONS.md](../OPTIONS.md)) |
| `simulation_2026-12-24.jsonl` | `agentic.simulate 2026-12-24` | Every decision of the three paper accounts that day |
