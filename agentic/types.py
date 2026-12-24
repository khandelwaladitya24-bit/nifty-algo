"""Messages passed between agents, the orchestrator, the risk guard and the broker."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, time
from enum import Enum


class Status(str, Enum):
    RESEARCH = "RESEARCH"    # signals journaled, never traded
    PAPER = "PAPER"          # may trade on the paper account
    SUSPENDED = "SUSPENDED"  # circuit breaker tripped; a human must review


@dataclass
class Proposal:
    agent: str
    rulebook_hash: str
    ts: datetime              # decision time = close of the signal bar
    bar_index: int            # index of the signal bar within the day; entry fills in bar_index + 1
    direction: int            # +1 long / -1 short (on options: +1 buys a CE, -1 buys a PE)
    spot_ref: float           # signal-series close at the decision
    spot_stop: float          # fixed level on the signal series
    spot_target: float | None # fixed level, or None = exit on time only
    time_exit: time
    setup_score: float = 0.5  # deterministic, defined by the agent; not used for ranking in v1
    tags: dict = field(default_factory=dict)

    @property
    def r_points(self) -> float:
        return abs(self.spot_ref - self.spot_stop)

    def key(self) -> tuple:
        return (self.agent, self.ts, self.direction, round(self.spot_ref, 4), round(self.spot_stop, 4),
                None if self.spot_target is None else round(self.spot_target, 4))


@dataclass
class Decision:
    ts: datetime
    action: str                    # take | stand_aside | none
    chosen: str | None
    reasons: dict                  # agent -> reason code for every proposal at this bar


def canonical_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def file_hash(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return canonical_hash(json.load(f))


def to_jsonable(x):
    if hasattr(x, "__dataclass_fields__"):
        return {k: to_jsonable(v) for k, v in asdict(x).items()}
    if isinstance(x, dict):
        return {k: to_jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [to_jsonable(v) for v in x]
    if isinstance(x, (datetime, time)):
        return x.isoformat()
    if isinstance(x, Enum):
        return x.value
    if hasattr(x, "item"):
        return x.item()
    return x
