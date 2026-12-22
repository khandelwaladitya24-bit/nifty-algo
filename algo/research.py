"""Research runner for a rulebook (default v1; --rulebook config/rulebook_v2.json for v2, config/rulebook_v3.json for v3).

  python -m algo.research qa          --spot nifty_spot_1m.csv [--options OPT_DIR]
  python -m algo.research windows     --spot nifty_spot_1m.csv --options OPT_DIR   # ONCE: freezes the split
  python -m algo.research stage1      --spot nifty_spot_1m.csv                     # Gate 1, train+validation
  python -m algo.research stage2      --spot ... --options OPT_DIR --window validation [--stress]
  python -m algo.research sensitivity --spot ... [--options OPT_DIR]               # 8 one-at-a-time variants
  python -m algo.research stability   --spot ... [--options OPT_DIR]               # 2-month blocks
  python -m algo.research test        --rulebook config/rulebook_v2.json --spot ... --options OPT_DIR --confirm-single-run

  add --synthetic 1400 to any command to rehearse on a random walk (meaningless numbers).

Rules the runner enforces:
  * the signal series is the NIFTY SPOT index. A file that looks like futures (traded volume,
    open interest, FUT in the name or symbol) is refused unless --futures-proxy, which
    stamps every report "FUTURES PROXY -- not the pre-registered strategy".
  * windows come from the days actually covered by the data and are frozen in
    the rulebook's own file (config/windows_v1.json, windows_v2.json, windows_v3.json); once used, a changed file is refused.
  * every run appends a row to research/variants.csv.
  * the test window (smc_engine/locked_window.py) is closed to every command but `test`, for every rulebook. `windows`
    refuses a split with other test dates; `windows` and `qa` may read the file, they compute no signal.
  * the test window runs ONCE, whatever the rulebook: its lock is config/test_runs/test_<first day>_<last day>.lock.
    Commit it: no program can notice a lock that was deleted.
    `test` refuses (and uses nothing up) until, for this rulebook and this spot file, Gate 1 is a PASS, stage 2 has
    run on validation with --stress, stability has run on option prices, and every reference row in force in the
    test window is verified (config/reference_data.csv). A run that stopped before any result was saved may be
    started again with --rerun-after-crash "reason". Rehearsals (--synthetic) list what is missing and go on.
"""
from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import itertools
import json
import os
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from smc_engine import locked_window
from smc_engine.bars import load_minute_csv
from smc_engine.event_study import PriceGrid, _md, r_bracket
from smc_engine.playbook import SMCEngine
from smc_engine.synthetic import random_walk_minutes

from .contracts import ContractMaster
from .dataqa import quality_report, write_quality_report
from .hist_quotes import _ALIASES, HistoricalOptionQuotes, _read_any
from .reference import reference_fingerprint, unverified_in
from .report import trades_frame
from .rulebook import CORE, Rulebook, file_sha
from .run import build_engine
from .stats import bonferroni_alpha, by_day, drawdown_mc, mean_ci

STRESS = {
    "spread_x2": dict(spread_mult=2.0),
    "spread_x3": dict(spread_mult=3.0),
    "plus_1_tick": dict(extra_fill_ticks=1),
    "missed_20pct": dict(missed_fill_prob=0.2),
    "costs_plus_25pct": dict(cost_scale=1.25),
    "stop_slip_5pts": dict(stop_slip_points=5.0),
}
REFERENCE_ROWS = {"optimistic_decision_fill": dict(fill_model="decision")}   # an upper bound, never a gate
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_LOCKS = os.path.join(_REPO, "config", "test_runs")          # in git: commit the lock (gates.test_lock)
OLD_LOCKS = os.path.join(_REPO, "research", "locks")             # where v1's tagged code would have left one


# ============================================================================ data
def futures_signs(raw: pd.DataFrame, path: str) -> list[str]:
    """Reasons a 'spot' file looks like NIFTY futures. The index itself has no traded volume or OI."""
    cols = {c.strip().lower(): c for c in raw.columns}
    out = []
    for c in ("oi", "open_interest", "openinterest"):
        if c in cols and (pd.to_numeric(raw[cols[c]], errors="coerce").fillna(0) > 0).mean() > 0.5:
            out.append(f"column '{cols[c]}' carries open interest")
    if "volume" in cols and (pd.to_numeric(raw[cols["volume"]], errors="coerce").fillna(0) > 0).mean() > 0.5:
        out.append("column 'volume' is mostly non-zero (an index has no traded volume)")
    for c in ("symbol", "instrument", "tradingsymbol", "ticker"):
        if c in cols and raw[cols[c]].astype(str).str.upper().str.contains("FUT").any():
            out.append(f"column '{cols[c]}' names a futures contract")
    if "fut" in os.path.basename(path).lower():
        out.append("the file name contains 'fut'")
    return out


def option_days(path: str) -> set[date]:
    """Trade dates present in the option data (reads only the time column)."""
    files = [path] if os.path.isfile(path) else sorted(
        glob.glob(os.path.join(path, "**", "*.csv"), recursive=True) +
        glob.glob(os.path.join(path, "**", "*.parquet"), recursive=True))
    days: set[date] = set()
    for f in files:
        head = pd.read_parquet(f) if f.endswith(".parquet") else pd.read_csv(f, nrows=0)
        col = next((c for c in head.columns if c.strip().lower() in _ALIASES["ts"]), None)
        if col is None:
            continue
        ts = head[col] if f.endswith(".parquet") else pd.read_csv(f, usecols=[col])[col]
        days |= set(pd.to_datetime(ts).dt.date.unique())
    return days


class Data:
    def __init__(self, a, rb: Rulebook):
        self.rb = rb
        self.args = a
        self.flags: list[str] = []
        if a.synthetic:
            self.spot = random_walk_minutes(a.synthetic, seed=a.seed, start_date=date(2021, 6, 1))
            self.raw = self.spot
            self.vix = None
            self.label = f"SYNTHETIC random walk ({a.synthetic} sessions, seed {a.seed}) with MODELLED option prices"
            self.spot_sha = f"synthetic-{a.synthetic}-{a.seed}"
        else:
            self.raw = pd.read_csv(a.spot)
            signs = futures_signs(self.raw, a.spot)
            if signs and not a.futures_proxy:
                raise SystemExit("this file looks like NIFTY FUTURES, not the spot index:\n  - " + "\n  - ".join(signs) +
                                 "\nThe rulebook's levels and signals are defined on spot. Get NIFTY 50 index 1-minute "
                                 "data, or rerun with --futures-proxy to study futures as a separate, labelled variant.")
            self.spot = load_minute_csv(a.spot, a.timestamp_is_end)
            cols = [c.strip().lower() for c in self.raw.columns]
            self.vix = None
            if "vix" in cols:
                v = self.raw.iloc[:, cols.index("vix")]
                self.vix = pd.Series(pd.to_numeric(v, errors="coerce").values[:len(self.spot)])
            self.label = os.path.basename(a.spot)
            self.spot_sha = file_sha(a.spot) + ("-end" if a.timestamp_is_end else "")     # shifted bars: other data
            if signs:
                self.flags.append("FUTURES PROXY -- not the pre-registered strategy (" + "; ".join(signs) + ")")
        self.options_path = a.options
        self.contracts_path = getattr(a, "contracts", None)
        if not a.synthetic and not a.options:
            self.flags.append("option prices MODELLED (no --options given): rehearsal only")
        self._granularity = None

    @property
    def header(self) -> str:
        return " | ".join([self.label] + self.flags)

    def windows_file(self) -> str:
        if self.args.windows:
            return self.args.windows
        if self.args.synthetic:          # rehearsals never touch the real frozen file
            return os.path.join(self.args.out, f"windows_synthetic_{self.args.synthetic}_{self.args.seed}.json")
        return self.rb.windows_path()

    def window_dates(self, name: str) -> tuple[date, date]:
        f = self.windows_file()
        if name == "train+validation":
            return self.rb.window("train", f)[0], self.rb.window("validation", f)[1]
        return self.rb.window(name, f)

    def check_real_files(self) -> None:
        """windows.spot_file (v2 on): real data means one spot file, byte for byte."""
        if not self.args.synthetic and "spot_file" in self.rb.raw["windows"]:
            locked_window.check_spot_file(self.spot_sha)

    def window(self, name: str) -> pd.DataFrame:
        self.check_real_files()
        if not self.args.synthetic:                      # an edited windows file may not move any window
            locked_window.check_split(self.rb.frozen_windows(self.windows_file())["windows"])
        lo, hi = self.window_dates(name)
        d = self.spot.ts.dt.date
        out = self.spot[(d >= lo) & (d <= hi)].reset_index(drop=True)
        if out.empty:
            raise SystemExit(f"no data in window {name} ({lo} to {hi})")
        if not self.args.synthetic:                      # whatever the windows file or the rulebook says
            locked_window.keep_out(out.ts.dt.date.unique())
        return out

    def quotes(self, cfg):
        if self.options_path:
            q = HistoricalOptionQuotes.from_path(cfg, self.options_path)
            return q
        return None

    def contracts(self, cfg, df) -> ContractMaster | None:
        if self.contracts_path:
            return ContractMaster.from_path(self.contracts_path)
        if self.options_path:
            return None                                 # the option data's own listing (build_engine)
        d = df.ts.dt.date
        return ContractMaster.from_rules(d.min(), d.max(), cfg.holidays)

    def contract_label(self) -> str:
        if self.contracts_path:
            return f"contract master {os.path.basename(self.contracts_path)}"
        if self.options_path:
            return "contracts present in the option data (expiries/strikes that traded); lots from the dated table"
        return "RULE-DERIVED contracts (weekday rules) -- rehearsal only"


