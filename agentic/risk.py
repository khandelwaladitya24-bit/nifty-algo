"""Risk guard: hard account limits after the orchestrator. Nothing upstream can override it."""
from __future__ import annotations

from .broker import Position


class RiskGuard:
    def __init__(self, account: dict):
        if account.get("real_money"):
            raise RuntimeError("paper only")
        self.a = account
        self.new_day()

    def new_day(self):
        self.realised = 0.0
        self.halted = False

    def on_close(self, net_pnl: float):
        self.realised += net_pnl
        if self.realised <= -abs(self.a["daily_loss_limit"]):
            self.halted = True

    def check(self, pos: Position, open_positions: int) -> str | None:
        if self.halted:
            return "daily_loss_limit"
        if open_positions >= self.a.get("max_open_positions", 1):
            return "max_open_positions"
        outlay_cap = self.a.get("max_premium_outlay")
        if outlay_cap is not None and pos.contract and pos.entry_price * pos.qty > outlay_cap:
            return "premium_outlay_cap"
        return None
