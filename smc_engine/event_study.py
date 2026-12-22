"""Event study: does anything the playbook looks at actually predict NIFTY's next move?

For every event the engine emits we measure, from the moment it was knowable:
  * signed forward return of NIFTY spot after 15 / 30 / 60 minutes (points,
    signed so that + means "the playbook's direction was right")
  * max favourable / adverse excursion over 60 minutes
  * a same-time-of-day, same-direction baseline from ALL sessions -- so an
    event only "works" if it beats what a coin-flip at that clock time gets
For full playbook signals we also simulate a simple 2R bracket on spot
(stop vs 2R target vs square-off) and compare it with RANDOM entries at the
same clock time, same direction and same stop size on other days.

Run:  python -m smc_engine.event_study --data nifty_1m.csv --out results
      python -m smc_engine.event_study --synthetic 250 --out results_rw
"""
from __future__ import annotations

import argparse
import ast
import os
from dataclasses import fields
from datetime import datetime, timedelta
from datetime import time as dtime

import numpy as np
import pandas as pd

from .bars import load_minute_csv
from .config import SMCConfig
from .locked_window import keep_out
from .playbook import SMCEngine
from .synthetic import random_walk_minutes
from .types import Event

BLOCK_KINDS = {"bos", "choch", "fvg_created", "fvg_retest", "ob_created", "ob_tap", "breaker_created",
               "breaker_retest", "sweep", "breakout", "fib_new", "fib_lock", "fib_slide", "fib_reanchor",
               "fib_flip", "fib_idm_touch", "fib_defense_entry", "setup_confirmed"}
FUNNEL_KINDS = ("setup_confirmed", "setup_rejected", "trigger_choch", "trigger_fvg", "trigger_reset",
                "trigger_cancelled", "signal_skipped", "signal")