# ============================================================================ windows
def compute_windows(spot: pd.DataFrame, opt_days: set[date] | None, rb: Rulebook) -> dict:
    w = rb.raw["windows"]
    counts = spot.groupby(spot.ts.dt.date).size()
    days = sorted(counts[counts >= 300].index)            # sessions with usable data (QA lists the rest)
    if opt_days is not None:
        days = [d for d in days if d in opt_days]
    n = len(days)
    if n < 20:
        raise SystemExit(f"only {n} usable days with both spot and option data")
    if n >= w["min_days_for_historical_holdout"]:
        a, b = int(n * w["train"]), int(n * (w["train"] + w["validation"]))
        win = dict(train=[days[0], days[a - 1]], validation=[days[a], days[b - 1]], test=[days[b], days[-1]])
        note = f"{n} usable days: {a} train, {b - a} validation, {n - b} untouched test"
    else:
        a = int(n * 0.7)
        win = dict(train=[days[0], days[a - 1]], validation=[days[a], days[-1]], test=None)
        note = (f"only {n} usable days (< {w['min_days_for_historical_holdout']}): no historical holdout. "
                "Train 70% / validation 30%; the untouched test is the forward paper-trading period.")
    iso = {k: (None if v is None else [str(v[0]), str(v[1])]) for k, v in win.items()}
    return dict(windows=iso, usable_days=n, first_day=str(days[0]), last_day=str(days[-1]), note=note,
                embargo_days=w["embargo_days"])


def check_windows_frozen(out: str, data: Data) -> str:
    """The windows file may not change once any stage has used it."""
    path = data.windows_file()
    if not os.path.exists(path):
        if data.args.synthetic:                                  # rehearsal: build it on the fly
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w") as f:
                json.dump(dict(compute_windows(data.spot, None, data.rb), rulebook=data.rb.hash,
                               spot_sha=data.spot_sha, synthetic=True), f, indent=1)
        else:
            data.rb.frozen_windows(path)                         # raises with instructions
    sha = file_sha(path)
    os.makedirs(os.path.join(out, "locks"), exist_ok=True)
    # one lock per windows file: a rehearsal (synthetic windows) can never lock the real split
    name = os.path.splitext(os.path.basename(path))[0]
    lock = os.path.join(out, "locks", f"windows_{data.rb.hash}_{name}.lock")
    if os.path.exists(lock):
        first = open(lock).read().strip()
        if first != sha:
            raise SystemExit(f"{path} changed after it was first used ({first} -> {sha}). The split is frozen; "
                             "a new split needs a new rulebook version.")
    else:
        with open(lock, "w") as f:
            f.write(sha)
    return sha


# ============================================================================ logging
def log_variant(out: str, rb: Rulebook, command: str, window: str, result: dict) -> None:
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "variants.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp", "rulebook", "version", "variant_of", "command", "window", "core_params",
                        "n", "primary_metric", "ci_lo", "ci_hi"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), rb.hash, rb.version, rb.raw.get("_variant_of", ""),
                    command, window, json.dumps(rb.core_values()), result.get("n"), result.get("mean"),
                    result.get("lo"), result.get("hi")])


def option_files_fingerprint(path: str) -> str:
    """16 hex digits over the names and sizes of the option files (reading them all would take minutes)."""
    root = os.path.dirname(path) if os.path.isfile(path) else path
    files = [path] if os.path.isfile(path) else [
        f for ext in ("csv", "parquet") for f in glob.glob(os.path.join(path, "**", "*." + ext), recursive=True)]
    names = sorted(f"{os.path.relpath(f, root)} {os.path.getsize(f)}" for f in files)
    return hashlib.sha256("\n".join(names).encode()).hexdigest()[:16]


def write_status(data: Data, rb: Rulebook, out: str, name: str, window: str, **facts) -> None:
    """A small record of what a stage's latest report covers; the `test` command reads it with read_status()."""
    os.makedirs(out, exist_ok=True)
    rec = dict(rulebook=rb.hash, spot_sha=data.spot_sha, window=window,
               dates=[str(x) for x in data.window_dates(window)],
               option_files=option_files_fingerprint(data.options_path) if data.options_path else None, **facts)
    with open(os.path.join(out, f"{name}_{rb.hash}.json"), "w") as f:
        json.dump(rec, f)


def read_status(data: Data, out: str, name: str, window: str) -> dict:
    """The stage's record if it was made with this rulebook, this spot file and these window dates, else {}."""
    path = os.path.join(out, f"{name}_{data.rb.hash}.json")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        rec = json.load(f)
    want = dict(rulebook=data.rb.hash, spot_sha=data.spot_sha, window=window,
                dates=[str(x) for x in data.window_dates(window)])
    return rec if all(rec.get(k) == v for k, v in want.items()) else {}


def reference_line(rb: Rulebook) -> list[str]:
    """v2 on: the dated values are not part of the rulebook hash, so every report shows which ones it used."""
    if "reference_data" not in rb.raw:
        return []
    return [f"Reference values ({rb.raw['reference_data']['file']}): fingerprint {reference_fingerprint()}.\n"]


def n_variants_logged(out: str) -> int:
    path = os.path.join(out, "variants.csv")
    if not os.path.exists(path):
        return 1
    v = pd.read_csv(path)
    return max(1, (v.version.astype(str) + "|" + v.core_params.astype(str)).nunique())


def sample_check(rb: Rulebook, n_trades: int, n_trade_days: int, n_window_days: int, test: bool = False) -> list[str]:
    s = rb.raw["sample_size"]
    mt, md = (s["test_min_trades"], s["test_min_trade_days"]) if test else (s["min_trades"], s["min_trade_days"])
    why = []
    if n_trades < mt:
        why.append(f"only {n_trades} completed trades (minimum {mt})")
    if n_trade_days < md:
        why.append(f"trades on only {n_trade_days} distinct days (minimum {md})")
    if n_window_days < s["min_window_days"]:
        why.append(f"window has {n_window_days} trading days (minimum {s['min_window_days']})")
    return why


def _ci(rb: Rulebook, frame: pd.DataFrame, col: str, days) -> dict:
    st = rb.raw["statistics"]
    if not len(frame):
        return dict(mean=np.nan, lo=np.nan, hi=np.nan, n=0)
    return mean_ci(*by_day(frame["day"], frame[col], days), n_boot=st["bootstrap_resamples"],
                   mean_block=st["mean_block_days"], alpha=st["alpha"], seed=st.get("bootstrap_seed", 0))


# ============================================================================ stage 1 (spot)
def day_features(grid: PriceGrid, contracts: ContractMaster | None, vix: pd.Series | None, df: pd.DataFrame) -> pd.DataFrame:
    """Per session: gap day, days-to-expiry bucket, India VIX tercile -- for matching the random benchmark."""
    rows = []
    prev_h = prev_l = None
    for r, day in enumerate(grid.sessions):
        H, L, O = grid.H[r], grid.L[r], grid.O[r]
        o = O[~np.isnan(O)][0] if (~np.isnan(O)).any() else np.nan
        gap = bool(prev_h is not None and (o > prev_h or o < prev_l))
        dte = None
        if contracts is not None:
            e = contracts.nearest_expiry(day)
            dte = np.busday_count(day, e) if e else None
        bucket = "na" if dte is None else ("0" if dte == 0 else "1" if dte == 1 else "2-3" if dte <= 3 else "4+")
        rows.append(dict(row=r, day=day, gap=gap, dte=bucket))
        if (~np.isnan(H)).any():
            prev_h, prev_l = np.nanmax(H), np.nanmin(L)
    f = pd.DataFrame(rows)
    f["vix"] = "na"
    if vix is not None and vix.notna().sum() > 30:
        v = pd.Series(vix.values, index=df.ts.dt.date.values).groupby(level=0).first()
        f["vix"] = pd.qcut(f.day.map(v), 3, labels=["low", "mid", "high"]).astype(str).fillna("na")
    return f


