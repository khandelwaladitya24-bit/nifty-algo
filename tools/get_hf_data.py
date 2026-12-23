"""Download NIFTY 50 spot and NIFTY option 1-minute data from a free public dataset.

Source: Hugging Face dataset `thetrademarkk/india-index-options-1m` (licence CC BY-NC 4.0:
non-commercial use, credit the source). About 2021-2026, 1-minute OHLC + volume + OI,
no bid/ask. The dataset says it is for educational use and should be checked against
official exchange data.

Run from the nifty-algo folder with the .venv active:
    pip install huggingface_hub pyarrow
    python tools/get_hf_data.py

Files land in FIn/data/hf/ (outside the git repo):
    index/NIFTY.parquet            NIFTY 50 spot, 1-minute
    options/NIFTY/<expiry>.parquet one file per weekly expiry
"""
import sys
from pathlib import Path

try:
    from huggingface_hub import snapshot_download
except ImportError:
    sys.exit("First run:  pip install huggingface_hub pyarrow")

DEST = Path(__file__).resolve().parents[2] / "data" / "hf"

if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    print(f"Downloading NIFTY spot and options (about 1 GB) into {DEST} ...")
    snapshot_download(
        repo_id="thetrademarkk/india-index-options-1m",
        repo_type="dataset",
        allow_patterns=["README.md", "index/NIFTY.parquet", "options/NIFTY/*.parquet"],
        local_dir=str(DEST),
    )
    n = len(list((DEST / "options" / "NIFTY").glob("*.parquet")))
    spot = DEST / "index" / "NIFTY.parquet"
    print(f"Done: spot file {'found' if spot.exists() else 'MISSING'}, {n} option expiry files.")
    print("Next: python tools/hf_spot_to_csv.py")
