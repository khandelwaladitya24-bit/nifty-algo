"""The untouched test window and the split it belongs to: the one place in the code that holds their dates.

It belongs to every rulebook version (v1 and v2 share it). `python -m algo.research test` is the only command that may
use real data from these days, once. Every other command calls keep_out() on the real days it is about to use.
The same dates stand in config/rulebook_v2.json (windows.split, windows.test_window) and config/windows_v1.json; a test
compares them. Train and validation are fixed too: otherwise their start could be moved until Gate 1 passes.
A later version with a new holdout changes them here, for everything at once.
"""
from __future__ import annotations

from datetime import date

TRAIN = (date(2021, 5, 24), date(2023, 12, 1))
VALIDATION = (date(2023, 12, 4), date(2024, 12, 9))
FIRST, LAST = date(2024, 12, 10), date(2026, 7, 2)                  # the test window
SPOT_SHA = "d6b5150b7ce03313"      # first 16 hex digits of the sha256 of the spot file the split was made from


def keep_out(days) -> None:
    """Stop the program if any of these days lies in the test window."""
    hit = [d for d in days if FIRST <= d <= LAST]
    if hit:
        raise SystemExit(f"refused: {len(hit)} of the days in this data lie in the untouched test window ({FIRST} to {LAST}). "
                         "Only `python -m algo.research test` may use them, once. For anything else, use a file without "
                         "those days.")


def check_split(windows: dict) -> None:
    """A train / validation / test split of real data must be exactly the frozen one."""
    want = dict(train=TRAIN, validation=VALIDATION, test=(FIRST, LAST))
    for name, dates in want.items():
        got = windows.get(name)
        if got is None or [str(d) for d in got] != [str(d) for d in dates]:
            raise SystemExit(f"refused: the {name} window here is {got}, but it is fixed at {dates[0]} to {dates[1]}. "
                             "Use the data files that v1's split was made from (config/windows_v1.json).")


def check_spot_file(sha: str) -> None:
    """Fixed dates are not enough: days could be cut out of the file until Gate 1 passes, or be lost in a new download."""
    if SPOT_SHA is not None and sha != SPOT_SHA:
        raise SystemExit(f"refused: this spot file (or the way it is read) has fingerprint {sha}, not {SPOT_SHA}. Every stage "
                         "must use the file that the split was made from: python tools/hf_spot_to_csv.py makes it.")
