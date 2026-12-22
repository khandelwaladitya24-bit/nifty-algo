"""Dated reference data: what the contract rules and the costs were ON A GIVEN DAY.

Everything is read from config/reference_data.csv, where each row carries its
secondary source, the official document it must be checked against, and a
`verified` flag. Never apply today's lot size, expiry weekday or tax rate to an
old date -- and never treat a secondary source as final: the locked test run
refuses while a row in force during the test window is unverified.

The contract master (contracts.py) is the primary source for expiries, strikes
and lot sizes. The lot rule here is only its fallback for bhavcopies that carry
no lot column, and the weekday rule is only used by synthetic rehearsals.
"""
from __future__ import annotations

import csv
import hashlib
import os
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

REFERENCE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "config", "reference_data.csv")
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4}


@dataclass(frozen=True)
class RefRow:
    item: str
    effective_from: date
    value: str
    rule: str
    secondary_source: str
    official_document: str
    verified: bool


@lru_cache(maxsize=4)
def load_reference(path: str = REFERENCE_PATH) -> tuple[RefRow, ...]:
    rows = []
    with open(path) as f:
        lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    for r in csv.DictReader(lines):
        rows.append(RefRow(r["item"].strip(), date.fromisoformat(r["effective_from"].strip()), r["value"].strip(),
                           r["rule"].strip(), r.get("secondary_source", "").strip(),
                           r.get("official_document", "").strip(),
                           r.get("verified", "").strip().lower() in ("yes", "y", "true", "1")))
    return tuple(sorted(rows, key=lambda x: (x.item, x.effective_from)))


def _rows(item: str) -> list[RefRow]:
    return [r for r in load_reference() if r.item == item]


def _in_force(item: str, d: date) -> RefRow:
    cur = None
    for r in _rows(item):
        if d >= r.effective_from:
            cur = r
    if cur is None:
        raise ValueError(f"no {item} row in force on {d}")
    return cur


# ---- contract ----------------------------------------------------------------
def lot_size_rule(trade_date: date, expiry: date) -> int:
    """Lot size of the contract `expiry` on `trade_date`. Rows apply by trade date or by expiry,
    as NSE applied them; `lot_size_exception` rows pin single expiries."""
    lot = None
    for r in _rows("lot_size"):
        key = trade_date if r.rule == "trade_date" else expiry
        if key >= r.effective_from:
            lot = int(r.value)
    for r in _rows("lot_size_exception"):
        if expiry == r.effective_from:
            lot = int(r.value)
    if lot is None:
        raise ValueError(f"no lot size for {expiry} on {trade_date}")
    return lot


def lot_size_for_expiry(expiry: date) -> int:
    """Back-compat: lot of a contract on its own expiry day."""
    return lot_size_rule(expiry, expiry)


def expiry_weekday_on(d: date) -> int:
    """0 = Monday ... 3 = Thursday. Only for rehearsals: the contract master decides real expiries."""
    return _WEEKDAYS[_in_force("expiry_weekday", d).value.lower()]


# ---- costs ---------------------------------------------------------------------
def cost_rates_on(d: date) -> tuple[float, float]:
    """(STT on option sell premium, NSE transaction charge on premium) in force on d."""
    return float(_in_force("stt_option_sell", d).value), float(_in_force("nse_txn_option", d).value)


# ---- provenance ----------------------------------------------------------------
def rows_in_force(lo: date, hi: date) -> list[RefRow]:
    """Every row that applies on at least one day of [lo, hi]."""
    out = []
    by_item: dict[str, list[RefRow]] = {}
    for r in load_reference():
        by_item.setdefault(r.item, []).append(r)
    for item, rows in by_item.items():
        for i, r in enumerate(rows):
            nxt = rows[i + 1].effective_from if i + 1 < len(rows) and rows[i + 1].rule == r.rule else None
            if r.rule == "expiry_equals":
                if lo <= r.effective_from <= hi:
                    out.append(r)
            elif r.effective_from <= hi and (nxt is None or nxt > lo):
                out.append(r)
    return out


def unverified_in(lo: date, hi: date) -> list[RefRow]:
    return [r for r in rows_in_force(lo, hi) if not r.verified]


def reference_fingerprint() -> str:
    """16 hex digits over the values in use (item, date, value, rule); notes and `verified` do not change it."""
    rows = sorted(f"{r.item}|{r.effective_from}|{r.value}|{r.rule}" for r in load_reference())
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


def calendar_fingerprint(days, through: str) -> str:
    """Rulebook v2, no_trade.calendar_rule: the ISO dates up to `through`, sorted, joined by newlines."""
    return hashlib.sha256("\n".join(sorted(str(d) for d in days if str(d) <= through)).encode()).hexdigest()[:16]


def load_event_days(path: str, required: bool = False) -> frozenset[date]:
    days = set()
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("date"):
                    continue
                days.add(date.fromisoformat(line.split(",")[0].strip()))
    except FileNotFoundError:
        if required:
            raise SystemExit(f"no-trade calendar {path!r} not found: this rulebook may not run without it")
    return frozenset(days)
