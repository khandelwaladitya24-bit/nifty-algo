from datetime import datetime, timedelta

from helpers import bar, ohlc_stream
from smc_engine.config import SMCConfig
from smc_engine.liquidity import LiquidityMap, SweepDetector
from smc_engine.structure import SwingDetector

CFG = SMCConfig(round_number_step=0)
DAY1 = datetime(2026, 1, 5, 9, 15)
DAY2 = datetime(2026, 1, 6, 9, 15)


def _two_sessions():
    liq = LiquidityMap(CFG)
    liq.on_minute(bar(0, 100, 120, 90, 110, tf=1, base=DAY1))    # day 1 range 90-120
    liq.on_minute(bar(0, 105, 106, 104, 105, tf=1, base=DAY2))   # day 2 opens at 105
    return liq


def test_previous_day_levels_registered_with_side():
    liq = _two_sessions()
    lv = {l.kind: (l.price, l.side) for l in liq.active()}
    assert lv == {"PDH": (120, 1), "PDL": (90, -1)}


def test_sweep_then_breakout_of_pdh():
    liq = _two_sessions()
    sd = SweepDetector(15, liq, CFG)
    b1 = bar(1, 115, 123, 114, 118, base=DAY2)       # pokes 3 pts above PDH, closes back below
    b2 = bar(2, 118, 124, 117, 119, base=DAY2)       # pokes again: no second sweep event
    b3 = bar(3, 119, 126, 118, 125, base=DAY2)       # closes above: breakout
    names = [(e.name, e.direction) for b in (b1, b2, b3) for e in sd.update(b)]
    assert names == [("sweep_PDH_15m", -1), ("breakout_PDH_15m", 1)]


def _feed_swings(rows):
    liq = LiquidityMap(CFG)
    liq.on_minute(bar(0, 100, 100, 100, 100, tf=1, base=DAY1))
    sd, made, hist = SwingDetector(15, 2), [], []
    for b in ohlc_stream(rows, base=DAY1):
        hist.append(b)
        for s in sd.update(b):
            made += liq.on_swing(s, hist, b.close, b.end)
    return made


def test_equal_highs_detected_within_tolerance():
    rows = [(100, 101, 99, 100), (100, 102, 99, 101), (101, 110, 100, 105),   # swing high 110
            (105, 106, 101, 102), (102, 104, 100, 101), (101, 105, 100, 104),
            (104, 114, 103, 108), (108, 109, 102, 103), (103, 104, 99, 100)]  # swing high 114 (within 8)
    made = _feed_swings(rows)
    assert [(e.meta["kind"], e.price) for e in made] == [("EQH", 114)]


def test_no_equal_highs_if_price_exceeded_them_in_between():
    rows = [(100, 101, 99, 100), (100, 102, 99, 101), (101, 110, 100, 105),   # swing high 110
            (105, 106, 101, 102), (102, 104, 100, 101), (101, 130, 100, 104),  # swing high 130 in between
            (104, 120, 103, 108), (108, 109, 102, 103), (103, 104, 99, 100),
            (100, 112, 99, 101), (101, 105, 100, 102), (102, 103, 98, 99)]     # swing high 112 (~110)
    made = _feed_swings(rows)
    assert made == []
