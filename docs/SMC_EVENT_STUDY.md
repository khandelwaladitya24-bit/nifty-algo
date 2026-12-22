# nifty-smc — your SMC playbook as testable code

A causal, bar-by-bar Python engine that turns the *Nifty 50 SMC Intraday Option
Buying Playbook* into detectors and signals, plus an event study that measures
whether each piece actually predicts NIFTY's next move.

Everything here runs on **NIFTY spot 1-minute OHLC**. Options (delta, theta, IV,
costs) come in the next layer — first we find out whether the spot signals have
any edge at all.

## Quick start

```bash
pip install numpy pandas pytest          # Python 3.10+
python -m pytest -q                      # 29 tests, ~5 s

# your data (the file must end before 10 Dec 2024: later days, up to 2 Jul 2026, are the untouched test window and are refused)
python -m smc_engine.event_study --data nifty_1m.csv --out results

# no data yet? run the whole pipeline on a random walk (no edge by construction)
python -m smc_engine.event_study --synthetic 250 --out results_rw
```

Output in `--out`: `report.md` (read this first), `summary_signals.csv`,
`funnel.csv`, `summary_events.csv`, `signals.csv`, `events.csv`.
`example_output/smc_event_study_random_walk.md` shows the format. Its numbers come from
random data, so they mean nothing about the market.

### Data format

CSV with `datetime` (or `date` + `time`), `open`, `high`, `low`, `close`, in IST.
A bar stamped 09:15 must cover 09:15:00–09:15:59. If your vendor stamps bars by
their end time (first bar = 09:16), add `--timestamp-is-end`. Get this wrong and
every result is shifted by a minute.

## Layout

| File | What it does |
|---|---|
| `smc_engine/config.py` | every parameter, defaults from the PDF; my translations are marked `TRANSLATED` |
| `smc_engine/bars.py` | CSV loader; 5M/15M/1H bars built from 1M with no look-ahead; ATR; SMA |
| `smc_engine/structure.py` | swing points (confirmed n bars late), BOS / CHOCH, leg origin |
| `smc_engine/zones.py` | FVGs, order blocks, breaker blocks |
| `smc_engine/liquidity.py` | PDH/PDL, EQH/EQL, round numbers; sweep vs breakout |
| `smc_engine/fib.py` | single-swing Fib grid with your 3 re-anchoring rules (state machine) |
| `smc_engine/playbook.py` | the 6-step pipeline → `setup_confirmed` → 1M trigger → `signal` |
| `smc_engine/event_study.py` | forward returns, baselines, R outcomes, funnel, report, CLI |
| `smc_engine/synthetic.py` | random-walk generator (the "lie detector") |
| `tests/` | unit tests per detector + look-ahead tests |

## How the playbook maps to code

| Playbook | Code definition |
|---|---|
| Swing high/low | high ≥ 2 bars before and > 2 bars after; usable only once those 2 bars close |
| BOS / CHOCH | candle **close** beyond the last confirmed swing; CHOCH = first break against trend |
| FVG | candle 3 low > candle 1 high (bull); min size 0.1×ATR; known at candle 3 close |
| Order block | last opposite candle at/before the leg origin, only if the leg had a body ≥ 1×ATR |
| Breaker | OB that price closed through; polarity flips; first retest from the other side |
| EQH / EQL | two separate 15M swings within 8 pts, nothing beyond them in between |
| Sweep (Judas, stop hunt) | wick ≥ 1 pt beyond the level, body closes back |
| Breakout | body closes beyond the level |
| Fib grid | 1.0 = origin of the structure-breaking leg; 0.0 follows new extremes until an opposing 15M close locks it; rules 1/2/3 exactly as the PDF |
| Step 3 location | A `fib_pullback`: price in 0.5–0.65, above 0.786, with 15M OB/FVG/SMA overlap · B `sweep_reclaim`: 5M sweep of PDH/PDL/EQH/EQL · C `breakout_retest`: 15M close through a level then a 5M retest that holds |
| Step 4 5M confirm | close back out of the zone / back across the level, with a rejection wick ≥ 35% of the bar |
| Step 5 1M trigger | 1M close beyond the last unbroken micro swing (CHOCH) → 1M FVG within 3 bars → limit entry on the FVG retest |
| Step 6 stop | reaction wick ± 2.5 pts |
| Go / no-go | 09:30–11:30 any setup; 14:45–15:15 continuation setups only; stop 3–40 pts; R:R ≥ 2 to the nearest obstacle (Fib 0.0, PDH/PDL, EQH/EQL, opposing 15M OB/FVG, 200 SMA); 15-min cooldown |

