"""Dated contract master: which NIFTY option contracts were listed on each trade date.

The engine picks expiry, strike and lot size from HERE, not from weekday rules.
Weekday rules break on holiday-shifted expiries, special sessions and the
lot-size changes, which NSE applies per contract and per trade date (in Nov 2024
only NEWLY listed contracts got the new lot; in Apr 2024 every contract changed
on one trade date).

Sources, best first:
  1. NSE F&O bhavcopy, one file per trade date (official exchange record)
       UDiFF format (from Jul 2024): TradDt, FinInstrmTp=IDO, TckrSymb, XpryDt, StrkPric, OptnTp, NewBrdLotQty
       old format              : TIMESTAMP, INSTRUMENT=OPTIDX, SYMBOL, EXPIRY_DT, STRIKE_PR, OPTION_TYP (no lot)
  2. your broker's daily instrument file, normalised to the simple format below (live / paper)
  3. the historical option data itself: the expiries and strikes that actually traded
  4. rules (reference.py) -- synthetic rehearsals ONLY; reports label it

Simple format (what `python -m algo.contracts build` writes):
    trade_date, expiry, strike, right, lot_size, source
lot_size may be blank (old bhavcopies); it is then filled from the dated lot
table in config/reference_data.csv and the source says so.
"""
from __future__ import annotations

import argparse
import glob
import os
from bisect import bisect_left
from datetime import date, timedelta

import pandas as pd

from .instruments import is_trading_day, weekly_expiry
from .reference import expiry_weekday_on, lot_size_rule

_UDIFF = dict(trade_date="TradDt", expiry="XpryDt", strike="StrkPric", right="OptnTp", lot_size="NewBrdLotQty",
              symbol="TckrSymb", instrument="FinInstrmTp")
_OLD = dict(trade_date="TIMESTAMP", expiry="EXPIRY_DT", strike="STRIKE_PR", right="OPTION_TYP",
            symbol="SYMBOL", instrument="INSTRUMENT")


def normalise_contract_frame(raw: pd.DataFrame, underlying: str = "NIFTY", source: str = "file") -> pd.DataFrame:
    cols = {c.strip(): c for c in raw.columns}
    if "TradDt" in cols:
        m, inst_ok = _UDIFF, ("IDO",)
    elif "EXPIRY_DT" in cols:
        m, inst_ok = _OLD, ("OPTIDX",)
    else:
        m, inst_ok = None, None
    if m is not None:
        df = raw.rename(columns={cols[v]: k for k, v in m.items() if v in cols})
        df = df[(df["symbol"].astype(str).str.strip() == underlying) &
                (df["instrument"].astype(str).str.strip().isin(inst_ok))]
        src = "nse_bhavcopy_udiff" if m is _UDIFF else "nse_bhavcopy_old"
    else:
        df = raw.copy()
        df.columns = [c.strip().lower() for c in df.columns]
        if "symbol" in df.columns:
            df = df[df["symbol"].astype(str).str.upper().str.strip() == underlying]
        src = source
    dayfirst = m is _OLD                        # old bhavcopies: 07-APR-2025
    out = pd.DataFrame({
        "trade_date": pd.to_datetime(df["trade_date"], format="mixed", dayfirst=dayfirst).dt.date,
        "expiry": pd.to_datetime(df["expiry"], format="mixed", dayfirst=dayfirst).dt.date,
        "strike": pd.to_numeric(df["strike"]).round().astype(int),
        "right": df["right"].astype(str).str.upper().str.strip().replace({"CALL": "CE", "PUT": "PE", "C": "CE",
                                                                         "P": "PE"}),
    })
    out["lot_size"] = pd.to_numeric(df["lot_size"], errors="coerce").values if "lot_size" in df.columns else pd.NA
    out["source"] = df["source"].values if "source" in df.columns else src
    out = out[out.right.isin(["CE", "PE"]) & (out.expiry >= out.trade_date)]
    return out.drop_duplicates(["trade_date", "expiry", "strike", "right"])


