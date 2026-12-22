"""Planned loss vs maximum loss for a bought option with a SPOT stop.

A spot stop does not guarantee an option exit price. Delta x distance ignores
gamma (delta shrinks as spot moves against a long option), time decay, a fall
in implied volatility, the spread paid twice and slippage. So the planned loss
is computed by FULL REVALUATION of the option at the stop:

    entry  = ask + marketable buffer (what the chase pays at worst)
    at the stop, h minutes later (h = stop_horizon_min, capped at the time stop):
        F_s   = S_stop x e^{r T_s}              T_s = business time left at that moment
        sigma = IV now - iv_shock               (IV implied from today's mid; shock is adverse)
        exit  = Black76(F_s, K, T_s, sigma) - half spread x exit_spread_mult - slippage ticks
    planned loss (Rs) = (entry - exit) x qty + round-trip costs(entry, exit, qty)
    maximum loss (Rs) = entry x qty + round-trip costs(entry, 0.05, qty)   <- premium can go to ~0

Every per-unit amount, the spread included, is multiplied by the traded
quantity. The model uses the option's own implied vol, so with no move and no
time it reprices to today's mid exactly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from .costs import CostModel
from .pricing import black76, business_year_frac, greeks, implied_vol


@dataclass
class OptionRisk:
    entry_px: float
    exit_px_at_stop: float
    loss_per_unit: float
    planned_loss: float          # Rs, for qty
    max_loss: float              # Rs, for qty
    delta_only_estimate: float   # Rs, the old |delta| x distance shortcut, for comparison
    iv: float
    delta: float
    horizon_min: float

    def as_dict(self) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


def option_risk(contract, quote, spot: float, stop_spot: float, now: datetime, qty: int, cfg,
                costs: CostModel, time_stop=None) -> OptionRisk:
    r, tick = cfg.risk_free, cfg.tick
    T0 = business_year_frac(now, contract.expiry, cfg.session_start, cfg.session_end, cfg.holidays,
                            cfg.sim_overnight_weight)
    F0 = spot * math.exp(r * T0)
    iv = implied_vol(quote.mid, F0, contract.strike, T0, r, contract.right) or cfg.sim_iv
    delta = greeks(F0, contract.strike, T0, r, iv, contract.right)["delta"] if T0 > 0 else 0.0

    h = timedelta(minutes=cfg.stop_horizon_min)
    t_stop = now + h
    if time_stop is not None:
        cap = datetime.combine(now.date(), time_stop)
        t_stop = max(now, min(t_stop, cap))
    T1 = business_year_frac(t_stop, contract.expiry, cfg.session_start, cfg.session_end, cfg.holidays,
                            cfg.sim_overnight_weight)
    stop_level = stop_spot - (1 if contract.right == "CE" else -1) * cfg.stop_slip_points
    F1 = stop_level * math.exp(r * T1)
    sigma1 = max(0.01, iv - cfg.iv_shock_vol_pts / 100.0)
    model = black76(F1, contract.strike, T1, r, sigma1, contract.right)

    entry = quote.ask + cfg.marketable_buffer_ticks * tick
    exit_px = max(tick, model - cfg.exit_spread_mult * quote.spread / 2 - cfg.stop_slippage_ticks * tick)
    loss_unit = max(0.0, entry - exit_px)
    d = now.date()
    planned = loss_unit * qty + costs.round_trip(entry, exit_px, qty, True, on=d)
    max_loss = entry * qty + costs.round_trip(entry, tick, qty, True, on=d)
    delta_only = abs(delta) * abs(spot - stop_spot) * qty + quote.spread / 2 * qty + \
        costs.round_trip(quote.mid, quote.mid, qty, True, on=d)
    return OptionRisk(entry, exit_px, loss_unit, planned, max_loss, delta_only, iv, delta,
                      (t_stop - now).total_seconds() / 60)
