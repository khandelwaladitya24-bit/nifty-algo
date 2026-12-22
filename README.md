# nifty-algo: NIFTY sweep-and-reclaim

One trading idea in three pre-registered versions, **paper trading only**. None of them showed an edge.

| Version | Status | Rulebook |
|---|---|---|
| v1 | Tested once on the index: inconclusive, leaning negative | `docs/RULEBOOK_v1.pdf` |
| v2 | Tested once on the index: **FAIL, no edge**. Rules on GitHub before the run (tag `rulebook-v2`) | `docs/RULEBOOK_v2.md` |
| v3 | Tested once on the index: **FAIL, no edge shown**. Rules on GitHub before the run (tag `rulebook-v3`) | `docs/RULEBOOK_v3.md` |

## v1 in short

After a previous-day high or low is swept and reclaimed, buy the ATM NIFTY weekly option.
Intraday only, long premium only, 1 lot. Every rule is in `config/rulebook_v1.json`, and
that file's hash is printed on every report. `docs/RULEBOOK_v1.pdf` explains the rules,
the research protocol and the gates (revision r3: the final merge of rulebook r2 and the Phase 1 rulebook r1).

The other strategies (`orb_buyer`, `smc_buyer`, sellers, spreads) are still in the repo,
but only as research benchmarks.

## Result of v1: inconclusive, leaning negative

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

## Result of v2: FAIL, no edge

v2 uses the same idea with more levels (15-minute equal highs and lows, and round numbers), enters at the close of the 5-minute setup
bar, and trades until 14:30. The rules were on GitHub before the run. Stage 1 covered the same 878 sessions as v1:

| Series | Trades | Mean R | 97.5% interval |
|---|---|---|---|
| **`sweep_reclaim_v2`** | 395 | **-0.07** | -0.21 to +0.07 |
| Matched random entries | 395 | +0.02 | 0.00 to +0.03 |
| **Difference** | 395 | **-0.09** | -0.23 to +0.05 |

- **Verdict:** Gate 1 FAIL (p = 0.914). An edge large enough to pay for option costs, about +0.2 R in simulations, is very unlikely.
- **v2 ends here.** Stage 2 and the final test were not run. The test window is still unused.
- **Details:** `docs/RESULT_v2.md`. Every trade: `docs/stage1_reports/v2/stage1_signals.csv`.

## Result of v3: FAIL, no edge shown

v3 writes down how the author trades by hand: a liquidity sweep on the 5-minute chart, only in the direction of the 15-minute trend.
The zones are 15-minute fair value gaps, swing highs and lows, support and resistance with three or more touches, equal highs and lows,
round numbers and the previous day's high and low. The rules were on GitHub before the run. Stage 1 covered the same 878 sessions:

| Series | Trades | Mean R | 98.33% interval |
|---|---|---|---|
| **`sweep_reclaim_v3`** | 865 | **+0.06** | -0.05 to +0.17 |
| Matched random entries | 865 | +0.02 | +0.01 to +0.03 |
| **Difference** | 865 | **+0.04** | -0.07 to +0.15 |

- **Verdict:** Gate 1 FAIL (p = 0.202). The average is slightly positive, but it could be chance, and it is below the +0.2 R or so that option
  costs need in simulations.
- **v3 ends here.** Stage 2 and the final test were not run. The test window is still unused.
- **Details:** `docs/RESULT_v3.md`. Every trade: `docs/stage1_reports/v3/stage1_signals.csv`.

### Running v2

To rehearse it on made-up data:

```bash
python -m algo.research stage1    --rulebook config/rulebook_v2.json --synthetic 900
python -m algo.research stage2    --rulebook config/rulebook_v2.json --synthetic 900 --window validation --stress
python -m algo.research stability --rulebook config/rulebook_v2.json --synthetic 900
python -m algo.research test      --rulebook config/rulebook_v2.json --synthetic 900 --confirm-single-run
```

On real data the order is: `windows` once (done, before the tag), then the rest. After the FAIL, everything below `stage1` stays unrun. SPOT is `../data/nifty_spot_1m.csv` and OPT is
`../data/hf/options/NIFTY`.

```bash
python -m algo.research windows     --rulebook config/rulebook_v2.json --spot SPOT --options OPT   # done once; do not repeat
python -m algo.research stage1      --rulebook config/rulebook_v2.json --spot SPOT                 # Gate 1. FAIL ends v2
python -m algo.research stage2      --rulebook config/rulebook_v2.json --spot SPOT --options OPT --window validation --stress
python -m algo.research stability   --rulebook config/rulebook_v2.json --spot SPOT --options OPT
python -m algo.research sensitivity --rulebook config/rulebook_v2.json --spot SPOT --options OPT   # reported only
python -m algo.research test        --rulebook config/rulebook_v2.json --spot SPOT --options OPT --confirm-single-run
```

