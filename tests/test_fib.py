import pytest

from helpers import bar
from smc_engine.config import SMCConfig
from smc_engine.fib import LOCKED, TRACKING, FibGrid
from smc_engine.types import Event

CFG = SMCConfig()


def _grid():
    """Bullish grid: origin 100, extreme 210 (span 110), then locked by a red candle."""
    g = FibGrid(CFG)
    b0 = bar(0, 100, 105, 100, 104)
    b1 = bar(1, 104, 210, 103, 209)
    brk = Event("bos_15m", "bos", 15, 1, b1.end, 150, dict(origin=100, origin_time=b0.start, origin_seq=0))
    evs = g.update(b1, [brk], [b0, b1])
    assert [e.kind for e in evs] == ["fib_new"] and g.state == TRACKING
    assert (g.origin, g.extreme) == (100, 210)
    evs = g.update(bar(2, 209, 209, 200, 201), [], [])         # red candle -> lock
    assert g.state == LOCKED and [e.kind for e in evs] == ["fib_lock"]
    return g


def test_levels_and_zones():
    g = _grid()
    assert g.level(0.5) == pytest.approx(155)
    assert g.level(0.786) == pytest.approx(210 - 0.786 * 110)
    assert g.zone_of(205) == "0-0.236"
    assert g.zone_of(180) == "idm_0.236-0.382"
    assert g.zone_of(150) == "defense_0.5-0.65"
    assert g.zone_of(130) == "dead_0.65-0.786"
    assert g.zone_of(120) == "beyond_0.786"


def test_rule1_shallow_pullback_slides_extreme_keeps_origin():
    g = _grid()
    evs = g.update(bar(3, 201, 220, 198, 219), [], [])
    assert [e.kind for e in evs] == ["fib_slide"]
    assert (g.origin, g.extreme, g.state) == (100, 220, TRACKING)


def test_rule2_full_defense_then_close_beyond_reanchors_origin():
    g = _grid()
    g.update(bar(3, 201, 202, 150, 160), [], [])               # pullback to depth ~0.545
    assert g.state == LOCKED and g.max_depth > 0.5
    evs = g.update(bar(4, 160, 215, 158, 214), [], [])          # body closes above 210
    assert [e.kind for e in evs] == ["fib_reanchor"]
    assert (g.origin, g.extreme, g.state) == (150, 215, TRACKING)


def test_deep_pullback_with_wick_above_extreme_is_a_sweep_not_a_reanchor():
    g = _grid()
    g.update(bar(3, 201, 202, 150, 160), [], [])
    evs = g.update(bar(4, 160, 212, 158, 205), [], [])          # wick to 212, close 205
    assert evs == [] and g.state == LOCKED and g.extreme == 210


def test_rule3_close_beyond_0786_flips_the_grid():
    g = _grid()
    g.update(bar(3, 201, 202, 150, 160), [], [])
    evs = g.update(bar(4, 160, 161, 115, 118), [], [])          # closes below 123.54
    assert [e.kind for e in evs] == ["fib_flip"]
    assert g.direction == -1 and g.origin == 210 and g.extreme == 115 and g.state == TRACKING
