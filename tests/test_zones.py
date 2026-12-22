from helpers import ohlc_stream
from smc_engine.config import SMCConfig
from smc_engine.structure import StructureTracker, SwingDetector
from smc_engine.zones import FVGTracker, OrderBlockTracker

CFG = SMCConfig()


def test_bullish_fvg_known_only_after_third_candle_closes():
    tr = FVGTracker(15, CFG)
    bars = ohlc_stream([(100, 102, 99, 101), (101, 110, 101, 109), (109, 112, 105, 111)])
    assert tr.update(bars[0], 5) == [] and tr.update(bars[1], 5) == []
    (ev,) = tr.update(bars[2], 5)
    assert ev.name == "fvg_created_15m" and ev.direction == 1
    assert (ev.meta["bottom"], ev.meta["top"]) == (102, 105)
    assert ev.available_at == bars[2].end


def test_fvg_retest_counts_only_if_it_holds():
    rows = [(100, 102, 99, 101), (101, 110, 101, 109), (109, 112, 105, 111),
            (111, 111, 104, 106),            # dips into gap, closes above bottom -> retest
            ]
    tr = FVGTracker(15, CFG)
    evs = [e for b in ohlc_stream(rows) for e in tr.update(b, 5)]
    assert [e.name for e in evs] == ["fvg_created_15m", "fvg_retest_15m"]

    rows_fail = rows[:3] + [(111, 111, 100, 101)]   # closes through the bottom -> invalid, no retest
    tr = FVGTracker(15, CFG)
    evs = [e for b in ohlc_stream(rows_fail) for e in tr.update(b, 5)]
    assert [e.name for e in evs] == ["fvg_created_15m"]
    assert tr.active == []


def test_order_block_then_breaker_flip_and_retest():
    rows = [(100, 101, 99, 100), (100, 102, 99, 101), (101, 105, 100, 104),  # swing high 105
            (104, 104, 98, 99),                                             # bearish candle: the OB (98-104)
            (99, 100, 96, 99.5),                                            # leg origin low 96 (bullish)
            (99.5, 112, 99, 111),                                           # displacement, closes > 105: BOS
            (111, 113, 108, 112),
            (112, 112, 97, 97.5),                                           # closes below OB bottom -> breaker
            (97.5, 99, 96, 98.5),                                           # rallies into breaker underside
            ]
    sd, st, ob = SwingDetector(15, 2), StructureTracker(15), OrderBlockTracker(15, CFG)
    names = []
    for b in ohlc_stream(rows):
        for s in sd.update(b):
            st.on_swing(s)
        brks = st.update(b)
        names += [e.name for e in ob.update(b)]
        for e in brks:
            created = ob.on_break(e, st.bars, atr=3.0)
            names += [x.name for x in created]
            if created:
                assert (created[0].meta["bottom"], created[0].meta["top"]) == (98, 104)
    assert names == ["ob_created_15m", "breaker_created_15m", "breaker_retest_15m"]