def matched_random(grid: PriceGrid, feats: pd.DataFrame, sig: pd.DataFrame, rb: Rulebook, target_r: float,
                   seed: int = 0) -> tuple[np.ndarray, pd.Series]:
    """B1: for every signal, N random entries matched on direction, time of day (+-15 min inside the
    entry window), gap day, DTE bucket and VIX tercile, with the signal's own stop distance, the same
    target and time stop. Returns the (signals x N) R matrix and the matching level used per signal."""
    b = rb.raw["benchmarks"]
    N, m = b["random_replications"], b["match_minutes"]
    rng = np.random.default_rng(seed)
    en = rb.raw["entry"]
    s0 = grid.cfg.session_start.hour * 60 + grid.cfg.session_start.minute
    k_lo = int(en["window_start"][:2]) * 60 + int(en["window_start"][3:]) - s0
    if en.get("mode") == "5m_close":                     # v2 can enter at the 09:30 close itself, so B1 may too
        k_lo -= 1
    k_hi = int(en["window_end"][:2]) * 60 + int(en["window_end"][3:]) - s0 - 1
    out = np.full((len(sig), N), np.nan)
    level = []
    keys = [["gap", "dte", "vix"], ["gap", "dte"], ["gap"], []]
    for i, s in enumerate(sig.itertuples()):
        me = feats.iloc[s.row]
        cand, used = None, None
        for ks in keys:
            mask = feats.row != s.row
            if "no_trade" in feats:                      # rulebook v2: random entries skip no-trade days too
                mask &= ~feats.no_trade
            for k in ks:
                mask &= feats[k] == me[k]
            if mask.sum() >= 20 or not ks:
                cand, used = feats.row[mask].to_numpy(), "+".join(ks) or "none"
                break
        level.append(used)
        ks_ = np.arange(max(k_lo, s.k - m), min(k_hi, s.k + m) + 1)
        rr, kk = rng.choice(cand, N), rng.choice(ks_, N)
        for k in np.unique(kk):
            idx = np.where(kk == k)[0]
            rows = rr[idx]
            ent = grid.C[rows, k]
            ok = ~np.isnan(ent)
            if not ok.any():
                continue
            R = r_bracket(grid.H[rows[ok]], grid.L[rows[ok]], grid.C[rows[ok]], int(k), ent[ok],
                          ent[ok] - s.direction * s.risk, s.direction, grid.sq_idx, target_r, O=grid.O[rows[ok]],
                          tol=grid.cfg.price_tolerance)
            out[i, idx[ok]] = R
    return out, pd.Series(level, index=sig.index)


def orb_spot_trades(df: pd.DataFrame, grid: PriceGrid, target_r: float, sq_orb: int) -> list[dict]:
    """B4 (reported only): the opening-range breakout rule on spot, same days, same bracket logic."""
    out = []
    for r, day in enumerate(grid.sessions):
        C, H, L = grid.C[r], grid.H[r], grid.L[r]
        if np.isnan(C[:15]).any():
            continue
        orh, orl = np.nanmax(H[:15]), np.nanmin(L[:15])
        mid = (orh + orl) / 2
        tp = np.nancumsum((H + L + C) / 3) / np.arange(1, len(C) + 1)
        done = set()
        for k in range(15, 135):
            for d in (1, -1):
                if d in done or np.isnan(C[k]):
                    continue
                if (d == 1 and C[k] > orh + 5 and C[k] > tp[k]) or (d == -1 and C[k] < orl - 5 and C[k] < tp[k]):
                    done.add(d)
                    risk = (C[k] - mid) * d
                    if 10 <= risk <= 45:
                        R = r_bracket(grid.H[[r]], grid.L[[r]], grid.C[[r]], k, [C[k]], [mid], d, sq_orb, target_r,
                                      O=grid.O[[r]], tol=grid.cfg.price_tolerance)[0]
                        out.append(dict(day=day, R=R))
    return out


def setup_only_trades(rb: Rulebook, events: list, grid: PriceGrid) -> pd.DataFrame:
    """B3: the sweep-reclaim setup alone. Enter at the close of the 5M setup bar (inside the entry window), with the
    rulebook's stop, 2R target and time stop -- no 1M CHOCH, FVG or retest. If the full rule does no better than
    this, the 1M confirmation is not earning its keep."""
    target_r = rb.strategy_kwargs()["target_r"]
    en = rb.raw["entry"]
    w0, w1 = time.fromisoformat(en["window_start"]), time.fromisoformat(en["window_end"])
    rows = []
    for e in events:
        if e.kind != "setup_confirmed" or e.meta.get("setup") != "sweep_reclaim":
            continue
        if not (w0 <= e.available_at.time() <= w1):
            continue
        loc = grid.locate(e.available_at)
        if loc is None:
            continue
        r, k = loc
        d, stop = e.direction, e.meta["stop"]
        if (e.price - stop) * d <= 0:
            continue
        R = float(r_bracket(grid.H[[r]], grid.L[[r]], grid.C[[r]], k, [e.price], [stop], d, grid.sq_idx,
                            target_r, O=grid.O[[r]], tol=grid.cfg.price_tolerance)[0])
        rows.append(dict(day=grid.sessions[r], time=e.available_at, direction=d, entry=e.price, stop=stop, R=R))
    return pd.DataFrame(rows)


def no_trade_days(rb: Rulebook) -> frozenset:
    """Every date the strategy may not trade: the event calendar plus NSE holidays (v2: and the extra calendar)."""
    return rb.no_trade_days()


def exit_minute(grid: PriceGrid, r: int, k: int, entry: float, stop: float, d: int, target_r: float) -> int:
    """Minute index at which a spot bracket entered at the close of minute k leaves (stop, target or time stop),
    with the same rules as r_bracket."""
    sq = grid.sq_idx
    if k >= sq:
        return k
    risk = (entry - stop) * d
    tgt = entry + d * target_r * risk
    H, L, tol = grid.H[r, k + 1:sq + 1], grid.L[r, k + 1:sq + 1], grid.cfg.price_tolerance
    hit_s = (L <= stop + tol) if d == 1 else (H >= stop - tol)
    hit_t = (H >= tgt - tol) if d == 1 else (L <= tgt + tol)
    first = [int(np.argmax(h)) for h in (hit_s, hit_t) if h.any()]
    return k + 1 + min(first) if first else sq


def one_position(sig: pd.DataFrame, grid: PriceGrid, target_r: float) -> pd.DataFrame:
    """Rulebook v2: one open position at a time. A setup while a trade is open is skipped; several levels swept
    by one bar give one trade (the first level registered); a bar with setups in both directions gives none."""
    if sig.empty:
        return sig
    sig = sig.sort_values(["row", "k"], kind="stable")
    both = sig.groupby(["row", "k"]).direction.transform("nunique") > 1
    sig = sig[~both]
    keep, busy = [], {}
    for i, t in sig.iterrows():
        if t.row in busy and t.k <= busy[t.row]:    # the exit minute itself still counts as open
            continue
        keep.append(i)
        busy[t.row] = exit_minute(grid, int(t.row), int(t.k), t.entry, t.stop, int(t.direction), target_r)
    return sig.loc[keep].reset_index(drop=True)


def stage1_filters(sig: pd.DataFrame, st1: dict, nt: frozenset, grid: PriceGrid, target_r: float) -> pd.DataFrame:
    """What the rulebook's `stage1` block asks for (v1 has none: the series is left as it is)."""
    sig = sig.reset_index(drop=True)
    if nt and len(sig):
        sig = sig[~sig.day.isin(nt)].reset_index(drop=True)
    if st1.get("one_position_at_a_time") and len(sig):
        sig = one_position(sig, grid, target_r)
    return sig


