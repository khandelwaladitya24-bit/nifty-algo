"""Load the pre-registered rulebook and turn it into engine configuration.

The rulebook JSON is the single source of truth. Its SHA-256 (of the canonical
JSON) is stamped on every report and in the variants log, so any result can be
traced to the exact rules that produced it.

Accounts (senior review, Dec 2026):
  research  hypothetical Rs 2,00,000; EVERY signal trades 1 lot so the edge is measured on
            all of them; whether the paper budget would have allowed the trade is recorded
  paper     the same Rs 2,00,000 with the paper limits enforced: 0.25% planned loss per trade,
            0.5% a day, a hard premium-at-risk cap, emergency flatten
  live      disabled in v1 -- run.py and live.py refuse a non-paper broker

Sensitivity variants may change ONLY the four parameters under "sensitivity",
one at a time, to the listed values; anything else raises.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from smc_engine.config import SMCConfig

from .config import AlgoConfig, Profile
from .reference import calendar_fingerprint, load_event_days

CORE = ("sweep_min_penetration_pts", "rejection_wick_min_frac", "stop_buffer_pts", "target_r")
_PATHS = {"sweep_min_penetration_pts": ("setup_5m",), "rejection_wick_min_frac": ("setup_5m",),
          "stop_buffer_pts": ("exit",), "target_r": ("exit",)}


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def file_sha(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


@dataclass
class Rulebook:
    raw: dict
    path: str

    @classmethod
    def load(cls, path: str = "config/rulebook_v1.json") -> "Rulebook":
        with open(path) as f:
            return cls(json.load(f), path)

    @property
    def hash(self) -> str:
        canon = json.dumps(self.raw, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()[:16]

    @property
    def version(self) -> str:
        return self.raw["version"]

    @property
    def short(self) -> str:
        """"v1", "v2": for report text."""
        return self.version.replace("rulebook-", "")

    @property
    def ci_pct(self) -> str:
        return f"{(1 - self.raw['statistics']['alpha']) * 100:g}%"

    @property
    def live_enabled(self) -> bool:
        return bool(self.raw.get("accounts", {}).get("live", {}).get("enabled", False))

    def core_values(self) -> dict:
        return {k: self.raw[_PATHS[k][0]][k] for k in CORE}

    def sensitivity_variants(self) -> list["Rulebook"]:
        """One-at-a-time: each parameter moved to each listed value, the others as frozen."""
        out = []
        for k, vals in self.raw["sensitivity"]["values"].items():
            for v in vals:
                out.append(self.variant(**{k: v}))
        return out

    def variant(self, **core) -> "Rulebook":
        raw = copy.deepcopy(self.raw)
        allowed = raw["sensitivity"]["values"]
        for k, v in core.items():
            if k not in CORE:
                raise ValueError(f"{k} is not a sensitivity parameter; changing it makes a new rulebook version")
            if v != self.core_values()[k] and v not in allowed[k]:
                raise ValueError(f"{k}={v} is outside the pre-registered values {allowed[k]}")
            raw[_PATHS[k][0]][k] = v
        raw["_variant_of"] = self.hash
        return Rulebook(raw, self.path)

    # -- no-trade calendars --------------------------------------------------------------
    def calendar(self, key: str) -> frozenset:
        """Dates of one calendar file under `no_trade`. v2 on: a missing file, or dates that differ from the frozen
        fingerprint, stop the run. v1 has neither key: a missing file still means "no dates", as tagged."""
        nt = self.raw["no_trade"]
        path, frozen = nt.get(key, ""), nt.get("calendar_fingerprints")
        days = load_event_days(path, required="extra_calendar" in nt)
        if frozen is not None:
            got = calendar_fingerprint(days, frozen["through"])
            if got != frozen.get(path):
                raise SystemExit(f"{path}: its dates up to {frozen['through']} are not the ones frozen in {self.version} "
                                 f"(fingerprint {got}, rulebook {frozen.get(path)}). Only later dates may be added.")
        return days

    def no_trade_days(self) -> frozenset:
        """Every date the strategy may not trade: events, NSE holidays and (v2) the extra calendar."""
        out = self.calendar("event_calendar") | self.calendar("holiday_calendar")
        return out | self.calendar("extra_calendar") if "extra_calendar" in self.raw["no_trade"] else out

    # -- translation into engine settings ----------------------------------------------
    def smc_config(self) -> SMCConfig:
        r = self.raw
        if r["setup_5m"].get("arms_per_level", 1) != 1:
            raise SystemExit("setup_5m.arms_per_level must be 1: the engine uses a level up at its first sweep")
        s5, t1, en = r["setup_5m"], r["trigger_1m"], r["entry"]
        n = t1["swing_bars_each_side"]
        return SMCConfig(
            setups_enabled=("sweep_reclaim",),
            setup_level_kinds=tuple(r["levels"]["kinds"]),
            round_number_step=float(r["levels"].get("round_number_step", 100.0)) if r["levels"].get("round_numbers") else 0.0,
            round_number_span=float(r["levels"].get("round_number_span", 400.0)),
            eq_tolerance_points=float(r["levels"].get("equal_levels", {}).get("tolerance_pts", 8.0)),
            eq_min_separation_bars=int(r["levels"].get("equal_levels", {}).get("min_separation_bars", 3)),
            eq_lookback_sessions=int(r["levels"].get("equal_levels", {}).get("lookback_sessions", 3)),
            sweep_entry=en.get("mode", "1m_retest"),
            swing_level_tfs=tuple(r["levels"].get("clear_swings", {}).get("timeframes_min", ())),      # v3 on
            sr_touches=int(r["levels"].get("support_resistance", {}).get("touches", 0)),
            fvg_level_tf=int(r["levels"].get("fair_value_gaps", {}).get("timeframe_min", 0)),
            fvg_min_points=float(r["levels"].get("fair_value_gaps", {}).get("min_points", 0.5)),
            fvg_min_atr=float(r["levels"].get("fair_value_gaps", {}).get("min_atr", 0.10)),
            level_life_sessions=int(r["levels"].get("life_sessions", 3)),
            trend_tf=int(r.get("trend", {}).get("timeframe_min", 0)),
            strict_incomplete_bars="incomplete_bars" in s5,
            price_tolerance=float(r.get("rounding", {}).get("tolerance_pts", 0.0)),
            sweep_min_penetration=s5["sweep_min_penetration_pts"],
            rejection_wick_min_frac=s5["rejection_wick_min_frac"],
            require_trend_colored_body=False,
            swing_n={1: n, 5: 2, 15: 2, 60: 2},
            atr_period=t1["atr_period"],
            atr_exclude_overnight_gap=True,
            min_regular_session_bars=r["levels"].get("min_regular_session_bars", 0),
            deadline_covers_retest=bool(t1.get("deadline_covers_retest", False)),
            micro_swing_lookback_min=t1["micro_swing_lookback_min"],
            trigger_timeout_min=t1["trigger_timeout_min"],
            fvg1_window_bars=t1["fvg_window_bars"],
            fvg1_min_points=t1["fvg_min_points"],
            fvg1_min_atr=t1["fvg_min_atr"],
            retest_timeout_bars=t1["retest_timeout_bars"],
            retest_mode="close_confirm",
            stop_buffer_points=r["exit"]["stop_buffer_pts"],
            entry_windows=((_t(en["window_start"]), _t(en["window_end"]), ("sweep_reclaim",)),),
            # the rulebook has no obstacle R:R gate, stop-size gate or cooldown: sizing decides
            min_rr=0.0, min_stop_points=0.0, max_stop_points=1e9, signal_cooldown_min=0,
            require_htf_alignment=False,
        )

    def profile(self, account: str = "research") -> Profile:
        a = self.raw["accounts"]
        paper = a["paper"]
        if account == "research":
            r = a["research"]
            return Profile("rulebook_research", r["capital"], ("long_premium",), (self.raw["strategy"],),
                           risk_per_trade=paper["risk_per_trade"], max_premium_frac=paper["max_premium_frac"],
                           max_premium_at_risk=paper["max_premium_at_risk_rupees"],
                           daily_loss_limit=paper["daily_loss_limit"],
                           # v2 says null: every signal trades, the paper cap is only recorded. v1 has no key: the paper cap
                           max_trades_per_day=r.get("max_trades_per_day", paper["max_trades_per_day"]),
                           paper_trades_per_day=paper["max_trades_per_day"],
                           max_open_trades=paper["max_open_trades"], max_lots=r["lots"])
        if account == "paper":
            return Profile("rulebook_paper", paper["capital"], ("long_premium",), (self.raw["strategy"],),
                           risk_per_trade=paper["risk_per_trade"], max_premium_frac=paper["max_premium_frac"],
                           max_premium_at_risk=paper["max_premium_at_risk_rupees"],
                           daily_loss_limit=paper["daily_loss_limit"], max_trades_per_day=paper["max_trades_per_day"],
                           max_open_trades=paper["max_open_trades"], max_lots=paper["lots"])
        raise ValueError(f"unknown account {account!r}: live trading is disabled in {self.version}")

    def algo_config(self, account: str = "research", live: bool = False, **overrides) -> AlgoConfig:
        """account="research": every signal 1 lot, the paper limits recorded per trade (not enforced).
        account="paper": the paper limits enforced (shows what the Rs 500 / Rs 1,000 budget would allow).
        live=True: the forward paper period on a live feed -- wall-clock fills against live quotes
        ('touch'). The rulebook's forward paper period uses account="research", live=True."""
        r = self.raw
        o, od, ex, rm = r["option_selection"], r["orders"], r["exit"], r["risk_model"]
        paper = r["accounts"]["paper"]
        research = account == "research"
        end = _t(r["entry"]["window_end"])
        cfg = AlgoConfig(
            profile=self.profile(account), smc=self.smc_config(),
            no_new_entries_after=(datetime.combine(date.today(), end) + timedelta(minutes=1)).time(),  # bar END stamps
            square_off=_t(ex["square_off"]),
            chase_steps=od["chase_steps"], chase_frac=od["chase_frac"],
            marketable_buffer_ticks=od["marketable_buffer_ticks"],
            reprice_interval_sec=od["reprice_interval_sec"], entry_timeout_sec=od["entry_timeout_sec"],
            cancel_if_spot_beyond_r=od["cancel_if_spot_beyond_r"], cancel_if_stop_touched=od["cancel_if_stop_touched"],
            exit_max_failures=od["exit_max_failures"],
            single_lot_exit=ex["single_lot_exit"],
            max_spread_abs=o["max_spread_abs"], max_spread_frac=o["max_spread_frac"],
            min_premium=o["min_premium"], max_premium=o["max_premium"],
            max_quote_age_sec=o["max_quote_age_sec"],
            no_trade_dates=(self.no_trade_days() if r.get("stage1", {}).get("apply_no_trade_calendar")   # as in Stage 1
                            else self.calendar("event_calendar")),
            holidays=tuple(sorted(self.calendar("holiday_calendar"))),
            require_contract_master=True, size_every_signal=research,
            skip_entry_in_exit_minute=bool(r.get("stage1", {}).get("one_position_at_a_time")),
            touch_before_time_stop="exit_definition" in r,   # v2: exit_definition.time_stop
            emergency_loss_mult=paper["emergency_loss_mult"],
            stop_horizon_min=rm["stop_horizon_min"], iv_shock_vol_pts=rm["iv_shock_vol_pts"],
            exit_spread_mult=rm["exit_spread_mult"],
            fill_model="touch" if (live or not research) else "minute_conservative",
        )
        for key, v in overrides.items():
            if not hasattr(cfg, key):
                raise AttributeError(f"AlgoConfig has no field {key}")
            setattr(cfg, key, v)
        return cfg

    def strategy_kwargs(self) -> dict:
        ex = self.raw["exit"]
        return dict(target_r=ex["target_r"], time_exit=_t(ex["time_stop"]))

    # -- windows (frozen from the data actually available) ------------------------------
    def windows_path(self) -> str:
        return self.raw["windows"]["frozen_file"]

    def frozen_windows(self, path: str | None = None) -> dict:
        path = path or self.windows_path()
        if not os.path.exists(path):
            raise SystemExit(f"{path} not found: run `python -m algo.research windows --spot ... --options ...` "
                             "once, commit the file with the rulebook tag, and never edit it afterwards")
        with open(path) as f:
            return json.load(f)

    def window(self, name: str, path: str | None = None) -> tuple[date, date]:
        w = self.frozen_windows(path)["windows"]
        if name not in w or w[name] is None:
            raise SystemExit(f"window {name!r} is not available: {self.frozen_windows(path).get('note', '')}")
        a, b = w[name]
        return date.fromisoformat(a), date.fromisoformat(b)

    def refuse_contract_file(self, path: str | None) -> None:
        """option_selection.contract_files (v2 on): on real data only the contracts in the option data count."""
        if path and "contract_files" in self.raw["option_selection"]:
            raise SystemExit(f"refused: --contracts does not belong to {self.version} on real data. Expiries and strikes come "
                             "from the option data, lots from config/reference_data.csv.")