### Interpretation choices the PDF doesn't settle

These are the decisions most likely to differ from how you read a chart. Check
them against a few of your own past trades:

1. **Fib lock**: the PDF locks 0.0 after an opposing 15M close *and* a 5M CHOCH. The code locks on the 15M close alone.
2. **0.382–0.5 pullbacks** are treated as shallow, so rule 1 applies.
3. **"Clear rejection wick"** = wick ≥ 35% of the 5M bar's range. Candle colour is not required (`require_trend_colored_body`).
4. **Micro swing for the 1M CHOCH** = the latest 1M swing (2 bars each side) from the last 30 minutes that was still unbroken at the 5M confirmation. If there isn't one, the 5M confirmation bar's extreme is used.
5. **Fill model**: a limit order at the FVG edge fills if a 1M bar trades through it. If the bar opens beyond it, the fill is at the open.
6. **Exits**: the event study uses a plain 2R bracket. Partial booking, breakeven and the 5M trailing stop belong in the backtester (next step).
7. **"Reduce size before Tuesday expiry / RBI"** isn't modelled. The weekday is recorded on every signal so you can split results by it.

## Look-ahead protection (why you can trust the numbers)

* **Design**: the engine only ever sees completed bars. Every event carries `available_at` (when it could be known), and forward returns are measured from that instant.
* **Prefix invariance test**: re-running the engine on data cut off at time T must reproduce exactly the events up to T. Any detector that peeks ahead fails this.
* **Random-walk null test**: on pure noise, no event type may show a forward return with |t| ≥ 4 (6 seeds were checked; all averaged |t| < 0.8).
* **Test of the test**: a planted leak, and separately all events stamped 5 minutes early, are flagged with t-stats of 6–10.

If you change a detector, rerun `pytest`. If the prefix test fails, you've introduced look-ahead.

## Reading the report

* **Section 1, full signals**: `p_2R_first` vs `random_p_2R`. With a 2R target, the break-even win rate is 33%. `random_*` takes the same clock minute, same direction and same stop on other days. If your signals don't beat that, the entry adds nothing.
* **Section 2, funnel**: where setups die (no 1M FVG, stopped before entry, R:R too low...). The biggest loss in the funnel is the rule worth questioning.
* **Section 3, building blocks**: `edge60` = signed 60-minute move minus the same-time baseline. Ignore |t| < 3. With ~35 event types, a couple will look good by luck.

Sample size is the real constraint. If the full playbook gives fewer than ~100 signals in your data, test its layers (section 3) instead of trusting the headline.

## Ablation recipes

Each run changes one thing. Compare section 1 and the funnel against the default run.

```bash
run() { python -m smc_engine.event_study --data nifty_1m.csv "$@"; }
run --out r_default
run --out r_fib_only        --set "setups_enabled=('fib_pullback',)"
run --out r_sweep_only      --set "setups_enabled=('sweep_reclaim',)"
run --out r_retest_only     --set "setups_enabled=('breakout_retest',)"
run --out r_no_confluence   --set fib_requires_confluence=False
run --out r_all_day         --set "entry_windows=(('09:30','15:15',('fib_pullback','sweep_reclaim','breakout_retest')),)"
run --out r_htf_aligned     --set require_htf_alignment=True
run --out r_green_candle    --set require_trend_colored_body=True
# robustness: an edge that vanishes when you nudge a number was never there
run --out r_fib_shift_up    --set "fib_defense=(0.55,0.70)"
run --out r_fib_shift_down  --set "fib_defense=(0.45,0.60)"
run --out r_wider_stop      --set stop_buffer_points=5.0
```

## Next steps

1. Get 3–5 years of NIFTY 1-minute spot data and run the defaults **before changing anything**.
2. Split the data in time: decide all settings on the first 60–70%, then run once on the rest.
3. Options layer: map each signal to the ATM weekly option at entry time (Tuesday expiry, lot 65), with option prices, spread and the full cost model.
4. Backtester with your real exits: partial at 2R or the first pool, breakeven, 5M trail, and a 15M close past 0.786.
