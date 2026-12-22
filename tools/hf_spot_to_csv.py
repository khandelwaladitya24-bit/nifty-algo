"""Convert the Hugging Face NIFTY spot parquet into the engine's spot CSV.

    python tools/hf_spot_to_csv.py                      # ../data/hf/index/NIFTY.parquet -> ../data/nifty_spot_1m.csv

Keeps ts (naive IST, bar start), open, high, low, close. Volume is dropped: it is always 0 for the index,
and a volume column would trip the futures guard in algo.research. All bars are kept; the loader drops
pre-open and after-close bars itself. The v1 input file has SHA-256 prefix d6b5150b7ce03313.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]          # the folder that holds nifty-algo/ and data/


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--parquet", default=str(ROOT / "data" / "hf" / "index" / "NIFTY.parquet"))
    p.add_argument("--out", default=str(ROOT / "data" / "nifty_spot_1m.csv"))
    a = p.parse_args(argv)
    d = pd.read_parquet(a.parquet)
    ts = d["timestamp"]
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    out = pd.DataFrame({"ts": ts, "open": d["open"], "high": d["high"], "low": d["low"], "close": d["close"]})
    out = out.sort_values("ts", kind="stable").reset_index(drop=True)
    out.to_csv(a.out, index=False)
    sha = hashlib.sha256(Path(a.out).read_bytes()).hexdigest()[:16]
    print(f"wrote {a.out}: {len(out):,} rows, {out.ts.dt.date.nunique():,} days, sha256 {sha}")


if __name__ == "__main__":
    main()
