"""PaperBroker: simulated fills only. There is no code path to a real broker in this package.

Two vehicles, chosen by the instrument file:
  atm_option   buy 1 lot of an option (CE long / PE short; at the money unless the instrument file
               says itm_steps) from 1-minute option candles,
               with a modelled bid/ask and the conservative minute fill model (see the
               instrument file); dated lot sizes and costs from the repo's reference data
  underlying   trade the signal series itself (a future, a stock): next-open entry, slippage,
               basis-point costs

Exits are triggered by the SIGNAL series (spot stop / target / time); the option is then
sold at the modelled bid of that minute (stops at the minute's low).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from .data import Instrument, OptionChain, Session
from .types import Proposal


@dataclass
class Position:
    proposal: Proposal
    entry_idx: int
    entry_time: datetime
    entry_price: float
    qty: int
    planned_loss: float
    entry_cost: float
    contract: dict = field(default_factory=dict)
    candles: pd.DataFrame | None = None
    stop_level: float | None = None   # managed stop (breakeven / trail); None = the proposal's fixed stop
    best_close: float | None = None

    @property
    def stop(self) -> float:
        return self.proposal.spot_stop if self.stop_level is None else self.stop_level


class PaperBroker:
    REAL_MONEY = False   # checked by tests; never change

    def __init__(self, inst: Instrument, chain: OptionChain | None = None):
        self.inst = inst
        self.v = inst.vehicle
        self.kind = self.v["type"]
        self.chain = chain
        self.today = 0.0                    # profit or loss already booked today
        self.balance = float(inst.account.get("capital", 0.0))     # paper money at the start of the day; the caller keeps it up to date
        if self.kind == "futures":
            self.scale = inst.raw.get("point_scale", 1.0)
            self.fut = None
            if self.v.get("price_path"):
                f = pd.read_parquet(self.v["price_path"])
                ts = pd.to_datetime(f.timestamp)
                if getattr(ts.dt, "tz", None) is not None:
                    ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
                f.index = ts
                f = f[~f.index.duplicated()]
                self.fut = {t: (o, h, l, c) for t, o, h, l, c in zip(f.index.to_pydatetime(), f.open, f.high, f.low, f.close)}
        if self.kind == "atm_option":
            from algo.costs import CostModel
            self.cost = CostModel(brokerage_per_order=inst.raw["costs"].get("brokerage_per_order", 20.0),
                                  dated=inst.raw["costs"].get("dated", True))
        self._contract_cache: dict = {}

    def budget(self) -> float:
        """Rupees one trade may risk: a share of the balance, never more than the fixed maximum."""
        share = self.v.get("risk_share")
        return self.v["risk_per_trade"] if not share else max(min(self.v["risk_per_trade"], share * self.balance), 0.0)

    def limits(self) -> dict:
        """The account's hard limits. The daily loss limit shrinks with the balance, it never grows."""
        a = self.inst.account
        return a if not self.v.get("risk_share") else dict(a, daily_loss_limit=min(a["daily_loss_limit"], self.budget()))

    # ------------------------------------------------------------- option helpers
    def _half_spread(self, mid: float) -> float:
        sp = self.v["spread"]
        return max(sp["min"], sp["rel"] * mid) / 2.0

    def contract_for(self, day: date, p: Proposal) -> dict | None:
        exp = self.chain.expiry_for(day, self.v["max_days_to_expiry"], self.v.get("expiry_min_days", 1))
        if exp is None:
            return None
        step = self.v["strike_step"]
        strike = int(round(p.spot_ref / step) * step) - p.direction * self.v.get("itm_steps", 0) * step
        right = "CE" if p.direction == 1 else "PE"
        from algo.reference import lot_size_rule
        lot = lot_size_rule(day, exp) * self.v.get("lots", 1)
        return dict(expiry=exp, strike=strike, right=right, qty=lot)

    def contract_lot(self, day: date) -> int:
        """Units in one lot of the contract bought on `day`."""
        from algo.reference import lot_size_rule
        return lot_size_rule(day, self.chain.expiry_for(day, self.v["max_days_to_expiry"], self.v.get("expiry_min_days", 1)))

    def candles(self, day: date, c: dict) -> pd.DataFrame | None:
        key = (day, c["expiry"], c["strike"], c["right"])
        if key not in self._contract_cache:
            self._contract_cache[key] = self.chain.contract_day(c["expiry"], day, c["strike"], c["right"])
        return self._contract_cache[key]

    def preload(self, wanted: list[tuple[date, dict]]):
        """Read every option file once and keep only the contract-days the proposals need."""
        by_exp: dict = {}
        for day, c in wanted:
            by_exp.setdefault(c["expiry"], set()).add((day, c["strike"], c["right"]))
        for exp, keys in sorted(by_exp.items()):
            if exp not in self.chain.files:
                continue
            df = pd.read_parquet(self.chain.files[exp], columns=["timestamp", "open", "high", "low", "close",
                                                                 "strike", "option_type"])
            ts = pd.to_datetime(df.timestamp)
            if getattr(ts.dt, "tz", None) is not None:
                ts = ts.dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
            df["ts"] = ts
            df["day"] = df.ts.dt.date
            want = pd.DataFrame(list(keys), columns=["day", "strike", "option_type"])
            df = df.merge(want, on=["day", "strike", "option_type"])
            got = {k: g.set_index("ts")[["open", "high", "low", "close"]].sort_index()
                   for k, g in df.groupby(["day", "strike", "option_type"])}
            for (day, strike, right) in keys:
                self._contract_cache[(day, exp, strike, right)] = got.get((day, strike, right))

    @staticmethod
    def _bar(c: pd.DataFrame, t: datetime, max_age_min: int = 0):
        if c is None or len(c) == 0:
            return None
        k = c.index.searchsorted(t, side="right") - 1
        if k < 0:
            return None
        if (t - c.index[k]) > timedelta(minutes=max_age_min):
            return None
        return c.iloc[k]

    def option_bar(self, s: Session, pos: Position, j: int):
        """The option's own candle of this minute, None if it did not trade."""
        return self._bar(pos.candles, s.ts[j])

    # ------------------------------------------------------------- entry / exit
    # ------------------------------------------------------------- futures helpers
    @staticmethod
    def _dated(table, day):
        val = table[0][1]
        for d0, v in table:
            if date.fromisoformat(d0) <= day:
                val = v
        return val

    def futures_qty(self, day: date) -> int:
        if self.v.get("quantity"):
            return int(self.v["quantity"])
        return int(self._dated(self.v["lot_table"], day)) * self.v.get("lots", 1)

    def futures_fill_cost(self, side: int, price: float, qty: int, day: date) -> float:
        c = self.inst.raw["costs"]
        turnover = price * qty
        brokerage = c["brokerage_per_order"]
        txn = self._dated(c["exchange_txn"], day) * turnover
        sebi = c["sebi_per_crore"] / 1e7 * turnover
        stt = self._dated(c["stt_sell"], day) * turnover if side < 0 else 0.0
        stamp = c["stamp_buy"] * turnover if side > 0 else 0.0
        return brokerage + txn + sebi + stt + stamp + c["gst"] * (brokerage + txn + sebi)

    def _fut_bar(self, s: Session, j: int):
        if self.fut is None:
            return s.o[j], s.h[j], s.l[j], s.c[j]
        return self.fut.get(s.ts[j])

    def try_enter(self, s: Session, p: Proposal, fill_idx: int) -> tuple[Position | None, str]:
        if fill_idx >= len(s):
            return None, "no_next_bar"
        if self.kind == "futures":
            fb = self._fut_bar(s, fill_idx)
            if fb is None:
                return None, "no_futures_quote"
            basis = fb[0] - s.o[fill_idx]
            px = fb[0] + p.direction * self.v["slippage_points"] * self.scale
            qty = self.futures_qty(s.day)
            side = 1 if p.direction == 1 else -1
            cost = self.futures_fill_cost(side, px, qty, s.day)
            planned = (p.r_points + (self.v["slippage_points"] * 2 + self.v["stop_extra_points"]) * self.scale) * qty + 2 * cost
            return Position(p, fill_idx, s.ts[fill_idx], px, qty, planned, cost, {"basis": basis}), "filled"
        if self.kind == "underlying":
            px = s.o[fill_idx] + p.direction * self.v["slippage_points"]
            qty = self.v["quantity"]
            cost = self.inst.raw["costs"]["per_order"]
            planned = p.r_points * qty + 2 * cost + self.inst.raw["costs"]["round_trip_bps"] / 1e4 * px * qty
            return Position(p, fill_idx, s.ts[fill_idx], px, qty, planned, cost), "filled"
        c = self.contract_for(s.day, p)
        if c is None:
            return None, "no_expiry_in_data"
        cd = self.candles(s.day, c)
        fill_bar = self._bar(cd, s.ts[fill_idx], 0)
        if fill_bar is None:
            return None, "no_option_quote"
        dec_bar = self._bar(cd, s.ts[p.bar_index], 0)
        ref = max(float(fill_bar.open), float(dec_bar.close) if dec_bar is not None else float(fill_bar.open))
        px = ref + self._half_spread(ref) + self.v["spread"]["entry_extra_ticks"] * self.v["tick"]
        if px < self.v["min_premium"] or px > self.v["max_premium"]:
            return None, "premium_out_of_range"
        cost = self.cost.fill_cost(+1, px, c["qty"], on=s.day)
        if self.v.get("planned_loss") == "model":
            if self.v.get("max_iv_to_rv") and p.tags.get("rv"):
                from algo.pricing import implied_vol, year_frac
                iv = implied_vol(px, float(s.o[fill_idx]), c["strike"], year_frac(s.ts[fill_idx], c["expiry"]), 0.0, c["right"])
                if iv and iv > self.v["max_iv_to_rv"] * p.tags["rv"]:
                    return None, "option_too_expensive"
            planned = self._option_risk(s, p, fill_idx, px, c, cost)
            if self.v.get("spend"):                # put this much money into every trade, or what is left of it
                money = self.v["spend"] if not self.v.get("spend_from_balance") else min(self.v["spend"], self.balance + self.today)
                lot, lots = c["qty"], int(money / (px * c["qty"]))
                while lots > 0 and px * lot * lots + self._option_cost(+1, px, lot * lots, s.day) > money:
                    lots -= 1
                if lots < 1:
                    return None, "not_enough_money"
                c = dict(c, qty=lot * lots, lots=lots)
                cost = self._option_cost(+1, px, c["qty"], s.day)
                planned = self._option_risk(s, p, fill_idx, px, c, cost)
            elif self.v.get("risk_per_trade"):       # as many lots as the risk budget and the premium cap allow
                cap = self.inst.account.get("max_premium_outlay", float("inf"))
                lots = int(min(self.budget() / planned, cap / (px * c["qty"])))
                if lots < 1:
                    return None, "one_lot_risks_too_much"
                c = dict(c, qty=c["qty"] * lots, lots=lots)
                cost = self.cost.fill_cost(+1, px, c["qty"], on=s.day)
                planned = self._option_risk(s, p, fill_idx, px, c, cost)
            return Position(p, fill_idx, s.ts[fill_idx], px, c["qty"], planned, cost, c, cd), "filled"
        # planned loss: delta-approximated move to the spot stop + round-trip costs (documented simplification
        # of the repo's Black-76 full revaluation)
        planned = p.r_points * self.v["planned_loss_delta"] * c["qty"] + 2 * cost
        return Position(p, fill_idx, s.ts[fill_idx], px, c["qty"], planned, cost, c, cd), "filled"

    def _option_cost(self, side: int, px: float, qty: int, day: date) -> float:
        """Charges of one fill. The exchange limits one order to the freeze quantity; more needs several orders."""
        orders = -(-qty // self.v["freeze_quantity"]) if self.v.get("freeze_quantity") else 1
        return self.cost.fill_cost(side, px, qty, new_orders=orders, on=day)

    def _option_risk(self, s: Session, p: Proposal, j: int, px: float, c: dict, cost: float) -> float:
        """Rupees lost if NIFTY goes straight to the first stop: the option's Black-76 value there, at the volatility
        implied by the fill, sold at the bid, plus the charges of both sides."""
        from algo.pricing import black76, implied_vol, year_frac
        T, spot = year_frac(s.ts[j], c["expiry"]), float(s.o[j])
        iv = implied_vol(px, spot, c["strike"], T, 0.0, c["right"])
        there = black76(p.spot_stop, c["strike"], T, 0.0, iv, c["right"]) if iv else max(px - 0.5 * p.r_points, 0.0)
        there = max(there - self._half_spread(there) - self.v["spread"]["stop_extra_ticks"] * self.v["tick"], self.v["tick"])
        return (px - there) * c["qty"] + cost + self._option_cost(-1, there, c["qty"], s.day)

    @staticmethod
    def split(pos: Position) -> Position | None:
        """Take half of the lots (rounded down) out of a position. None if there is only one lot."""
        lots = pos.contract.get("lots", 1)
        if lots < 2:
            return None
        part = lots // 2
        share = part / lots
        half = replace(pos, qty=pos.qty // lots * part, planned_loss=pos.planned_loss * share, entry_cost=pos.entry_cost * share,
                       contract=dict(pos.contract, lots=part))
        pos.qty -= half.qty
        pos.planned_loss -= half.planned_loss
        pos.entry_cost -= half.entry_cost
        pos.contract = dict(pos.contract, lots=lots - part, qty=pos.qty)
        return half

    def new_day(self, s: Session, pos: Position):
        """A carried option needs the new day's candles."""
        if self.kind == "atm_option":
            pos.candles = self.candles(s.day, pos.contract)

    def exit_price(self, s: Session, pos: Position, j: int, reason: str) -> float:
        d = pos.proposal.direction
        if self.kind == "futures":
            basis = pos.contract["basis"]
            slip = self.v["slippage_points"] * self.scale
            if reason == "stop":
                lvl = pos.stop
                gapped = (s.o[j] < lvl) if d == 1 else (s.o[j] > lvl)
                return (s.o[j] if gapped else lvl) + basis - d * (slip + self.v["stop_extra_points"] * self.scale)
            if reason == "target":
                return pos.proposal.spot_target + basis
            fb = self._fut_bar(s, j)
            if reason == "agent":      # decided at the previous close, filled at this bar's open
                return (fb[0] if fb is not None else s.o[j] + basis) - d * slip
            close = fb[3] if fb is not None else s.c[j] + basis
            return close - d * slip
        if self.kind == "underlying":
            slip = self.v["slippage_points"]
            if reason == "stop":
                lvl = pos.stop
                gapped = (s.o[j] < lvl) if d == 1 else (s.o[j] > lvl)
                return (s.o[j] if gapped else lvl) - d * slip
            if reason == "target":
                return pos.proposal.spot_target
            return (s.o[j] if reason == "agent" else s.c[j]) - d * slip
        b = self._bar(pos.candles, s.ts[j], self.v["exit_quote_max_age_min"])
        if b is None:  # no option print for several minutes: last known close, marked down by 5%
            b = self._bar(pos.candles, s.ts[j], 10_000)
            if b is not None:
                px = float(b.close) * 0.95
            else:      # not one print that day: only what exercising it would be worth
                px = max((s.c[j] - pos.contract["strike"]) * d, 0.0)
        elif reason in ("stop", "premium"):
            px = float(b.low) - self._half_spread(float(b.low)) - self.v["spread"]["stop_extra_ticks"] * self.v["tick"]
        elif reason == "agent":
            px = float(b.open) - self._half_spread(float(b.open))
        else:
            px = float(b.close) - self._half_spread(float(b.close))
        return max(px, self.v["tick"])

    def close(self, s: Session, pos: Position, j: int, reason: str) -> dict:
        p = pos.proposal
        px = self.exit_price(s, pos, j, reason)
        if self.kind == "futures":
            gross = (px - pos.entry_price) * p.direction * pos.qty
            costs = pos.entry_cost + self.futures_fill_cost(-1 if p.direction == 1 else 1, px, pos.qty, s.day)
        elif self.kind == "underlying":
            gross = (px - pos.entry_price) * p.direction * pos.qty
            costs = 2 * self.inst.raw["costs"]["per_order"] + \
                self.inst.raw["costs"]["round_trip_bps"] / 1e4 * (pos.entry_price + px) / 2 * pos.qty
        else:
            gross = (px - pos.entry_price) * pos.qty
            costs = pos.entry_cost + self._option_cost(-1, px, pos.qty, s.day)
        net = gross - costs
        spot_exit = {"stop": pos.stop, "target": p.spot_target, "agent": s.o[j]}.get(reason, s.c[j])
        return dict(day=s.day, agent=p.agent, direction=p.direction, decision_time=p.ts, entry_time=pos.entry_time,
                    exit_time=s.ts[j] + timedelta(minutes=0 if reason == "agent" else 1), exit_reason=reason, spot_ref=p.spot_ref,
                    spot_stop=p.spot_stop, spot_target=p.spot_target, spot_exit=spot_exit,
                    r_points=p.r_points, spot_r=(spot_exit - p.spot_ref) * p.direction / p.r_points,
                    contract=f"{pos.contract.get('expiry', '')} {pos.contract.get('strike', '')}{pos.contract.get('right', '')}".strip(),
                    qty=pos.qty, entry_price=round(pos.entry_price, 2), exit_price=round(px, 2),
                    gross_pnl=round(gross, 2), costs=round(costs, 2), net_pnl=round(net, 2),
                    planned_loss=round(pos.planned_loss, 2), net_r=net / pos.planned_loss if pos.planned_loss > 0 else np.nan,
                    **{f"tag_{k}": v for k, v in p.tags.items()})