- **The final test runs once in total,** whatever the rulebook version. It refuses to start without a Gate 1 PASS, stage 2 with
  stress tests, stability on option prices, and verified rows in `config/reference_data.csv`. A person must first read nine NSE
  circulars (section 11 of the rulebook).
- Commit `config/test_runs/` right after the test has started, and again when it has ended. That file is what locks the test window.
- No other command that looks for trades accepts days from 10 Dec 2024 to 2 Jul 2026.

## Start here

This folder is the whole project: code, the three rulebooks (`docs/RULEBOOK_v1.pdf`, revision r3,
`docs/RULEBOOK_v2.md` and `docs/RULEBOOK_v3.md`) and the two source documents (`docs/reference/`). Every other rulebook,
review and zip from earlier is superseded. The ORB-VWAP guide describes a different,
futures-based strategy and is parked; `orb_buyer` stays here only as benchmark B4.

To reproduce the v1 result (the calendars and the data split are already frozen, so do not run `windows` again):

1. **Get the data.** `python tools/get_hf_data.py`, then `python tools/hf_spot_to_csv.py`. The spot file's SHA-256
   should start with `d6b5150b7ce03313`.
2. **Check it.** `python -m algo.research qa --spot ../data/nifty_spot_1m.csv --options ../data/hf/options/NIFTY`
   writes `research/data_quality.md`.
3. **Run Stage 1.** `python -m algo.research stage1 --spot ../data/nifty_spot_1m.csv` writes
   `research/stage1_report.md`.

## Quick start

```bash
pip install -r requirements.txt          # Python 3.10+
python -m pytest -q                      # 211 tests, 1 to 2 minutes

# rehearse the whole protocol on a random walk first (meaningless numbers, real plumbing)
python -m algo.research stage1 --synthetic 900

# v1's protocol, in order (done up to stage1; v1 stops there, and the test window is kept for v2)
python -m algo.contracts build --bhavcopy BHAV_DIR                      # NSE bhavcopies -> config/contracts_nifty.csv
python -m algo.research qa          --spot nifty_spot_1m.csv --options OPT_DIR
python -m algo.research windows     --spot nifty_spot_1m.csv --options OPT_DIR   # ONCE: freezes the split
python -m algo.research stage1      --spot nifty_spot_1m.csv                     # Gate 1 (spot only)
python -m algo.research stage2      --spot nifty_spot_1m.csv --options OPT_DIR --contracts config/contracts_nifty.csv --window validation --stress
python -m algo.research sensitivity --spot nifty_spot_1m.csv --options OPT_DIR --contracts config/contracts_nifty.csv
python -m algo.research stability   --spot nifty_spot_1m.csv --options OPT_DIR --contracts config/contracts_nifty.csv
```

Every research command writes a report to `research/` and appends a row to
`research/variants.csv`. The `test` command runs the untouched window **once in
total** (a lock file refuses a second run, whatever the rulebook), and refuses while any reference row
in force during that window is unverified.

## Revision r3 (final): what the merge with the Phase 1 rulebook added

| Rule | What the engine does | Code |
|---|---|---|
| Special sessions | A session with fewer than 300 1-minute bars (Muhurat, short special sessions) sets no PDH/PDL; the last regular session's levels are used. List special-session dates in `config/event_days.csv` so they are not traded | `smc_engine/liquidity.py` |
| One deadline | CHOCH, FVG **and** the retest close must all come within 30 minutes of the 5M setup close | `playbook._step` |
| B3 benchmark | B3 is now the sweep-reclaim alone (enter at the 5M setup close, same stop, target and time stop), which tests whether the 1M confirmation adds anything. The ORB rule moves to B4, reported only | `research.setup_only_trades` |

Where the Phase 1 rulebook r1 and r2 made different but equally valid choices (retest rule, swing tie rule,
entry reference, trades per day), r3 keeps r2's, the ones the engine and Stage 1 already use.

## What changed after the senior review (rulebook r2)

