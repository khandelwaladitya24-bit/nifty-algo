# Result of v1: too few trades for a verdict

After the previous day's high or low is swept and reclaimed, v1 waits for a 1-minute confirmation and then buys the at-the-money NIFTY weekly option.
Intraday only, one lot. The rules are in `docs/RULEBOOK_v1.pdf` and `config/rulebook_v1.json` (fingerprint `074c0db0951df911`).

Stage 1 ran once on real data on 22 Dec 2026 (NIFTY spot, train + validation, 24 May 2021 to 9 Dec 2024, 878 sessions).
R is profit or loss as a multiple of the planned risk on the trade.

| Series | Trades | Mean R | 95% interval |
|---|---|---|---|
| **`sweep_reclaim_v1`** | 36 | **-0.30** | -0.62 to +0.05 |
| B1 matched random entries | 36 | +0.05 | +0.01 to +0.10 |
| B2 opposite side (breakout) | 36 | +0.37 | -0.10 to +0.84 |
| B3 setup alone, no 1M trigger | 58 | -0.15 | -0.47 to +0.18 |
| B4 opening-range breakout (reference) | 570 | +0.06 | -0.06 to +0.17 |

- **Verdict:** Gate 1 needs at least 100 trades, so there is no verdict. v1 trades about 0.9 times a month, too rarely
  to ever get one. The evidence there is shows no edge.
- **Not run:** Stage 2 (option prices) and the test window (10 Dec 2024 to 2 Jul 2026), which is still unused.
- **Known gaps between the written rules and the code:** the engine also trades levels swept from the far side on gap
  days (16 of the 36 trades), and Stage 1 did not apply the no-trade calendar (1 trade; without it the mean is -0.37 R).
- **What the record shows:** the rules, calendars and data split were committed and tagged `rulebook-v1` in local git
  before the run. The repository was first uploaded to GitHub after it, so GitHub does not independently prove the order.

The report and all 36 trades are in `docs/stage1_reports/v1/`.
