# The options account

**Paper money only.** Options are bought, never written. Code: `agentic/options.py`, `agentic/broker.py`. Instrument: `config/instruments/nifty50_options_v3.json`.

Entries and reversals are decided on NIFTY exactly as for futures ([TRADER.md](TRADER.md)). The purchase, the stop, the target and the size differ:

| Decision | Purchase |
|---|---|
| NIFTY expected to rise | At-the-money calls |
| NIFTY expected to fall | At-the-money puts |

- **Strike:** the multiple of 50 nearest to NIFTY. **Expiry:** the nearest one after today.
- **Exits:** the stop is a level on NIFTY, not on the option. Reversal and 15:15 work as for futures. Never held overnight.
- **Fills:** the next minute at the higher of two prices plus half a modelled spread and two ticks; stops at the minute's low. Dated lot sizes and charges.
- **Limits:** premium between Rs 20 and 600. Orders above 1,755 units pay brokerage for each order.
- **Planned risk:** the fall to the option's Black-76 value at the first stop, plus charges. The premium paid is the most a trade can lose, apart from charges.

It runs as a third account in `python -m agentic.desk run` and in `python -m agentic.simulate`.

## Size, stop and target now in use

`config/trader/options_grid_v4.json`, frozen in `options_v5_frozen.json`.

- **Size:** up to Rs 2,00,000 of premium in every trade, or what is left in the account (owner's instruction, 25 December 2026). This replaced a 3% risk rule and a Rs 30,000 cap. The Rs 6,000 daily loss limit only stops new trades after a loss.
- **First stop:** 0.3 of the average daily range, on NIFTY.
- **Trailing:** once the best close is 1 R in profit, the stop moves to break-even. Closer trailing (0.75 or 1 R behind the best close) was compared and not picked.
- **Target:** sell everything at 2.5 R.

## Results with Rs 2,00,000 in every trade: FAILED

| After costs | Jun 2022 - 1 Dec 2023 | 4 Dec 2023 - 9 Dec 2024 |
|---|---|---|
| **Real account, starting with Rs 2,00,000** | **Rs 1,291 left** | **Rs 1,388 left** |
| New stop rules, money refilled for every trade | +Rs 6,33,376 | -Rs 9,77,144 |
| Earlier stop rules, money refilled for every trade | +Rs 5,05,938 | +Rs 13,95,155 |

- **This size empties the account.** One losing trade costs about Rs 50,000 on average, and more than six in ten lose.
- **The new stop rules did not hold up.** They were best on dev and lost on validation, where the earlier rules gained. The differences are mostly luck: the 95% intervals are very wide and include zero.
- Refilled money is a yardstick for the rules only. Its worst falls were Rs 11 to 22 lakh, so no Rs 2,00,000 account survives any of these rules at this size.

## Earlier version: 3% risk per trade (`options_v4_frozen.json`)

Stop 0.4 of the average range, tightened when the push fades, target 2.5 R, about 3 to 4 lots.

| | Jun 2022 - 1 Dec 2023 | 4 Dec 2023 - 9 Dec 2024 |
|---|---|---|
| Sized by risk | +Rs 1,08,227 | +Rs 1,46,668 |
| Worst fall | -Rs 1,15,019 | -Rs 1,34,175 |
| One lot, no target | -Rs 13,620 | +Rs 33,568 |

Not proven either: Rs 587 a day on validation, 95% interval -412 to +1,643; without its best 5 days that period loses Rs 42,436; its worst day lost Rs 15,316. Six habits (only stronger trends, no late trades, two trades a day, only with the 10-day trend, a closer trail, no overpriced options) did not help in both halves of dev.

An earlier plan (`options_grid_v1.json`) compared strikes: 100 points in the money did better than at the money at one lot (+3,661 and +50,313). At the money is the owner's choice.

The first column was used to choose rules and the second has been looked at several times. Only days after 24 December 2026 are fresh. Some trades near gaps in the option files could not be filled at once.

## Prices

Live and recent candles come from Upstox's public market-data pages, without an account. Expired contracts disappear, so a day can be replayed only while its option is still listed; days that were read are kept in `data/live/options/`. A new day can reach the archive hours late. If the feed fails, the futures accounts go on, and a day without option prices is listed as missing.