| Review point | What the engine does now | Code |
|---|---|---|
| Rejection wick undefined | Long at PDL: `L5 <= PDL - 1` and `C5 > PDL` and `(min(O5,C5) - L5) / (H5 - L5) >= 0.35`; mirror image at PDH | `playbook._rejection` |
| FVG undefined | Bullish: `L(c3) - H(c1) >= m`, zone `[H(c1), L(c3)]`; bearish: `L(c1) - H(c3) >= m`. Exists only from the close of c3 | `smc_engine/zones.py` |
| Swing look-ahead | A 1M swing is usable only after its 2nd right-hand bar has closed; tested by prefix invariance | `structure.py`, `test_no_lookahead.py` |
| Touch or close inside? | **Touch and hold**: a later bar touches the zone, doesn't reach the stop, doesn't close beyond the far edge; decided at that bar's close | `retest_mode="close_confirm"` |
| ATR unspecified | Wilder ATR(14) on 1M spot; the first bar of a session uses H − L (overnight gap excluded) | `smc_engine/bars.ATR` |
| Hardcoded expiries and lots | Dated **contract master** from NSE bhavcopies (or the option data's own listing); no master for a date means no trade | `algo/contracts.py` |
| Entry spot reference | The retest bar's close; stop and target are fixed spot levels from it. Spot at fill is logged as slippage, never used to move levels. Pending entry cancelled at 0.5R or if the stop is touched | `engine.check_pending_entries` |
| Delta-based risk | **Full revaluation** at the stop (Black-76 on the option's own IV): 30 min of decay, −0.5 vol pt IV shock, half spread and 2 ticks of slippage on exit | `algo/option_risk.py` |
| Spread not × quantity | Every per-unit amount × quantity, plus round-trip costs; tested | `option_risk`, `test_full_revaluation_...` |
| Risk too aggressive | Research account Rs 2,00,000 (every signal 1 lot); paper account 0.25% a trade, 0.5% a day, premium-at-risk cap Rs 15,000, emergency flatten at 2× planned loss; **live disabled** | `rulebook.accounts`, `RiskGuard` |
| Planned vs maximum loss | Both computed and journaled per trade; maximum = premium × qty + costs | `OptionRisk.as_dict` |
| Futures ≠ spot | A file with volume, OI or FUT in the name/symbol is refused as the signal series (`--futures-proxy` runs it as a labelled separate variant) | `research.futures_signs` |
| 1-minute option quotes | `minute_conservative` fills: next minute, at the ask of the worse of decision close and next open. The 2 s / 15 s order logic is tested only on **recorded** quotes | `paper.py`, `recorder.py` |
| History is 1–3 years | Windows are computed from the days your spot and option data both cover, then frozen. Under 400 days: 70/30 train/validation and the paper period is the test | `research windows` |
| 81-variant grid | Replaced by 8 one-at-a-time sensitivity runs, reported but never used to pick values | `research sensitivity` |
| One random sample | 1,000 matched random replications (direction, time ±15 min, gap day, DTE bucket, VIX tercile, same stop and target) | `research.matched_random` |
| Stop and target in one minute | Stop first. Spot R: a minute that opens through the stop exits at that open. Options: the stop sells at the minute's lowest bid | `event_study.r_bracket`, `positions.py` |
| No minimum sample | Under 100 trades or 60 trade days (50 / 40 in the test) the verdict is INCONCLUSIVE whatever the numbers say | `research.sample_check` |
| Secondary sources | `config/reference_data.csv`: each row has a secondary source, the official document to check, and a `verified` flag; the test refuses unverified rows | `algo/reference.py` |
| Rs 7,000 live allowance | Removed. `LiveRunner` refuses any broker except the paper broker | `live.py`, `run.py` |
| Retained controls | Unique client order ids; position reconciliation every 60 s; feed-loss flatten; manual `KILL` file; hash-chained audit log | `oms.py`, `live.py`, `audit.py` |

### What the paper limits mean in practice

At 0.25% of Rs 2,00,000 the planned loss per trade is capped at Rs 500. One lot is 65
units, and the full-revaluation planned loss of an ATM lot is usually more than that,
even at a short stop. On the synthetic rehearsal only 2 of the 15 validation and test
trades would have fit. So, as the rulebook doc says, the **forward paper period runs
the research sizing**: every signal trades 1 lot (with fake money), and each trade
records whether the Rs 500 / Rs 1,000 limits would have allowed it
(`paper_budget_share` in the reports). `--account paper` replays with the limits
enforced, to show what the budget-constrained account would have done.

## Data you need

| Data | Why | Notes |
|---|---|---|
| NIFTY 50 **spot index** 1-minute OHLC | Levels and signals | Not futures. Optional `vix` column (India VIX) |
| NIFTY option 1-minute candles | Option prices | A file, or a directory with one file per expiry (date in the name) |
| NSE F&O bhavcopies, one per trade date | Contract master: expiries, strikes, lot sizes | UDiFF files (from Jul 2024) carry the lot size; older ones get it from `reference_data.csv` |
| Recorded live quotes (from paper day 1) | Testing the 2 s / 15 s order logic | `QuoteRecorder` writes them; `replay_recorded()` replays them second by second |

### Data used for v1

Historical NIFTY 50 spot and option 1-minute candles come from the Hugging Face dataset
[`thetrademarkk/india-index-options-1m`](https://huggingface.co/datasets/thetrademarkk/india-index-options-1m),
licensed **CC BY-NC 4.0** (non-commercial use, credit required). `tools/get_hf_data.py` downloads it
to `../data/hf/`, and `tools/hf_spot_to_csv.py` writes the spot CSV (`../data/nifty_spot_1m.csv`, SHA-256 prefix `d6b5150b7ce03313` for v1). Coverage: 1,258 spot sessions (24 May 2021 to 2 Jul 2026) and 267 weekly expiries.
It has no bid/ask, so spreads are modelled. Without bhavcopies, the contract master is derived from the
contracts present in the option data, with lot sizes from `config/reference_data.csv`.

Option columns may be named `ts`/`timestamp`/`datetime` (bar start, IST), `expiry`,
`strike`/`strike_price`, `right`/`option_type` (CE/PE or CALL/PUT), `open`, `high`,
`low`, `close`. Bid and ask are **modelled** around each candle (`sim_rel_spread`,
`sim_min_spread`); calibrate them from your recorded quotes.

## Pre-registration checklist for `rulebook-v1` (tagged 22 Dec 2026)

- [x] Fill `config/event_days.csv` (RBI policy, Budget, election-result dates, special sessions, data gaps).
- [x] Fill `config/nse_holidays.csv` (the `qa` report lists weekdays missing from your data).
- [ ] Check every row of `config/reference_data.csv` against the official document named in it; set `verified=yes`. (Needed before the locked test, not before Stage 1.)
- [x] Contract master: derived from the option data (or `python -m algo.contracts build --bhavcopy BHAV_DIR`).
- [x] Run `windows` once and commit `config/windows_v1.json`. Never edit it.
- [x] Commit and tag `rulebook-v1` (commit `c93859e`, rulebook hash `074c0db0951df911`).

## Paper trading on live data

Implement `algo/brokers/live_template.py` for your broker's **market data** (orders stay
on the paper broker). The quickest route is [OpenAlgo](https://github.com/marketcalls/openalgo), which gives one REST/WebSocket API across most Indian brokers, so the adapter only has to translate its quotes. Feed spot ticks and ATM ± 3 option quotes into a `QuoteCache`:

```python
rb = Rulebook.load()
cfg = rb.algo_config("research", live=True)       # every signal, 1 lot, paper limits recorded per trade
eng = build_engine(cfg, ["sweep_reclaim_v1"], quotes=cache, rulebook=rb,
                   contracts=ContractMaster.from_path("config/contracts_today.csv"))
AuditLog(eng.bus, "audit")                          # verify later: python -m algo.audit verify audit/<day>.jsonl
LiveRunner(eng, feed, quote_cache=cache, recorder=QuoteRecorder("record")).run()
```

`LiveRunner` reprices every 2 s and times entries out after 15 s. It stops new entries
when the feed is stale for 10 s and flattens after 30 s with a position open. It
reconciles positions every 60 s (two mismatches in a row halt new entries), and it
flattens and halts if a file called `KILL` appears.

## Layout

```
config/       rulebook_v1.json, rulebook_v2.json, rulebook_v3.json, windows_v1.json (frozen split; v2 and v3 use the same), reference_data.csv,
              event_days.csv, nse_holidays.csv, no_trade_v2.csv (extra no-trade days, v2 and v3)
docs/         RULEBOOK_v1.pdf (r3), RULEBOOK_v2.md, RULEBOOK_v3.md, RESULT_v2.md, RESULT_v3.md, stage1_reports/ (reports and trades), SMC_EVENT_STUDY.md, reference/ (playbook, framework)
smc_engine/   SMC detectors, the signal pipeline, event study (r_bracket)
algo/         rulebook · strategies/sweep_reclaim · engine · risk · option_risk · oms · positions
              contracts (master) · reference (dated rules) · hist_quotes · recorder · audit · live
              research (qa/windows/stage1/stage2/sensitivity/stability/test) · stats · dataqa
tests/        211 tests: look-ahead, every rulebook rule, risk maths, live timing, kill switches, gates
example_output/  reports from a synthetic rehearsal, to show the format
```
