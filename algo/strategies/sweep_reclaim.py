"""sweep_reclaim_v1 -- the single pre-registered strategy (docs/RULEBOOK_v1).

Signal : smc_engine's sweep_reclaim pipeline restricted to PDH/PDL
         (5M sweep + reclaim with a rejection wick -> 1M CHOCH -> 1M FVG -> retest that holds).
Spot reference: the CLOSE of the retest bar. Stop and target are fixed spot levels set from it
         here; they do not move when the option fills a little later at a different spot.
Option : ATM CE for longs, ATM PE for shorts (contract master picks expiry and strike).
Exits  : spot stop = sweep wick -/+ buffer; target = reference + target_r x R on spot;
         time stop 15:00; no trailing, no partials (1 lot). Square-off and the
         daily lockout are enforced by the risk guard.
Every intent carries tags for the breakdowns: level, gap day, regime, VIX,
days to expiry.
"""
from __future__ import annotations

from datetime import time

from smc_engine.config import SMCConfig
from smc_engine.playbook import SMCEngine

from .base import Context, ExitPlan, LegSpec, Strategy, TradeIntent


class SweepReclaimV1(Strategy):
    name = "sweep_reclaim_v1"
    category = "long_premium"
    rulebook_path = "config/rulebook_v1.json"

    def __init__(self, smc_cfg: SMCConfig | None = None, target_r: float = 2.0, time_exit: time = time(15, 0)):
        if smc_cfg is None:
            from ..rulebook import Rulebook
            rb = Rulebook.load(self.rulebook_path)
            smc_cfg, target_r, time_exit = rb.smc_config(), *rb.strategy_kwargs().values()
        self.engine = SMCEngine(smc_cfg)
        self.target_r = target_r
        self.time_exit = time_exit
        self.last_events: list = []
        self.funnel: dict = {}

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        self.last_events = self.engine.on_minute(ctx.bar)
        out = []
        for e in self.last_events:
            key = e.kind if e.kind not in ("signal_skipped", "trigger_cancelled", "trigger_reset", "setup_rejected") \
                else f"{e.kind}:{e.meta.get('reason')}"
            self.funnel[key] = self.funnel.get(key, 0) + 1
            if e.kind != "signal" or e.meta.get("setup") != "sweep_reclaim":
                continue
            d, m = e.direction, e.meta
            s = ctx.state
            gap = s.prev_high is not None and (s.open > s.prev_high or s.open < s.prev_low)
            plan = ExitPlan("spot", spot_stop=m["stop"], spot_target=m["entry"] + d * self.target_r * m["risk"],
                            trail=False, time_exit=self.time_exit)
            tags = dict(level_kind=m.get("level_kind"), level=m.get("level"), gap_day=gap, regime=ctx.regime,
                        vix=s.vix, dte=ctx.dte, expiry_day=ctx.dte == 0, direction=d)
            out.append(TradeIntent(self.name, self.category, d, [LegSpec("CE" if d == 1 else "PE", 0, +1)], plan,
                                   ctx.now, ctx.bar.close, "sweep_reclaim",
                                   dict(smc_entry=m["entry"], spot_ref=m["entry"], smc_risk=m["risk"],
                                        fvg_top=m.get("fvg_top"), fvg_bottom=m.get("fvg_bottom"), tags=tags)))
        return out


class SweepReclaimV2(SweepReclaimV1):
    """sweep_reclaim_v2 (rulebook v2): the same intent, option and exits as v1. The rulebook's engine config
    adds 15M equal highs/lows and round numbers and enters at the 5M setup bar's close (no 1M trigger)."""
    name = "sweep_reclaim_v2"
    rulebook_path = "config/rulebook_v2.json"

    def on_bar(self, ctx: Context) -> list[TradeIntent]:
        """entry.one_position: several levels swept by one bar give one trade (the first level registered);
        a bar with setups in both directions gives none. Same rule as algo.research.one_position."""
        out = super().on_bar(ctx)
        if len({i.direction for i in out}) > 1:
            self.funnel["signal_skipped:both_directions"] = self.funnel.get("signal_skipped:both_directions", 0) + 1
            return []
        return out[:1]


class SweepReclaimV3(SweepReclaimV2):
    """sweep_reclaim_v3 (rulebook v3): v2's entry, option and exits. The rulebook's engine config adds 15M fair value gaps, three-touch
    support/resistance and 15M swings, and trades only with the 15M trend."""
    name = "sweep_reclaim_v3"
