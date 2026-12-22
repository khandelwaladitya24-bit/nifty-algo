from datetime import datetime, timedelta

from smc_engine.types import Bar

BASE = datetime(2026, 1, 5, 9, 15)


def bar(i: int, o: float, h: float, l: float, c: float, tf: int = 15, base: datetime = BASE) -> Bar:
    """i-th bar of a stream starting at `base`."""
    s = base + timedelta(minutes=i * tf)
    return Bar(tf, s, s + timedelta(minutes=tf), o, h, l, c, s.date(), i)


def ohlc_stream(rows, tf: int = 15, base: datetime = BASE):
    return [bar(i, *r, tf=tf, base=base) for i, r in enumerate(rows)]
