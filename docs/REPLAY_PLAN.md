# How the 200 replay trades will be judged

**Written on 23 December 2026, before any replay result was analysed.** No rule on this page changes afterwards.

## The question

Fixed rules for the author's method showed no edge (`RESULT_v3.md`, `SEARCH_v4.md`). A program takes every setup that fits, but a person picks. Do his picks do better than random entries, by enough to pay for the options?

## How the trades are made

The author replays old NIFTY days in a small tool, one 5-minute candle at a time. The dates and all later prices are hidden. He draws his own zones and chooses entry, stop and target. Every decision is saved and cannot be changed. He can move the stop closer, change the target or close the trade, as he would live.

## The rules

1. **One analysis, at 200 finished trades.** The first 200 count. No early look at the average, and no extension.
2. **Every trade is recomputed** from the 1-minute prices. If more than 2 trades do not match, the file is rejected.
3. **Money check.** The result of each trade in R, less the estimated option cost: 3.6 points / stop distance + 0.06 R. This is the lower of the project's two cost estimates.
4. **Skill check.** His entries, with his first stop and first target, against 1,000 random entries for each trade. The random entries have the same direction, stop distance and target, a similar time of day and a similar kind of day.

| Verdict | Condition |
|---|---|
| NOT SHOWN | The average after costs, or the average advantage over random entries, is zero or less |
| PROMISING | Both are above zero, and the whole 95% interval of the average after costs is above zero |
| UNCLEAR | Anything else |

## What follows

- **PROMISING:** his choices are written down as rules for a v4, which is tested on data that has not been used. It is not proof, and no reason to use real money.
- **NOT SHOWN or UNCLEAR:** no v4 is built from these trades.

## The odds, from made-up results

Chance of PROMISING with a 30-point stop. With 15-point stops the chances are lower.

| True average before costs | Chance |
|---|---|
| +0.2 R (about what the option costs) | 4% |
| +0.3 R | 20% |
| +0.4 R | 46% |
| +0.5 R | 78% |
| +0.6 R | 95% |

So 200 trades can only confirm a strong advantage. A small real one will probably end as UNCLEAR.

## Fingerprints (sha256)

- Replay tool: `c1bf3d5eb0142dcb361abab32b4c98da71ccd637607774326e3b5954323d802f`
- Analysis program: `f9bf5a762502eadac93d75cc04d0a82f4b0fe0b759c884f5b6b1e7a9a619a60d`. It contains details that would give the hidden dates away, so it is published after the analysis.