def spot_signals(rb: Rulebook, df: pd.DataFrame, grid: PriceGrid, events: list | None = None) -> pd.DataFrame:
    smc = rb.smc_config()
    target_r = rb.strategy_kwargs()["target_r"]
    events = SMCEngine(smc).run(df) if events is None else events
    rows = []
    for e in events:
        if e.kind != "signal" or e.meta.get("setup") != "sweep_reclaim":
            continue
        loc = grid.locate(e.available_at)
        if loc is None:
            continue
        r, k = loc
        d, m = e.direction, e.meta
        R = float(r_bracket(grid.H[[r]], grid.L[[r]], grid.C[[r]], k, [m["entry"]], [m["stop"]], d, grid.sq_idx,
                            target_r, O=grid.O[[r]], tol=grid.cfg.price_tolerance)[0])
        b2 = float(r_bracket(grid.H[[r]], grid.L[[r]], grid.C[[r]], k, [m["entry"]], [m["entry"] + d * m["risk"]], -d,
                             grid.sq_idx, target_r, O=grid.O[[r]], tol=grid.cfg.price_tolerance)[0])
        rows.append(dict(day=grid.sessions[r], row=r, k=k, time=e.available_at, direction=d,
                         level_kind=m.get("level_kind"), entry=m["entry"], stop=m["stop"], risk=m["risk"], R=R, B2=b2))
    return pd.DataFrame(rows)


LEVEL_GROUPS = {"PDH": "previous-day high/low", "PDL": "previous-day high/low", "EQH": "15M equal highs/lows",
                "EQL": "15M equal highs/lows", "RN": "round numbers", "FVG": "15M fair value gaps",
                "SR": "support/resistance, 3+ touches", "SWH": "15M swings", "SWL": "15M swings"}


def stage1(data: Data, out: str, window: str = "train+validation", rb: Rulebook | None = None,
           write: bool = True) -> dict:
    rb = rb or data.rb
    df = data.window(window)
    tstop = rb.strategy_kwargs()["time_exit"]
    target_r = rb.strategy_kwargs()["target_r"]
    smc = rb.smc_config()
    grid = PriceGrid(df, replace(smc, square_off=tstop))
    grid_orb = PriceGrid(df, replace(smc, square_off=time(14, 30)))
    st1 = rb.raw.get("stage1", {})
    nt = no_trade_days(rb) if st1.get("apply_no_trade_calendar") else frozenset()
    events = SMCEngine(smc).run(df)
    sig = stage1_filters(spot_signals(rb, df, grid, events).dropna(subset=["R"]), st1, nt, grid, target_r)
    other = {"v2_with_1m_trigger": dict(sweep_entry="1m_retest"),       # rulebook v2: does v1's 1M confirmation help here?
             "without_trend": dict(trend_tf=0)}.get(st1.get("b3"))      # rulebook v3: does the 15M trend help?
    if other:
        ev3 = SMCEngine(replace(smc, **other)).run(df)
        b3 = stage1_filters(spot_signals(rb, df, grid, ev3).dropna(subset=["R"]), st1, nt, grid, target_r)
    else:
        b3 = setup_only_trades(rb, events, grid)
        b3 = b3.dropna(subset=["R"]) if len(b3) else b3
    days = grid.sessions
    res = dict(signals=len(sig), sessions=len(days), trade_days=int(sig.day.nunique()) if len(sig) else 0)
    if len(sig):
        cfg = rb.algo_config()
        cm = data.contracts(cfg, df)
        if cm is None:                   # DTE is only a matching feature here; weekday rules are close enough
            d = df.ts.dt.date
            cm = ContractMaster.from_rules(d.min(), d.max(), cfg.holidays)
        feats = day_features(grid, cm, data.vix, df)
        if nt:
            feats["no_trade"] = feats.day.isin(nt)
        seed = data.args.seed if data.args.synthetic else rb.raw["statistics"].get("benchmark_seed", data.args.seed)
        Rr, level = matched_random(grid, feats, sig, rb, target_r, seed=seed)      # a frozen seed cannot be shopped for
        sig["B1"] = np.nanmean(Rr, axis=1)
        sig["B1_match"] = level.values
        sig["diff"] = sig.R - sig.B1
        rep_means = np.nanmean(Rr, axis=0)
        res["B1_rep_mean"] = float(np.nanmean(rep_means))
        res["B1_rep_p2_5"], res["B1_rep_p97_5"] = (float(x) for x in np.nanpercentile(rep_means, [2.5, 97.5]))
        res["p_vs_random"] = float((1 + (rep_means >= sig.R.mean()).sum()) / (1 + len(rep_means)))
        res["match_levels"] = level.value_counts().to_dict()
    else:
        res["p_vs_random"] = np.nan
    orb = pd.DataFrame(orb_spot_trades(df, grid_orb, target_r, grid_orb.sq_idx))
    if nt and len(orb):
        orb = orb[~orb.day.isin(nt)].reset_index(drop=True)
    res.update(R=_ci(rb, sig, "R", days), B1=_ci(rb, sig, "B1", days) if len(sig) else _ci(rb, sig, "R", days),
               B2=_ci(rb, sig, "B2", days) if len(sig) else _ci(rb, sig, "R", days),
               diff=_ci(rb, sig, "diff", days) if len(sig) else _ci(rb, sig, "R", days),
               B3_setup_only=_ci(rb, b3, "R", days) if len(b3) else dict(mean=np.nan, lo=np.nan, hi=np.nan, n=0),
               B4_orb=_ci(rb, orb, "R", days) if len(orb) else dict(mean=np.nan, lo=np.nan, hi=np.nan, n=0))
    res["p_2R_first"] = float((sig.R == target_r).mean()) if len(sig) else np.nan
    if st1.get("report_by_level") and len(sig):
        grp = sig.level_kind.map(LEVEL_GROUPS)
        res["by_level"] = {k: _ci(rb, sig[grp == k], "R", days) for k in dict.fromkeys(LEVEL_GROUPS.values()) if (grp == k).any()}
    res["no_trade_days_applied"] = len(nt)
    short = sample_check(rb, res["signals"], res["trade_days"], len(days))
    g = rb.raw["gates"]
    passed = bool(len(sig) and res["diff"]["lo"] > 0 and res["p_vs_random"] <= g["gate1_max_p_vs_random"])
    res["sample_short"] = short
    res["gate1"] = "INCONCLUSIVE (sample too small)" if short else ("PASS" if passed else "FAIL")
    res["gate1_pass"] = res["gate1"] == "PASS"
    if write:
        write_stage1(data, out, rb, window, days, sig, res, target_r, tstop)
        write_status(data, rb, out, "stage1", window, gate1=res["gate1"])
        log_variant(out, rb, "stage1", window, res["diff"])
    return res


