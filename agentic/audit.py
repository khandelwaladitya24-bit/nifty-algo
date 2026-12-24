"""Append-only, hash-chained JSONL audit log. Editing or deleting any line breaks the chain."""
from __future__ import annotations

import hashlib
import json
import os

from .types import to_jsonable


class AuditLog:
    def __init__(self, path: str | None):
        self.path = path
        self.prev = "0" * 64
        self.seq = 0
        self.f = None
        if path:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            self.f = open(path, "w", encoding="utf-8")

    def write(self, kind: str, **payload):
        if self.f is None:
            return
        rec = {"seq": self.seq, "kind": kind, "prev": self.prev, "data": to_jsonable(payload)}
        body = json.dumps(rec, sort_keys=True, default=str)
        h = hashlib.sha256(body.encode()).hexdigest()
        self.f.write(json.dumps({**rec, "hash": h}, sort_keys=True, default=str) + "\n")
        self.f.flush()   # sealed on disk before the caller sees the next bar
        self.prev, self.seq = h, self.seq + 1

    def close(self):
        if self.f:
            self.f.close()
            self.f = None


def verify(path: str) -> tuple[bool, int]:
    prev = "0" * 64
    n = 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            h = rec.pop("hash")
            if rec["prev"] != prev or hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest() != h:
                return False, n
            prev = h
            n += 1
    return True, n
