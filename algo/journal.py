"""SQLite journal + notifications, both fed from the event bus.

The journal is what makes crash recovery possible: on restart the live runner
reads open trades from here and reconciles them with the broker's positions
before it allows a single new order.
"""
from __future__ import annotations

import json
import sqlite3
import urllib.parse
import urllib.request

from .events import EventBus, FillEvent, OrderEvent, RiskEvent, TradeEvent

SCHEMA = """
create table if not exists orders(ts text, order_id int, trade_id int, contract text, side int, qty int,
                                  limit_px real, status text, purpose text);
create table if not exists fills(ts text, order_id int, trade_id int, contract text, side int, qty int,
                                 price real, cost real, purpose text, mid_at_submit real);
create table if not exists trades(ts text, trade_id int, kind text, strategy text, detail text);
create table if not exists risk(ts text, kind text, severity text, strategy text, detail text);
"""


class Journal:
    def __init__(self, bus: EventBus, path: str = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        bus.subscribe(OrderEvent, self._order)
        bus.subscribe(FillEvent, self._fill)
        bus.subscribe(TradeEvent, self._trade)
        bus.subscribe(RiskEvent, self._risk)

    def _order(self, e: OrderEvent):
        self.db.execute("insert into orders values(?,?,?,?,?,?,?,?,?)",
                        (str(e.ts), e.order_id, e.trade_id, e.contract, e.side, e.qty, e.limit, e.status, e.purpose))

    def _fill(self, e: FillEvent):
        self.db.execute("insert into fills values(?,?,?,?,?,?,?,?,?,?)",
                        (str(e.ts), e.order_id, e.trade_id, str(e.contract), e.side, e.qty, e.price, e.cost,
                         e.purpose, e.mid_at_submit))

    def _trade(self, e: TradeEvent):
        self.db.execute("insert into trades values(?,?,?,?,?)",
                        (str(e.ts), e.trade_id, e.kind, e.strategy, json.dumps(e.detail, default=str)))

    def _risk(self, e: RiskEvent):
        self.db.execute("insert into risk values(?,?,?,?,?)", (str(e.ts), e.kind, e.severity, e.strategy, e.detail))

    def commit(self):
        self.db.commit()

    def net_positions(self) -> dict[str, int]:
        """Signed quantity per contract implied by the journal's fills."""
        rows = self.db.execute("select contract, sum(side*qty) from fills group by contract").fetchall()
        return {c: q for c, q in rows if q}


class TelegramNotifier:
    """Sends kill-switch / fill / trade alerts to a Telegram chat. Failures never stop trading."""

    def __init__(self, bus: EventBus, token: str, chat_id: str, fills: bool = False):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
        bus.subscribe(RiskEvent, lambda e: e.severity != "info" and self.send(f"⚠️ {e.kind}: {e.detail}"))
        bus.subscribe(TradeEvent, lambda e: self.send(f"{e.kind.upper()} #{e.trade_id} {e.strategy} "
                                                     f"{json.dumps(e.detail, default=str)}"))
        if fills:
            bus.subscribe(FillEvent, lambda e: self.send(f"fill {e.contract} {e.side * e.qty} @ {e.price}"))

    def send(self, text: str) -> None:
        try:
            data = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text[:3500]}).encode()
            urllib.request.urlopen(self.url, data=data, timeout=3)
        except Exception:
            pass