def write_stage1(data, out, rb, window, days, sig, res, target_r, tstop) -> None:
    os.makedirs(out, exist_ok=True)
    sig.to_csv(os.path.join(out, "stage1_signals.csv"), index=False)
    st1 = rb.raw.get("stage1", {})
    v2_b3, v3_b3 = st1.get("b3") == "v2_with_1m_trigger", st1.get("b3") == "without_trend"
    b3_label = ("B3 same levels with v1's 1M trigger" if v2_b3 else "B3 same rules without the 15M trend" if v3_b3
                else "B3 sweep-reclaim alone (5M close entry)")
    entry_txt = ("Entry = close of the 5M setup bar" if rb.raw["entry"].get("mode") == "5m_close"
                 else "Entry = close of the retest bar")
    ci_pct = f"{(1 - rb.raw['statistics']['alpha']) * 100:g}%"
    table = pd.DataFrame([dict(series=k, n=v["n"], mean_R=v["mean"], ci_lo=v["lo"], ci_hi=v["hi"])
                          for k, v in (("sweep_reclaim", res["R"]), ("B1 matched random (mean of 1,000 draws)", res["B1"]),
                                       ("B2 opposite side", res["B2"]),
                                       (b3_label, res["B3_setup_only"]),
                                       ("B4 ORB (reported only)", res["B4_orb"]),
                                       ("difference vs B1", res["diff"]))])
    verdict = {"PASS": "PASS -> go to stage 2 (option prices)",
               "FAIL": "FAIL -> do not buy option data; stop, or pre-register a new version"}.get(
        res["gate1"], res["gate1"] + " -> no verdict; more data (or the forward paper period) is needed")
    L = [f"# Stage 1 (spot) -- {rb.version} [{rb.hash}]\n",
         f"Data: {data.header}; window {window}: {days[0]} to {days[-1]}, {len(days)} sessions, "
         f"{res['signals']} signals on {res['trade_days']} days ({res['signals'] / max(len(days), 1) * 21:.1f} a month).\n",
         *reference_line(rb),
         f"{entry_txt}. Spot R with a {target_r}R target, the rulebook stop and a "
         f"{tstop.strftime('%H:%M')} time stop; stop first when both fall in one minute; a minute that opens "
         f"through the stop exits at its open. {ci_pct} stationary-bootstrap intervals by day.\n"
         + (f"No-trade calendar applied ({res.get('no_trade_days_applied', 0)} dates), to the strategy and every "
            "benchmark. " if res.get("no_trade_days_applied") else "")
         + ("One position at a time; several levels swept by one bar = one trade; a bar with setups both ways = "
            "no trade.\n" if st1.get("one_position_at_a_time") else ""),
         _md(table, "{:.3f}"),
         f"\nB1: {rb.raw['benchmarks']['random_replications']} replications, each signal matched on direction, "
         f"time of day +-{rb.raw['benchmarks']['match_minutes']} min, gap day, DTE bucket and VIX tercile "
         f"(levels used: {res.get('match_levels', {})}). Replication means: {res.get('B1_rep_mean', np.nan):.3f} "
         f"(95% of replications between {res.get('B1_rep_p2_5', np.nan):.3f} and {res.get('B1_rep_p97_5', np.nan):.3f}); "
         f"p-value of the strategy's mean against them: {res['p_vs_random']:.4f}.\n",
         (f"B3 takes the same levels and window but waits for v1's 1M CHOCH, FVG and retest "
          f"({res['B3_setup_only']['n']} trades): it shows whether that confirmation helps. B3 and B4 are reported, "
          "not gates.\n" if v2_b3 else
          f"B3 takes the same setups in both directions, whatever the 15M trend ({res['B3_setup_only']['n']} trades): it shows whether "
          "the trend rule helps. B3 and B4 are reported, not gates.\n" if v3_b3 else
          f"B3 enters every sweep-reclaim setup at its 5M close with the same stop, target and time stop, with no 1M "
          f"CHOCH, FVG or retest ({res['B3_setup_only']['n']} trades). If the full rule is no better than B3, the 1M "
          "confirmation is not adding value. B3 and B4 are reported, not gates.\n"),
         f"P(target before stop): {res['p_2R_first']:.3f}\n"]
    if res.get("by_level"):
        bl = pd.DataFrame([dict(level=k, n=v["n"], mean_R=v["mean"], ci_lo=v["lo"], ci_hi=v["hi"])
                           for k, v in res["by_level"].items()])
        L += ["By level (reported only; a bar that sweeps several levels counts under the first registered):\n",
              _md(bl, "{:.3f}")]
    if res["sample_short"]:
        L.append("**Sample size:** " + "; ".join(res["sample_short"]) + ".\n")
    L.append(f"## Gate 1: {verdict}\n")
    with open(os.path.join(out, "stage1_report.md"), "w") as f:
        f.write("\n".join(L))


# ============================================================================ stage 2 (options)
def run_options(data: Data, rb: Rulebook, df: pd.DataFrame, account: str = "research", **overrides):
    cfg = rb.algo_config(account, **overrides)
    quotes = data.quotes(cfg)
    eng = build_engine(cfg, [rb.raw["strategy"]], quotes=quotes, rulebook=rb, contracts=data.contracts(cfg, df))
    vix = None
    if data.vix is not None:
        vix = pd.Series(dict(zip(data.spot.ts, data.vix))).reindex(df.ts).reset_index(drop=True)
    eng.run_replay(df, vix)
    if quotes is not None and getattr(quotes, "granularity_sec", None):
        data._granularity = quotes.granularity_sec
    tr = trades_frame(eng)
    if not tr.empty:
        tags = {t.id: t.intent.meta.get("tags", {}) for t in eng.portfolio.trades.values()}
        tg = pd.DataFrame([dict(id=i, **v) for i, v in tags.items()])
        tr = tr.merge(tg, on="id", how="left", suffixes=("", "_tag"))
    return eng, tr


def execution_label(data: Data, cfg_fill: str) -> str:
    g = data._granularity
    if data.options_path and g is not None and g >= 59:
        return (f"option data granularity {g:.0f} s: the 2-second chase and 15-second timeout are NOT simulated; "
                f"fill model '{cfg_fill}' (next-minute fill at the worse of decision close / next open; stops at "
                "the minute's low bid; targets at the close bid)")
    if data.options_path and g is not None:
        return f"option data granularity {g:.0f} s; fill model '{cfg_fill}'"
    return f"modelled option quotes; fill model '{cfg_fill}'"


def summarize(tr: pd.DataFrame, eng, days: list, rb: Rulebook) -> dict:
    st = rb.raw["statistics"]
    done = tr[tr.status == "closed"] if not tr.empty else tr
    res = dict(trades=len(done), trade_days=int(done.session.nunique()) if len(done) else 0,
               missed=int(sum(eng.missed.values())), missed_by_reason=dict(eng.missed),
               rejections=dict(eng.rejections), emergencies=len(eng.emergencies),
               paper_daily_limit_days=len(eng.risk.daily_limit_breaches))
    if done.empty:
        res.update(R=dict(mean=np.nan, lo=np.nan, hi=np.nan, n=0))
        return res
    s, c = by_day(done.session, done.R, days)
    seed = st.get("bootstrap_seed", 0)
    res["R"] = mean_ci(s, c, n_boot=st["bootstrap_resamples"], mean_block=st["mean_block_days"], alpha=st["alpha"],
                       seed=seed)
    pnl = pd.Series(0.0, index=pd.Index(days))
    for d, v in zip(done.session, done.net):
        pnl[d] += v
    eq = pnl.cumsum()
    dd = eq - eq.cummax().clip(lower=0)
    under = (dd < 0).astype(int)
    dur = int(max((len(list(g)) for k, g in itertools.groupby(under) if k), default=0))
    wins, losses = done.net[done.net > 0], done.net[done.net <= 0]
    streak = max((len(list(g)) for k, g in itertools.groupby(done.net <= 0) if k), default=0)
    months = done.groupby(pd.to_datetime(done.session).dt.to_period("M")).net.sum()
    weeks = pnl.groupby(pd.to_datetime(pnl.index).to_period("W")).sum()
    cap = rb.raw["accounts"]["research"]["capital"]
    r = pnl / cap
    stops = done[done.exit_reason == "stop"]
    paper = done[done.within_paper_budget == True]                                         # noqa: E712
    res.update(
        net_pnl=float(done.net.sum()), expectancy=float(done.net.mean()), win_rate=float((done.net > 0).mean()),
        avg_win=float(wins.mean()) if len(wins) else np.nan, avg_loss=float(losses.mean()) if len(losses) else np.nan,
        profit_factor=float(wins.sum() / -losses.sum()) if losses.sum() < 0 else np.nan,
        costs=float(done.costs.sum()), max_dd=float(dd.min()), max_dd_pct=float(100 * dd.min() / cap),
        dd_duration_days=dur, worst_day=float(pnl.min()), worst_week=float(weeks.min()), losing_streak=int(streak),
        sharpe=float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else np.nan,
        sortino=float(r.mean() / r[r < 0].std() * np.sqrt(252)) if (r < 0).sum() > 1 else np.nan,
        calmar=float((pnl.sum() / cap / (len(days) / 252)) / (-dd.min() / cap)) if dd.min() < 0 else np.nan,
        trades_per_month=float(len(done) / max(len(days), 1) * 21),
        best_month_share=float(months.max() / done.net.sum()) if done.net.sum() > 0 else np.nan,
        mean_planned_loss=float(done.planned_risk.mean()), mean_max_loss=float(done.max_loss.mean()),
        stop_exit_loss_vs_plan=float((-stops.net / stops.planned_risk).mean()) if len(stops) else np.nan,
        worst_loss_vs_plan=float((-done.net / done.planned_risk).max()),
        paper_budget_share=float((done.within_paper_budget == True).mean()),                   # noqa: E712
        paper_subset_trades=len(paper),
        paper_subset_mean_R=float(paper.R.mean()) if len(paper) else np.nan,
        mean_spot_slip_pts=float(((pd.to_numeric(done.spot_at_fill, errors="coerce") -
                                   pd.to_numeric(done.spot_ref, errors="coerce")) * done.direction).mean()),
    )
    res["drawdown_mc"] = drawdown_mc(pnl.values, n_boot=min(st["bootstrap_resamples"], 5000),
                                     mean_block=st["mean_block_days"], seed=seed)
    return res