class ContractMaster:
    def __init__(self, frame: pd.DataFrame, label: str):
        self.label = label
        self._days: dict[date, dict[date, dict]] = {}
        for (d, e), g in frame.groupby(["trade_date", "expiry"]):
            lots = pd.to_numeric(g["lot_size"], errors="coerce").dropna()
            self._days.setdefault(d, {})[e] = dict(
                strikes=sorted(set(int(k) for k in g["strike"])),
                lot=int(lots.mode().iloc[0]) if len(lots) else None,
                source=str(g["source"].iloc[0]))
        self.dates = sorted(self._days)

    # -- construction -----------------------------------------------------------------
    @classmethod
    def from_path(cls, path: str, underlying: str = "NIFTY") -> "ContractMaster":
        files = [path] if os.path.isfile(path) else sorted(
            glob.glob(os.path.join(path, "**", "*.csv"), recursive=True) +
            glob.glob(os.path.join(path, "**", "*.csv.gz"), recursive=True))
        if not files:
            raise FileNotFoundError(f"no contract files under {path}")
        frames = [normalise_contract_frame(pd.read_csv(f), underlying) for f in files]
        return cls(pd.concat(frames, ignore_index=True), f"contract master: {path}")

    @classmethod
    def from_option_frame(cls, opt: pd.DataFrame, label: str = "option data") -> "ContractMaster":
        """Listed contracts = the ones that traded (expects normalise_option_frame columns)."""
        f = pd.DataFrame({"trade_date": opt["ts"].dt.date, "expiry": opt["expiry"], "strike": opt["strike"],
                          "right": opt["right"]}).drop_duplicates()
        f["lot_size"], f["source"] = pd.NA, "traded_contracts"
        return cls(f, f"derived from {label} (expiries/strikes that traded; lot from dated table)")

    @classmethod
    def from_rules(cls, start: date, end: date, holidays=(), strikes=(10000, 40000, 50)) -> "ContractMaster":
        """REHEARSAL ONLY: weekday rules, not an exchange record."""
        lo, hi, step = strikes
        rows, d = [], start
        while d <= end:
            if is_trading_day(d, holidays):
                wd = expiry_weekday_on(d)
                e0 = weekly_expiry(d, wd, holidays)
                e1 = weekly_expiry(e0 + timedelta(days=1), wd, holidays)
                for e in (e0, e1):
                    rows.append(dict(trade_date=d, expiry=e, strike=-1, right="CE", lot_size=pd.NA, source="rules"))
            d += timedelta(days=1)
        m = cls(pd.DataFrame(rows), "RULE-DERIVED (weekday rules, not an NSE record) -- rehearsal only")
        grid = list(range(lo, hi + step, step))
        for d in m._days.values():
            for v in d.values():
                v["strikes"] = grid
        return m

    # -- queries ------------------------------------------------------------------------
    def _day(self, d: date) -> dict:
        return self._days.get(d, {})

    def has(self, d: date) -> bool:
        return bool(self._day(d))

    def expiries(self, d: date) -> list[date]:
        return sorted(self._day(d))

    def trade_expiry(self, d: date, avoid_expiry_day: bool = True) -> date | None:
        ex = self.expiries(d)
        if not ex:
            return None
        if avoid_expiry_day and ex[0] == d:
            return ex[1] if len(ex) > 1 else None
        return ex[0]

    def nearest_expiry(self, d: date) -> date | None:
        ex = self.expiries(d)
        return ex[0] if ex else None

    def atm_strike(self, d: date, expiry: date, spot: float) -> int | None:
        ks = self._day(d).get(expiry, {}).get("strikes")
        if not ks:
            return None
        i = bisect_left(ks, spot)
        cands = ks[max(0, i - 1):i + 1]
        return min(cands, key=lambda k: (abs(k - spot), k))

    def lot_size(self, d: date, expiry: date) -> tuple[int, str]:
        """(lot, where it came from). Exchange lot if the master carries it, else the dated table."""
        rec = self._day(d).get(expiry)
        if rec and rec["lot"]:
            return rec["lot"], rec["source"]
        return lot_size_rule(d, expiry), "dated lot table (config/reference_data.csv)"

    def coverage(self) -> tuple[date | None, date | None, int]:
        return (self.dates[0] if self.dates else None, self.dates[-1] if self.dates else None, len(self.dates))

    def rule_mismatches(self, holidays=()) -> list[dict]:
        """Dates where the weekday rule would have picked a different nearest expiry (holiday shifts etc.)."""
        out = []
        for d in self.dates:
            listed = self.nearest_expiry(d)
            rule = weekly_expiry(d, expiry_weekday_on(d), holidays)
            if listed != rule:
                out.append(dict(trade_date=d, listed=listed, weekday_rule=rule))
        return out


class TradedContracts(ContractMaster):
    """Contract listing read lazily from historical option data: for each trade date, the expiries
    and strikes that actually traded. `provider(d)` returns {expiry: sorted strikes}."""

    def __init__(self, provider, label: str):
        self.provider, self.label = provider, label
        self._days, self.dates = {}, []

    def _day(self, d: date) -> dict:
        if d not in self._days:
            self._days[d] = {e: dict(strikes=k, lot=None, source="traded_contracts")
                             for e, k in (self.provider(d) or {}).items()}
            if self._days[d]:
                self.dates.append(d)
        return self._days[d]


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Normalise NSE F&O bhavcopies into the simple contract-master CSV.")
    p.add_argument("command", choices=["build", "check"])
    p.add_argument("--bhavcopy", required=True, help="a bhavcopy CSV or a directory of them")
    p.add_argument("--out", default="config/contracts_nifty.csv")
    a = p.parse_args(argv)
    files = [a.bhavcopy] if os.path.isfile(a.bhavcopy) else sorted(
        glob.glob(os.path.join(a.bhavcopy, "**", "*.csv"), recursive=True))
    frame = pd.concat([normalise_contract_frame(pd.read_csv(f)) for f in files], ignore_index=True)
    if a.command == "build":
        frame.sort_values(["trade_date", "expiry", "strike", "right"]).to_csv(a.out, index=False)
        print(f"{frame.trade_date.nunique()} trade dates, {frame.expiry.nunique()} expiries -> {a.out}")
    else:
        m = ContractMaster(frame, a.bhavcopy)
        mm = m.rule_mismatches()
        print(f"coverage {m.coverage()}; {len(mm)} dates where the weekday rule disagrees with the listing")
        for r in mm[:20]:
            print(r)


if __name__ == "__main__":
    main()