# ----------------------------------------------------------------------------
class PriceGrid:
    """Session x minute matrices of 1-minute OHLC (NaN where data is missing)."""

    def __init__(self, df: pd.DataFrame, cfg: SMCConfig):
        self.cfg = cfg
        d = df["ts"].dt.normalize()
        self.sessions = sorted(d.dt.date.unique())
        self.row = {s: i for i, s in enumerate(self.sessions)}
        start = pd.to_timedelta(f"{cfg.session_start.hour}h{cfg.session_start.minute}m")
        end = pd.to_timedelta(f"{cfg.session_end.hour}h{cfg.session_end.minute}m")
        self.n_min = int((end - start).total_seconds() // 60)
        k = ((df["ts"] - d - start).dt.total_seconds() // 60).astype(int).to_numpy()
        r = np.array([self.row[x] for x in d.dt.date])
        ok = (k >= 0) & (k < self.n_min)
        shape = (len(self.sessions), self.n_min)
        self.O, self.H, self.L, self.C = (np.full(shape, np.nan) for _ in range(4))
        for arr, col in ((self.O, "open"), (self.H, "high"), (self.L, "low"), (self.C, "close")):
            arr[r[ok], k[ok]] = df[col].to_numpy(float)[ok]
        sq = cfg.square_off
        self.sq_idx = (sq.hour * 60 + sq.minute) - (cfg.session_start.hour * 60 + cfg.session_start.minute) - 1

    def locate(self, t: datetime) -> tuple[int, int] | None:
        """(row, minute index) of the 1-minute bar that ENDS at t."""
        s = t - timedelta(minutes=1)
        r = self.row.get(s.date())
        if r is None:
            return None
        k = (s.hour * 60 + s.minute) - (self.cfg.session_start.hour * 60 + self.cfg.session_start.minute)
        return (r, k) if 0 <= k < self.n_min else None


def _md(df: pd.DataFrame, floatfmt: str = "{:.2f}") -> str:
    """Tiny markdown table writer (no extra dependency)."""
    if df.empty:
        return "_none_\n"
    cols = list(df.columns)
    lines = ["| " + " | ".join(str(c) for c in cols) + " |", "|" + "---|" * len(cols)]
    for _, row in df.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if isinstance(v, (float, np.floating)):
                cells.append("" if np.isnan(v) else floatfmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------
def r_bracket(H, L, C, k: int, entry, stop, d: int, sq: int, target_r: float,
              same_bar_stop: np.ndarray | None = None, O=None, tol: float = 0.0) -> np.ndarray:
    """R-multiple of a stop / target / square-off bracket entered at the close of minute k.

    H, L, C (and optionally O) are (m, n_min) arrays (one row per trade). The path starts
    at minute k+1. If the stop and the target are both inside one minute, the STOP is
    assumed first (no tick data -> adverse outcome). With O given, a minute that OPENS
    beyond the stop exits at that open (worse than -1R); targets never get a better
    fill than the target. `tol` (rulebook v2) keeps float rounding from losing an exact touch.
    Returns NaN if k is past square-off or data is missing.
    """
    entry, stop = np.asarray(entry, float), np.asarray(stop, float)
    risk = (entry - stop) * d
    out = np.full(len(entry), np.nan)
    if k >= sq:
        return out
    tgt = entry + d * target_r * risk
    sH, sL = H[:, k + 1:sq + 1], L[:, k + 1:sq + 1]
    if d == 1:
        hit_s, hit_t = sL <= stop[:, None] + tol, sH >= tgt[:, None] - tol
    else:
        hit_s, hit_t = sH >= stop[:, None] - tol, sL <= tgt[:, None] + tol
    big = sH.shape[1] + 10
    fs = np.where(hit_s.any(1), hit_s.argmax(1), big)
    ft = np.where(hit_t.any(1), hit_t.argmax(1), big)
    mark = (C[:, sq] - entry) * d / risk
    stop_R = np.full(len(entry), -1.0)
    if O is not None:
        sO = O[:, k + 1:sq + 1]
        idx = np.minimum(fs, sO.shape[1] - 1)
        o_at = sO[np.arange(len(entry)), idx]
        gap = (o_at - stop) * d < 0                     # opened through the stop
        stop_R = np.where((fs < big) & gap & ~np.isnan(o_at), (o_at - entry) * d / risk, -1.0)
    out = np.where(fs <= ft, np.where(fs < big, stop_R, mark), target_r)
    if same_bar_stop is not None:
        out = np.where(same_bar_stop, -1.0, out)
    return np.where(risk > 0, out, np.nan)


class EventStudy:
    def __init__(self, df: pd.DataFrame, events: list[Event], cfg: SMCConfig,
                 horizons=(15, 30, 60), baseline_samples: int = 100, seed: int = 0):
        self.cfg = cfg
        self.grid = PriceGrid(df, cfg)
        self.horizons = tuple(horizons)
        self.baseline_samples = baseline_samples
        self.rng = np.random.default_rng(seed)
        self.events = events
        self._prepare_baselines()
        self.table = self._measure()

    # -- unconditional same-clock-time baselines -----------------------------
    def _prepare_baselines(self) -> None:
        C = self.grid.C
        self.base_mean, self.base_up, self.base_dn = {}, {}, {}
        for h in self.horizons:
            D = C[:, h:] - C[:, :-h]
            cnt = np.sum(~np.isnan(D), 0).astype(float)
            cnt[cnt == 0] = np.nan
            with np.errstate(invalid="ignore"):
                self.base_mean[h] = np.nansum(D, 0) / cnt
                self.base_up[h] = np.nansum(D > 0, 0) / cnt
                self.base_dn[h] = np.nansum(D < 0, 0) / cnt

    # -- per-event measurements ---------------------------------------------
    def _measure(self) -> pd.DataFrame:
        g, cfg, H, L, C = self.grid, self.cfg, self.grid.H, self.grid.L, self.grid.C
        recs = []
        for e in self.events:
            if e.kind not in BLOCK_KINDS and e.kind not in FUNNEL_KINDS:
                continue
            loc = g.locate(e.available_at)
            rec = dict(name=e.name, kind=e.kind, tf=e.tf, direction=e.direction,
                       available_at=e.available_at, price=e.price,
                       setup=e.meta.get("setup"), reason=e.meta.get("reason"),
                       level_kind=e.meta.get("level_kind"), confluence=e.meta.get("confluence"))
            if loc is None or e.direction == 0:
                recs.append(rec)
                continue
            r, k = loc
            d = e.direction
            ref = e.meta["entry"] if e.kind == "signal" else C[r, k]
            rec.update(row=r, minute=k, ref=ref, tod=f"{(cfg.session_start.hour * 60 + cfg.session_start.minute + k + 1) // 60:02d}:"
                                                     f"{(cfg.session_start.minute + k + 1) % 60:02d}")
            for h in self.horizons:
                if k + h < g.n_min:
                    rec[f"fwd{h}"] = d * (C[r, k + h] - ref)
                    rec[f"base{h}"] = d * self.base_mean[h][k]
                    rec[f"basehit{h}"] = self.base_up[h][k] if d == 1 else self.base_dn[h][k]
            hmax = max(self.horizons)
            if k + hmax < g.n_min:
                hi, lo = np.nanmax(H[r, k + 1:k + hmax + 1]), np.nanmin(L[r, k + 1:k + hmax + 1])
                rec["mfe"] = (hi - ref) if d == 1 else (ref - lo)
                rec["mae"] = (ref - lo) if d == 1 else (hi - ref)
            if e.kind == "signal":
                rec.update(self._signal_outcomes(e, r, k))
            recs.append(rec)
        return pd.DataFrame(recs)

    def _signal_outcomes(self, e: Event, r: int, k: int) -> dict:
        g, d, m = self.grid, e.direction, e.meta
        H, L, C, sq = g.H, g.L, g.C, g.sq_idx
        entry, stop, risk = m["entry"], m["stop"], m["risk"]
        same = np.array([L[r, k] <= stop if d == 1 else H[r, k] >= stop])
        out = dict(entry=entry, stop=stop, risk=risk, rr_obstacle=m["rr"], obstacle=m["obstacle_kind"],
                   weekday=m.get("weekday"))
        for tr in (1.0, 2.0):
            out[f"R_{tr:g}R"] = float(r_bracket(H[[r]], L[[r]], C[[r]], k, [entry], [stop], d, sq, tr, same)[0])
        # random-entry benchmark: same clock minute, same direction, same stop size, other days
        rows = np.where(~np.isnan(C[:, k]) & (np.arange(len(C)) != r))[0]
        if len(rows) > self.baseline_samples:
            rows = self.rng.choice(rows, self.baseline_samples, replace=False)
        if len(rows):
            ent = C[rows, k]
            stp = ent - d * risk
            for tr in (1.0, 2.0):
                rb = r_bracket(H[rows], L[rows], C[rows], k, ent, stp, d, sq, tr)
                out[f"base_R_{tr:g}R"] = float(np.nanmean(rb))
                out[f"base_hit_{tr:g}R"] = float(np.nanmean(rb == tr))
        return out

    # -- summaries ------------------------------------------------------------
    def block_summary(self) -> pd.DataFrame:
        t = self.table[self.table.kind.isin(BLOCK_KINDS) & (self.table.direction != 0)]
        n_sess = len(self.grid.sessions)
        rows = []
        for name, grp in t.groupby("name"):
            row = dict(event=name, n=len(grp), per_session=len(grp) / n_sess)
            for h in self.horizons:
                x = grp[f"fwd{h}"].dropna() if f"fwd{h}" in grp else pd.Series(dtype=float)
                b = grp[f"base{h}"].dropna() if f"base{h}" in grp else pd.Series(dtype=float)
                row[f"mean{h}"] = x.mean() if len(x) else np.nan
                if h == max(self.horizons):
                    # t-stats on tiny samples are misleading (one lucky day dominates): hide below 30
                    row[f"t{h}"] = x.mean() / (x.std(ddof=1) / np.sqrt(len(x))) if len(x) >= 30 and x.std() > 0 else np.nan
                    row[f"hit{h}"] = (x > 0).mean() if len(x) else np.nan
                    row[f"base_hit{h}"] = grp[f"basehit{h}"].mean() if f"basehit{h}" in grp else np.nan
                    row[f"edge{h}"] = row[f"mean{h}"] - (b.mean() if len(b) else 0)
            row["mfe_med"] = grp["mfe"].median() if "mfe" in grp else np.nan
            row["mae_med"] = grp["mae"].median() if "mae" in grp else np.nan
            rows.append(row)
        return pd.DataFrame(rows).sort_values("event").reset_index(drop=True)

    def signal_table(self) -> pd.DataFrame:
        return self.table[self.table.kind == "signal"].reset_index(drop=True)

    def signal_summary(self) -> pd.DataFrame:
        s = self.signal_table()
        if s.empty:
            return pd.DataFrame()
        rows = []
        for setup, grp in [("ALL", s), *s.groupby("setup")]:
            r2 = grp["R_2R"].dropna()
            rows.append(dict(
                setup=setup, n=len(grp),
                p_2R_first=(r2 == 2).mean(), p_stop=(r2 == -1).mean(),
                p_timeout=((r2 != 2) & (r2 != -1)).mean(), mean_R_2R=r2.mean(),
                mean_R_1R=grp["R_1R"].mean(),
                random_p_2R=grp.get("base_hit_2R", pd.Series(dtype=float)).mean(),
                random_mean_R_2R=grp.get("base_R_2R", pd.Series(dtype=float)).mean(),
                median_risk_pts=grp["risk"].median(), median_rr_obstacle=grp["rr_obstacle"].median()))
        return pd.DataFrame(rows)

    def funnel(self) -> pd.DataFrame:
        t = self.table[self.table.kind.isin(FUNNEL_KINDS)].copy()
        if t.empty:
            return pd.DataFrame()
        t["reason"] = t["reason"].fillna("")
        f = t.groupby(["setup", "kind", "reason"]).size().rename("count").reset_index()
        order = {k: i for i, k in enumerate(FUNNEL_KINDS)}
        f["_o"] = f["kind"].map(order)
        return f.sort_values(["setup", "_o", "reason"]).drop(columns="_o").reset_index(drop=True)

    # -- report -------------------------------------------------------------
    def write(self, out_dir: str, data_label: str) -> str:
        os.makedirs(out_dir, exist_ok=True)
        blocks, sigsum, fun = self.block_summary(), self.signal_summary(), self.funnel()
        self.table.to_csv(os.path.join(out_dir, "events.csv"), index=False)
        blocks.to_csv(os.path.join(out_dir, "summary_events.csv"), index=False)
        self.signal_table().to_csv(os.path.join(out_dir, "signals.csv"), index=False)
        sigsum.to_csv(os.path.join(out_dir, "summary_signals.csv"), index=False)
        fun.to_csv(os.path.join(out_dir, "funnel.csv"), index=False)

        g, hmax = self.grid, max(self.horizons)
        lines = [f"# SMC playbook event study\n",
                 f"Data: {data_label} -- {len(g.sessions)} sessions, {g.sessions[0]} to {g.sessions[-1]}.\n",
                 "All returns are NIFTY **spot points**, signed so that + means the playbook's direction "
                 "was right. Option P&L comes later (delta, theta, IV and costs).\n"]
        lines += ["## 1. Full playbook signals\n",
                  "2R bracket on spot: stop at the playbook stop, target at 2R, otherwise exit at "
                  f"{self.cfg.square_off.strftime('%H:%M')}. A stop and target in the same minute counts as a stop. "
                  "`random_*` = same clock minute, same direction, same stop size, random other days. "
                  "For a driftless market p_2R_first ~ 0.33 among resolved trades is break-even.\n",
                  _md(sigsum, "{:.3f}") if not sigsum.empty else "_No signals were generated._\n"]
        lines += ["## 2. Where setups die (funnel)\n",
                  "Read top to bottom per setup: confirmed on 5M -> 1M CHOCH -> 1M FVG -> entry -> gates.\n",
                  _md(fun)]
        cols = ["event", "n", "per_session"] + [f"mean{h}" for h in self.horizons] + \
               [f"t{hmax}", f"hit{hmax}", f"base_hit{hmax}", f"edge{hmax}", "mfe_med", "mae_med"]
        lines += ["## 3. Building blocks\n",
                  f"`mean{{h}}` = average signed move after h minutes (pts). `edge{hmax}` = mean minus the "
                  f"same-clock-time baseline. `t{hmax}` is a naive t-stat: events overlap and cluster, so "
                  f"treat |t| < 3 as noise, and with ~{len(blocks)} event types a couple will cross 2 by luck.\n",
                  _md(blocks[[c for c in cols if c in blocks.columns]])]
        lines += ["## How to use this\n",
                  "1. Run it on real data with the defaults first. Do not tune before you have looked.\n",
                  "2. Run the ablations (README) to see which layer adds value.\n",
                  "3. Only an edge that survives on data you did not look at while choosing settings counts.\n"]
        path = os.path.join(out_dir, "report.md")
        with open(path, "w") as f:
            f.write("\n".join(lines))
        return path


# ----------------------------------------------------------------------------
def _t(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


def _apply_overrides(cfg: SMCConfig, items: list[str]) -> SMCConfig:
    """--set FIELD=VALUE with Python literals. Times are written "HH:MM", e.g.
    --set square_off="'15:00'"   or
    --set entry_windows="(('09:30','15:15',('fib_pullback','sweep_reclaim','breakout_retest')),)"
    """
    names = {f.name for f in fields(cfg)}
    for it in items or []:
        key, _, val = it.partition("=")
        if key not in names:
            raise SystemExit(f"unknown config field: {key}")
        v = ast.literal_eval(val)
        if key in ("session_start", "session_end", "square_off"):
            v = _t(v)
        elif key == "entry_windows":
            v = tuple((_t(a), _t(b), tuple(s)) for a, b, s in v)
        setattr(cfg, key, v)
    return cfg


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", help="1-minute NIFTY spot CSV (datetime/open/high/low/close)")
    p.add_argument("--timestamp-is-end", action="store_true", help="vendor stamps bars by their end time")
    p.add_argument("--synthetic", type=int, default=0, help="use N sessions of random-walk data instead")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--out", default="results")
    p.add_argument("--horizons", type=int, nargs="+", default=[15, 30, 60])
    p.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE",
                   help="override a config field, e.g. --set fib_requires_confluence=False")
    a = p.parse_args(argv)

    cfg = _apply_overrides(SMCConfig(), a.set)
    if a.data:
        df = load_minute_csv(a.data, a.timestamp_is_end, cfg.session_start, cfg.session_end)
        keep_out(df.ts.dt.date.unique())
        label = os.path.basename(a.data)
    else:
        n = a.synthetic or 250
        df = random_walk_minutes(n, seed=a.seed)
        label = f"SYNTHETIC random walk ({n} sessions, seed {a.seed}) -- no edge exists by construction"
    events = SMCEngine(cfg).run(df)
    study = EventStudy(df, events, cfg, a.horizons)
    path = study.write(a.out, label)
    ss = study.signal_summary()
    print(f"{len(df):,} minutes, {len(events):,} events -> {path}")
    if not ss.empty:
        print(ss.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
