# Setting up the paper trader

**Paper money only.** Python 3.11, then `pip install -r requirements.txt`. The tests need no price data: `python -m pytest -q`.

## Price files

They are not in this repository. Programs look for `data/...` in the current folder, then under the folder named in `AGENTIC_DATA_ROOT`.

| File | Needed for | Where it comes from |
|---|---|---|
| `data/hf/index/NIFTY.parquet` | Everything | `python tools/get_hf_data.py` ([source and licence](../README.md)) |
| `data/hf/options/NIFTY/*.parquet` | Options research | The same |
| `data/yahoo/NIFTY_recent_with_history.parquet` | Desk, simulator, forward exam | **Made by hand from Yahoo prices; no script here makes it.** Ask the author |
| `data/external/`, `data/live/` | Desk, simulator | Downloaded by the programs |

`tools/get_hf_data.py` saves next to the repository, in `../data`, so set `AGENTIC_DATA_ROOT` to `..`.

## Keys

Only the AI news reader (`agentic.desk run --ai`) needs one. It is read from the environment variable `ANTHROPIC_API_KEY`. Never write a key into a file here. No broker account is used.