def breakdowns(tr: pd.DataFrame) -> pd.DataFrame:
    done = tr[tr.status == "closed"] if not tr.empty else tr
    if done.empty:
        return pd.DataFrame()
    done = done.copy()
    if "vix" in done and done.vix.notna().sum() >= 3:
        done["vix_tercile"] = pd.qcut(done.vix, 3, labels=["low", "mid", "high"])
    rows = []
    for col in ("expiry_day", "gap_day", "regime", "level_kind", "direction", "vix_tercile", "exit_reason",
                "within_paper_budget"):
        if col in done:
            for k, g in done.groupby(col, observed=True):
                rows.append(dict(by=col, group=str(k), n=len(g), mean_R=g.R.mean(), net=g.net.sum()))
    return pd.DataFrame(rows)


def stage2(data: Data, out: str, window: str, stress: bool = False, rb: Rulebook | None = None,
           tag: str = "stage2") -> dict:
    rb = rb or data.rb
    if window == "test":
        raise SystemExit("the test window is only run by the `test` command")
    df = data.window(window)
    days = sorted(df.ts.dt.date.unique())
    eng, tr = run_options(data, rb, df)
    res = summarize(tr, eng, days, rb)
    res["execution"] = execution_label(data, eng.cfg.fill_model)
    if stress:
        res["stress"] = run_stress(data, rb, df, days, tr)
    res["sample_short"] = sample_check(rb, res["trades"], res["trade_days"], len(days))
    write_stage2(out, f"{tag}_{window}", rb, data, window, days, res, tr)
    write_status(data, rb, out, f"{tag}_{window}", window, stress=sorted(set(res.get("stress", {})) & set(STRESS)),
                 prices="option data" if data.options_path else "modelled")
    log_variant(out, rb, tag, window, res["R"])
    return res


def run_stress(data: Data, rb: Rulebook, df: pd.DataFrame, days: list, base_tr: pd.DataFrame) -> dict:
    out = {}
    for name, ov in {**STRESS, **REFERENCE_ROWS}.items():
        eng, tr = run_options(data, rb, df, **ov)
        out[name] = summarize(tr, eng, days, rb)["R"]["mean"]
    done = base_tr[base_tr.status == "closed"] if not base_tr.empty else base_tr
    out["remove_top5"] = float(done.sort_values("net").iloc[:-5].R.mean()) if len(done) > 5 else np.nan
    return out


def write_stage2(out: str, name: str, rb: Rulebook, data: Data, window: str, days: list, res: dict,
                 tr: pd.DataFrame, extra: list[str] | None = None) -> str:
    os.makedirs(out, exist_ok=True)
    tr.to_csv(os.path.join(out, f"{name}_trades.csv"), index=False)
    R = res["R"]
    keys = ["trades", "trade_days", "missed", "net_pnl", "expectancy", "win_rate", "avg_win", "avg_loss",
            "profit_factor", "costs", "max_dd", "max_dd_pct", "dd_duration_days", "worst_day", "worst_week",
            "losing_streak", "sharpe", "sortino", "calmar", "trades_per_month", "best_month_share",
            "mean_planned_loss", "mean_max_loss", "stop_exit_loss_vs_plan", "worst_loss_vs_plan", "emergencies",
            "mean_spot_slip_pts", "paper_budget_share", "paper_subset_trades", "paper_subset_mean_R",
            "paper_daily_limit_days"]
    acct = pd.DataFrame([dict(metric=k, value=res.get(k)) for k in keys if k in res])
    cap = rb.raw["accounts"]["research"]["capital"]
    L = [f"# {name} -- {rb.version} [{rb.hash}]\n",
         f"Data: {data.header}; window {window}: {days[0]} to {days[-1]}, {len(days)} sessions.\n",
         f"Contracts: {data.contract_label()}. Execution: {res.get('execution', '')}.\n",
         *reference_line(rb),
         f"Account: research, Rs {cap:,.0f} hypothetical, every signal 1 lot. R = net Rs / planned loss "
         "(full revaluation at the stop). The paper budget (0.25% a trade, 0.5% a day) is recorded per trade.\n",
         f"**Primary metric -- mean net R per trade: {R['mean']:.3f}** "
         f"({rb.ci_pct} interval {R['lo']:.3f} to {R['hi']:.3f}, n = {R['n']}, stationary bootstrap by day).\n"]
    if res.get("sample_short"):
        L.append("**Sample size:** " + "; ".join(res["sample_short"]) + " -- any verdict is INCONCLUSIVE.\n")
    L += ["## Account\n", _md(acct), "## Missed entries\n",
          _md(pd.DataFrame([dict(reason=k, count=v) for k, v in res.get("missed_by_reason", {}).items()])),
          "## Rejections\n",
          _md(pd.DataFrame([dict(reason=f"{k[1]}", count=v) for k, v in res.get("rejections", {}).items()])),
          "## Drawdown Monte Carlo (Rs)\n", _md(pd.DataFrame([res.get("drawdown_mc", {})])),
          "## Breakdowns\n", _md(breakdowns(tr), "{:.3f}")]
    if "stress" in res:
        L += ["## Stress tests (mean net R)\n",
              _md(pd.DataFrame([dict(scenario=k, mean_R=v) for k, v in res["stress"].items()]), "{:.3f}"),
              "optimistic_decision_fill = fill at the decision minute's ask: an upper bound, not a gate.\n"]
    L += extra or []
    path = os.path.join(out, f"{name}_report.md")
    with open(path, "w") as f:
        f.write("\n".join(L))
    return path


# ============================================================================ sensitivity + stability
def sensitivity(data: Data, out: str) -> dict:
    rb = data.rb
    variants = [rb] + rb.sensitivity_variants()
    rows = []
    for v in variants:
        s1 = stage1(data, out, rb=v, write=False)
        moved = {k: x for k, x in v.core_values().items() if x != rb.core_values()[k]}
        row = dict(params=json.dumps(moved) if moved else f"{rb.short} (base)",
                   signals=s1["signals"], spot_R=s1["R"]["mean"], spot_vs_random=s1["diff"]["mean"])
        log_variant(out, v, "sensitivity_spot", "train+validation", s1["diff"])
        if data.options_path or data.args.synthetic:
            df = data.window("train+validation")
            eng, tr = run_options(data, v, df)
            done = tr[tr.status == "closed"] if not tr.empty else tr
            row.update(trades=len(done), net_R=float(done.R.mean()) if len(done) else np.nan)
            log_variant(out, v, "sensitivity_options", "train+validation",
                        dict(n=len(done), mean=row["net_R"]))
        rows.append(row)
    f = pd.DataFrame(rows)
    os.makedirs(out, exist_ok=True)
    f.to_csv(os.path.join(out, "sensitivity.csv"), index=False)
    n = n_variants_logged(out)
    L = [f"# Sensitivity -- {rb.version} [{rb.hash}]\n", f"Data: {data.header}; train + validation only.\n",
         *reference_line(rb),
         f"Each parameter moved alone to its pre-registered neighbours; the others stay at {rb.short}. This shows how "
         f"fragile {rb.short} is. It is NOT used to pick parameters: {rb.short} stays {rb.short}.\n", _md(f, "{:.3f}"),
         f"\nDistinct parameter sets in the variants log: {n}. Bonferroni-adjusted alpha for any claim about "
         f"one of them: {bonferroni_alpha(rb.raw['statistics']['alpha'], n):.4f}.\n"]
    with open(os.path.join(out, "sensitivity_report.md"), "w") as fh:
        fh.write("\n".join(L))
    return dict(variants=len(variants), table=f)


def _add_months(d: date, m: int) -> date:
    y, mo = d.year + (d.month - 1 + m) // 12, (d.month - 1 + m) % 12 + 1
    return date(y, mo, 1)


def blocks(lo: date, hi: date, months: int) -> list[tuple[date, date]]:
    out, start = [], date(lo.year, lo.month, 1)
    while start <= hi:
        end = _add_months(start, months) - timedelta(days=1)
        out.append((max(start, lo), min(end, hi)))
        start = _add_months(start, months)
    return out


