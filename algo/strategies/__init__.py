from .base import Context, ExitPlan, ExitTrade, LegSpec, Strategy, TradeIntent, UpdateStop
from .orb_buyer import ORBBuyer
from .sellers import IronFlySeller, TrendCreditSpread
from .smc_buyer import SMCBuyer
from .sweep_reclaim import SweepReclaimV1, SweepReclaimV2, SweepReclaimV3


class ORBDebitSpread(ORBBuyer):
    """Same signal as orb_buyer, expressed as a debit spread (buy ATM, sell 4 strikes OTM)."""
    name = "orb_debit_spread"

    def __init__(self, **kw):
        super().__init__(use_debit_spread=True, **kw)


class SMCDebitSpread(SMCBuyer):
    """Same signal as smc_buyer, expressed as a debit spread."""
    name = "smc_debit_spread"

    def __init__(self, **kw):
        super().__init__(use_debit_spread=True, **kw)


REGISTRY = {
    "sweep_reclaim_v1": SweepReclaimV1,     # THE strategy (rulebook v1)
    "sweep_reclaim_v2": SweepReclaimV2,     # rulebook v2
    "sweep_reclaim_v3": SweepReclaimV3,     # rulebook v3
    # benchmarks / research only:
    "smc_buyer": SMCBuyer,
    "orb_buyer": ORBBuyer,
    "smc_debit_spread": SMCDebitSpread,
    "orb_debit_spread": ORBDebitSpread,
    "iron_fly": IronFlySeller,
    "trend_credit_spread": TrendCreditSpread,
}
DEFAULT = ("sweep_reclaim_v1",)


def build(names) -> list[Strategy]:
    return [REGISTRY[n]() for n in names]
