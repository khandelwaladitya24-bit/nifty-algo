from datetime import datetime, time, timedelta

import pandas as pd

from helpers import bar
from smc_engine.bars import BarAggregator, load_minute_csv

T0 = datetime(2026, 1, 5, 9, 15)


def minute(t: datetime, o, h, l, c):
    return bar(0, o, h, l, c, tf=1, base=t)


def test_15m_bar_emitted_exactly_when_last_minute_closes():
    agg = BarAggregator(15, time(9, 15), time(15, 30))
    emitted = []
    for m in range(15):
        t = T0 + timedelta(minutes=m)
        out = agg.update(minute(t, 100 + m, 101 + m, 99 + m, 100.5 + m))
        if m < 14:
            assert out == [], "nothing may be emitted before the bucket is complete"
        emitted += out
    (b,) = emitted
    assert b.start == T0 and b.end == T0 + timedelta(minutes=15)
    assert (b.open, b.high, b.low, b.close) == (100, 115, 99, 114.5)


def test_last_partial_hour_bar_closes_at_session_end():
    agg = BarAggregator(60, time(9, 15), time(15, 30))
    start = datetime(2026, 1, 5, 15, 15)
    out = []
    for m in range(15):
        out += agg.update(minute(start + timedelta(minutes=m), 1, 2, 0, 1))
    (b,) = out
    assert b.start == start and b.end == datetime(2026, 1, 5, 15, 30)


def test_missing_minutes_bar_released_when_next_bucket_starts_not_earlier():
    agg = BarAggregator(15, time(9, 15), time(15, 30))
    for m in range(13):                                   # 09:15 .. 09:27, then data gap
        assert agg.update(minute(T0 + timedelta(minutes=m), 1, 2, 0, 1)) == []
    late = T0 + timedelta(minutes=16)                     # 09:31 bar arrives
    (b,) = agg.update(minute(late, 1, 2, 0, 1))
    assert b.start == T0
    assert b.end == late + timedelta(minutes=1), "stamped when we could know it, never earlier"


def test_loader_shifts_end_stamped_bars_and_filters_session(tmp_path):
    p = tmp_path / "d.csv"
    pd.DataFrame({"datetime": ["2026-01-05 09:16:00", "2026-01-05 09:17:00", "2026-01-05 15:31:00"],
                  "open": [1, 2, 3], "high": [1, 2, 3], "low": [1, 2, 3], "close": [1, 2, 3]}).to_csv(p, index=False)
    df = load_minute_csv(str(p), timestamp_is_end=True)
    assert list(df.ts.dt.strftime("%H:%M")) == ["09:15", "09:16"]