def stability(data: Data, out: str) -> dict:
    """The frozen rulebook over consecutive 2-month blocks of train + validation (nothing is re-fitted)."""
    rb = data.rb
    df = data.window("train+validation")
    if data.options_path or data.args.synthetic:
        eng, tr = run_options(data, rb, df)
        done = tr[tr.status == "closed"] if not tr.empty else tr
        frame = pd.DataFrame(dict(day=done.session, R=done.R, net=done.net)) if len(done) else pd.DataFrame(
            columns=["day", "R", "net"])
        metric = "mean net R (options)"
    else:
        tstop = rb.strategy_kwargs()["time_exit"]
        grid = PriceGrid(df, replace(rb.smc_config(), square_off=tstop))
        st1 = rb.raw.get("stage1", {})                      # the same trades as Stage 1 (v1 has no block: unchanged)
        nt = no_trade_days(rb) if st1.get("apply_no_trade_calendar") else frozenset()
        s = stage1_filters(spot_signals(rb, df, grid), st1, nt, grid, rb.strategy_kwargs()["target_r"])
        frame = pd.DataFrame(dict(day=s.day, R=s.R, net=np.nan)) if len(s) else pd.DataFrame(columns=["day", "R", "net"])
        metric = "mean spot R"
    d = df.ts.dt.date
    rows = []
    for a, b in blocks(d.min(), d.max(), rb.raw["stability_blocks_months"]):
        seg = frame[(frame.day >= a) & (frame.day <= b)] if len(frame) else frame
        rows.append(dict(block=f"{a}..{b}", n=len(seg), mean_R=float(seg.R.mean()) if len(seg) else np.nan))
    f = pd.DataFrame(rows)
    valid = f.mean_R.notna()
    pos = float((f.mean_R[valid] > 0).mean()) if valid.any() else np.nan
    res = dict(blocks=int(valid.sum()), positive_share=pos, rulebook=rb.hash, metric=metric)
    os.makedirs(out, exist_ok=True)
    f.to_csv(os.path.join(out, "stability_blocks.csv"), index=False)
    write_status(data, rb, out, "stability", "train+validation", metric=metric, blocks=res["blocks"], positive_share=pos)
    L = [f"# Stability -- {rb.version} [{rb.hash}]\n", f"Data: {data.header}.\n", *reference_line(rb),
         f"Frozen {rb.short} over {rb.raw['stability_blocks_months']}-month blocks of train + validation ({metric}); "
         f"{pos:.0%} of {int(valid.sum())} blocks with trades are positive.\n", _md(f, "{:.3f}")]
    with open(os.path.join(out, "stability_report.md"), "w") as fh:
        fh.write("\n".join(L))
    return res


# ============================================================================ the one test run
def classify(rb: Rulebook, R: dict, stress: dict, blocks_pos, best_month_share,
             sample_short: list[str]) -> tuple[str, list[str]]:
    g = rb.raw["gates"]
    if sample_short:
        return "INCONCLUSIVE", ["sample too small: " + "; ".join(sample_short)]
    why = []
    if not (R["mean"] > 0):
        return "FAIL", ["mean net R is not above zero on the untouched test window"]
    if not (stress.get("spread_x2", -1) > 0):
        return "FAIL", ["mean net R turns non-positive with spreads doubled"]
    if not (R["lo"] > 0):
        why.append(f"the {rb.ci_pct} interval includes zero")
    if (R["hi"] - R["lo"]) / 2 > g["gate2_max_ci_half_width_r"]:
        why.append(f"interval half-width above {g['gate2_max_ci_half_width_r']}R")
    if blocks_pos is None:
        why.append("stability not run for this rulebook hash")
    elif not (blocks_pos >= g["gate2_min_positive_blocks"]):      # also when no block had a trade
        why.append(f"only {blocks_pos:.0%} of stability blocks positive")
    for s in g["gate2_must_pass_stress"]:
        if not (stress.get(s, -1) > 0):
            why.append(f"stress test {s} not positive")
    if best_month_share != best_month_share:             # net P&L <= 0 although mean net R > 0: no share exists
        why.append("total net P&L is not above zero")
    elif best_month_share > g["gate2_max_month_share"]:
        why.append(f"best month carries {best_month_share:.0%} of the P&L")
    return ("INCONCLUSIVE", why) if why else ("PROMISING FOR PAPER", ["all gate-2 conditions met"])


def check_test_arguments(a) -> None:
    """Options that would let a real test run around a frozen rule are refused, before any data is read."""
    if a.synthetic:
        return
    bad = []
    if getattr(a, "accept_unverified_reference", False):
        bad.append("--accept-unverified-reference: every reference row in force in the test window must be verified")
    if a.windows:
        bad.append("--windows: the test uses the rulebook's own frozen windows file")
    if a.futures_proxy:
        bad.append("--futures-proxy: the signal series is the spot index")
    if not a.options:
        bad.append("no --options: the test needs real option prices")
    if bad:
        raise SystemExit("refusing, the test window has not been used:\n  - " + "\n  - ".join(bad))


def missing_preconditions(data: Data, out: str) -> list[str]:
    """gates.test_preconditions: what must exist, for this rulebook hash and this spot file, before the test may run."""
    missing = []
    if read_status(data, out, "stage1", "train+validation").get("gate1") != "PASS":
        missing.append("Gate 1 has not been passed (stage1 on train+validation)")
    s2 = read_status(data, out, "stage2_validation", "validation")
    if not set(STRESS) <= set(s2.get("stress", [])):
        missing.append("stage 2 has not been run on the validation window with its stress tests (--stress)")
    elif not data.args.synthetic and s2.get("prices") != "option data":
        missing.append("stage 2 on validation used modelled option prices, not --options")
    st = read_status(data, out, "stability", "train+validation")
    if "options" not in st.get("metric", ""):
        missing.append("stability has not been run on option prices")
    if not data.args.synthetic and data.options_path:       # a wrong folder may not use up the one run
        now = option_files_fingerprint(data.options_path)
        for name, rec in (("stage 2 on validation", s2), ("stability", st)):
            if rec and rec.get("option_files") != now:
                missing.append(f"{name} used other option files than this --options")
    for r in unverified_in(*data.window_dates("test")):
        missing.append(f"reference row not verified: {r.item} from {r.effective_from} = {r.value} "
                       f"({r.official_document or 'no document'})")
    return missing


def find_test_lock(data: Data, out: str, lo: date, hi: date, rerun_reason: str | None) -> tuple[str, dict | None]:
    """gates.test_single_run, gates.test_lock. One lock per test window: not per rulebook, nor (real data) per --out folder.
    Returns the lock's path, and its record when a run that stopped without a result may be started again."""
    rb, folder = data.rb, os.path.join(out, "locks") if data.args.synthetic else TEST_LOCKS
    path, rec = os.path.join(folder, f"test_{lo}_{hi}.lock"), None
    old = [] if data.args.synthetic else glob.glob(os.path.join(OLD_LOCKS, "test_*.lock"))
    for f in sorted(glob.glob(os.path.join(folder, "test_*.lock"))) + sorted(old):
        span = os.path.basename(f)[len("test_"):-len(".lock")].split("_")
        if len(span) == 2 and (span[1] < str(lo) or span[0] > str(hi)):
            continue                                                # a window with no day in common
        try:
            with open(f) as fh:
                rec = json.load(fh)
        except ValueError:
            rec = {}
        left = [x for d in {*rec.get("out", []), os.path.abspath(out)} for x in glob.glob(os.path.join(d, "TEST_*"))]
        if f != path or not rec.get("started") or rec.get("finished") or left:
            raise SystemExit(f"the test window was already run ({f}: rulebook {rec.get('rulebook', 'unknown')}, started "
                             f"{rec.get('started', 'unknown')}). It is used up, whatever the rulebook version or folder; "
                             "a new version needs a new holdout.")
        if (rec["rulebook"], rec["spot_sha"]) != (rb.hash, data.spot_sha):
            raise SystemExit(f"a test run of rulebook {rec['rulebook']} on spot file {rec['spot_sha']} was started and did "
                             f"not finish ({f}). Only that rulebook and that file may be started again.")
        if data.options_path and rec.get("option_files") != option_files_fingerprint(data.options_path):
            raise SystemExit(f"the test run that did not finish ({f}) used other option files ({rec.get('options')}). Only the "
                             "same files may be used again.")
        if not (rerun_reason or "").strip():
            raise SystemExit(f"a test run was started at {rec['started']} and did not finish ({f}). No result was saved. "
                             'Start it again with --rerun-after-crash "what happened"; the report will show the reason.')
    if rec is None and rerun_reason is not None:
        raise SystemExit("--rerun-after-crash: no unfinished test run is on record for this window")
    return path, rec


def _save_lock(path: str, rec: dict) -> None:
    with open(path + ".tmp", "w") as f:
        json.dump(rec, f, indent=1)
    os.replace(path + ".tmp", path)


