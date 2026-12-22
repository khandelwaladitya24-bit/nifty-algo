"""Append-only, hash-chained audit log of every decision the engine makes.

One JSON line per event on the bus: signals (with the rule values), risk decisions
(accepted with the full sizing numbers and the quote used, or rejected with the
reason), every order placed / modified / cancelled / rejected with its client id,
every fill, trade open/close, kill switches, reconciliations and feed alarms.

Each line carries the SHA-256 of the previous line, so a line edited or deleted
after the fact breaks the chain: `python -m algo.audit verify audit/2026-12-01.jsonl`.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sys
from datetime import date, datetime

from .events import EventBus, FillEvent, OrderEvent, RiskEvent, SignalEvent, TradeEvent

GENESIS = "0" * 64


def _plain(x):
    if dataclasses.is_dataclass(x):
        return {k: _plain(v) for k, v in dataclasses.asdict(x).items()}
    if isinstance(x, dict):
        return {str(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [_plain(v) for v in x]
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    if isinstance(x, float) and x != x:
        return None
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return str(x)


class AuditLog:
    def __init__(self, bus: EventBus, dir_: str = "audit"):
        self.dir = dir_
        os.makedirs(dir_, exist_ok=True)
        self._day: date | None = None
        self._fh = None
        self._prev = GENESIS
        self._seq = 0
        for t in (SignalEvent, RiskEvent, OrderEvent, FillEvent, TradeEvent):
            bus.subscribe(t, self.write)

    def _open(self, d: date) -> None:
        if self._fh:
            self._fh.close()
        path = os.path.join(self.dir, f"{d.isoformat()}.jsonl")
        self._prev, self._seq = GENESIS, 0
        if os.path.exists(path):                       # resume the chain after a restart
            with open(path) as f:
                for line in f:
                    rec = json.loads(line)
                    self._prev, self._seq = rec["hash"], rec["seq"]
        self._fh = open(path, "a")
        self._day = d

    def write(self, ev) -> None:
        ts = getattr(ev, "ts", None) or datetime.now()
        if ts.date() != self._day:
            self._open(ts.date())
        self._seq += 1
        body = dict(seq=self._seq, type=type(ev).__name__, event=_plain(ev), prev=self._prev)
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"))
        h = hashlib.sha256(canon.encode()).hexdigest()
        body["hash"] = h
        self._fh.write(json.dumps(body, sort_keys=True) + "\n")
        self._fh.flush()
        self._prev = h

    def close(self) -> None:
        if self._fh:
            self._fh.close()


def verify(path: str) -> tuple[bool, str]:
    prev = GENESIS
    with open(path) as f:
        for n, line in enumerate(f, 1):
            rec = json.loads(line)
            h = rec.pop("hash")
            if rec["prev"] != prev:
                return False, f"line {n}: chain broken (prev hash does not match line {n - 1})"
            canon = json.dumps(rec, sort_keys=True, separators=(",", ":"))
            if hashlib.sha256(canon.encode()).hexdigest() != h:
                return False, f"line {n}: content does not match its hash (edited)"
            prev = h
    return True, f"{path}: chain intact"


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "verify":
        raise SystemExit("usage: python -m algo.audit verify FILE.jsonl")
    ok, msg = verify(sys.argv[2])
    print(msg)
    raise SystemExit(0 if ok else 1)