def run_test_window(data: Data, out: str, confirm: bool, rerun_reason: str | None = None) -> dict:
    rb = data.rb
    check_test_arguments(data.args)
    lo, hi = data.window_dates("test")
    if not data.args.synthetic:                             # an edited windows file may not move the window
        locked_window.check_split(rb.frozen_windows(data.windows_file())["windows"])
        if "spot_file" in rb.raw["windows"]:
            locked_window.check_spot_file(data.spot_sha)
    lock, rec = find_test_lock(data, out, lo, hi, rerun_reason)
    if not confirm:
        raise SystemExit("refusing: add --confirm-single-run. This uses up the untouched test window, for every rulebook.")
    missing = missing_preconditions(data, out)
    if missing and not data.args.synthetic:                 # checked before the lock, so a refusal costs nothing
        raise SystemExit("refusing, the test window has not been used:\n  - " + "\n  - ".join(missing))
    d = data.spot.ts.dt.date
    emb = timedelta(days=rb.raw["windows"]["embargo_days"])
    df = data.spot[(d >= lo + emb) & (d <= hi)].reset_index(drop=True)
    days = sorted(df.ts.dt.date.unique())
    if df.empty:
        raise SystemExit(f"refusing, the test window has not been used: the spot data has no day from {lo + emb} to {hi}")
    extra = []
    if data.args.synthetic:
        data.flags.append("REHEARSAL")
        note = ["REHEARSAL on synthetic data, not a result. "
                + ("A real test would have been refused:" if missing else "Every condition for a real test is met here.")
                ] + [f"- {m}" for m in missing]
        print("\n".join(note))
        extra += ["## Rehearsal\n"] + note + [""]

    now = lambda: datetime.now().isoformat(timespec="seconds")
    if rec is None:
        rec = dict(window=[str(lo), str(hi)], rulebook=rb.hash, version=rb.version, spot_sha=data.spot_sha,
                   options=data.options_path, out=[os.path.abspath(out)], started=now(), finished=None, reruns=[],
                   option_files=option_files_fingerprint(data.options_path) if data.options_path else None)
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        with open(lock, "x") as f:                          # "x": two runs cannot both take the window
            json.dump(rec, f, indent=1)
    else:
        rec["reruns"].append(dict(at=now(), reason=rerun_reason.strip()))
        rec["out"] = sorted({*rec["out"], os.path.abspath(out)})
        _save_lock(lock, rec)
    if rec["reruns"]:
        extra += ["## Started again\n", f"First started {rec['started']}; stopped before any result was printed or saved."
                  ] + [f"- started again {r['at']}: {r['reason']}" for r in rec["reruns"]] + [""]

    # nothing about the result is printed or saved until every run below is complete
    eng, tr = run_options(data, rb, df)
    res = summarize(tr, eng, days, rb)
    res["execution"] = execution_label(data, eng.cfg.fill_model)
    res["stress"] = run_stress(data, rb, df, days, tr)
    res["sample_short"] = sample_check(rb, res["trades"], res["trade_days"], len(days), test=True)
    blocks_pos = read_status(data, out, "stability", "train+validation").get("positive_share")
    verdict, why = classify(rb, res["R"], res["stress"], blocks_pos, res.get("best_month_share", np.nan),
                            res["sample_short"])
    res["verdict"], res["why"] = verdict, why
    extra += [f"## Scorecard: **{verdict}**\n"] + [f"- {w}" for w in why]
    extra.append("\nThis verdict is final for this test window. PROMISING FOR PAPER allows forward paper trading "
                 "only. Live trading is disabled in this rulebook.")
    write_stage2(out, "TEST", rb, data, "test", days, res, tr, extra)
    log_variant(out, rb, "TEST", "test", res["R"])
    rec["finished"] = now()
    _save_lock(lock, rec)
    return res


# ============================================================================ CLI
def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["qa", "windows", "stage1", "stage2", "sensitivity", "stability",
                                       "walkforward", "test"])
    p.add_argument("--rulebook", help="default config/rulebook_v1.json; `test` has no default")
    p.add_argument("--windows", help="frozen windows file (default: the rulebook's; refused for a real `test`)")
    p.add_argument("--spot", help="NIFTY 50 SPOT index 1-minute CSV")
    p.add_argument("--options", help="option candles: file, or directory with one file per expiry")
    p.add_argument("--contracts", help="contract master: NSE bhavcopy file/dir, or the simple CSV")
    p.add_argument("--futures-proxy", action="store_true",
                   help="allow a futures file as the signal series (labelled; not the pre-registered strategy)")
    p.add_argument("--timestamp-is-end", action="store_true")
    p.add_argument("--synthetic", type=int, default=0)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--window", default="validation", choices=["train", "validation", "train+validation"])
    p.add_argument("--stress", action="store_true")
    p.add_argument("--confirm-single-run", action="store_true")
    p.add_argument("--accept-unverified-reference", action="store_true",
                   help="no longer accepted: verify the rows in config/reference_data.csv instead")
    p.add_argument("--rerun-after-crash", metavar="REASON",
                   help="`test` only: start a run again that stopped before any result was saved")
    p.add_argument("--out", default="research")
    a = p.parse_args(argv)
    if a.synthetic and a.out == "research":                      # rehearsals never touch the real log
        a.out = os.path.join("research", "rehearsal")
    if not a.spot and not a.synthetic:
        raise SystemExit("give --spot FILE or --synthetic N")
    if a.command == "test" and not a.rulebook:
        raise SystemExit("name the rulebook for the locked test: --rulebook config/rulebook_v2.json")
    if a.command == "test":
        check_test_arguments(a)
    elif a.rerun_after_crash:
        raise SystemExit("--rerun-after-crash belongs to the `test` command")
    rb = Rulebook.load(a.rulebook or "config/rulebook_v1.json")
    rb.no_trade_days()                                          # v2: a missing or edited calendar stops every stage here
    if not a.synthetic:
        rb.refuse_contract_file(a.contracts)
    data = Data(a, rb)
    print(f"rulebook {rb.version} [{rb.hash}] | {data.header}")
    if a.command == "qa":
        rep = quality_report(data.raw, data.spot)
        rep["looks_like_futures"] = "; ".join(futures_signs(data.raw, a.spot)) if a.spot else "n/a (synthetic)"
        if a.options:
            q = HistoricalOptionQuotes.from_path(rb.algo_config(), a.options)
            for day in sorted(data.spot.ts.dt.date.unique())[:5]:
                q._load_day(day)
                if q.granularity_sec is not None:
                    break
            g = q.granularity_sec
            rep["option_quote_granularity_sec"] = g
            rep["option_execution_model"] = ("1-minute snapshots: 2 s chasing / 15 s timeout NOT simulable; "
                                             "conservative minute fills" if g is None or g >= 59 else "sub-minute")
        os.makedirs(a.out, exist_ok=True)
        write_quality_report(rep, os.path.join(a.out, "data_quality.md"))
        print({k: v for k, v in rep.items() if k != "short_sessions"})
        return
    if a.command == "windows":
        path = data.windows_file()
        if os.path.exists(path):
            raise SystemExit(f"{path} already exists. The split is frozen; delete it only before any stage has run.")
        data.check_real_files()
        od = option_days(a.options) if a.options else None
        if od is None and not a.synthetic:
            print("warning: no --options given; windows use spot days only")
        w = compute_windows(data.spot, od, rb)
        if not a.synthetic:
            locked_window.check_split(w["windows"])
        w.update(rulebook=rb.hash, created=datetime.now().isoformat(timespec="seconds"), spot_sha=data.spot_sha,
                 spot=a.spot, options=a.options)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as f:
            json.dump(w, f, indent=1)
        print(json.dumps(w, indent=1))
        return
    check_windows_frozen(a.out, data)
    if a.command == "stage1":
        r = stage1(data, a.out)
        print(f"signals {r['signals']}, mean R {r['R']['mean']:.3f}, vs matched random {r['diff']['mean']:+.3f} "
              f"[{r['diff']['lo']:.3f}, {r['diff']['hi']:.3f}], p {r['p_vs_random']:.4f} -> gate 1 {r['gate1']}")
    elif a.command == "stage2":
        r = stage2(data, a.out, a.window, a.stress)
        print(f"trades {r['trades']}, mean net R {r['R']['mean']:.3f} [{r['R']['lo']:.3f}, {r['R']['hi']:.3f}]")
    elif a.command == "sensitivity":
        print(sensitivity(data, a.out)["table"].to_string(index=False))
    elif a.command in ("stability", "walkforward"):
        print(stability(data, a.out))
    else:
        r = run_test_window(data, a.out, a.confirm_single_run, a.rerun_after_crash)
        print(f"VERDICT: {r['verdict']} -- " + "; ".join(r["why"]))


if __name__ == "__main__":
    main()
