from helpers import ohlc_stream
from smc_engine.structure import StructureTracker, SwingDetector


def run(rows, n=2):
    sd, st = SwingDetector(15, n), StructureTracker(15)
    swings, breaks = [], []
    for b in ohlc_stream(rows):
        for s in sd.update(b):
            st.on_swing(s)
            swings.append((b.seq, s))
        breaks += st.update(b)
    return swings, breaks


def test_swing_high_confirmed_only_n_bars_later():
    rows = [(100, 101, 99, 100), (100, 102, 99, 101), (101, 105, 100, 104), (104, 103, 100, 101), (101, 102, 98, 99)]
    swings, _ = run(rows)
    highs = [(seq, s) for seq, s in swings if s.kind == "high"]
    assert len(highs) == 1
    seq, s = highs[0]
    assert s.price == 105 and s.bar_seq == 2
    assert seq == 4, "pivot at bar 2 can only be known when bar 4 closes"


def test_flat_top_gives_one_pivot_on_the_second_bar():
    rows = [(1, 1, 0, 1), (1, 1, 0, 1), (1, 5, 0, 1), (1, 5, 0, 1), (1, 3, 0, 1), (1, 2, 0, 1), (1, 1, 0, 1)]
    swings, _ = run(rows)
    highs = [s for _, s in swings if s.kind == "high"]
    assert [h.bar_seq for h in highs] == [3]


def test_bos_needs_a_close_not_a_wick_and_reports_origin():
    rows = [(100, 101, 99, 100), (100, 102, 99, 101), (101, 105, 100, 104),   # swing high 105 at bar 2
            (104, 103, 97, 98), (98, 99, 95, 96),                            # confirms it, low 95
            (96, 107, 96, 104),                                              # wick above, close below: no BOS
            (104, 108, 103, 106)]                                            # close above: BOS
    _, breaks = run(rows)
    (b,) = breaks
    assert b.kind == "bos" and b.direction == 1 and b.price == 105
    assert b.meta["origin"] == 95 and b.meta["break_seq"] == 6


def test_choch_label_when_breaking_against_trend():
    rows = [(110, 111, 109, 110), (110, 110, 107, 108), (108, 108, 100, 101),  # swing low 100 at bar 2
            (101, 104, 101, 103), (103, 106, 102, 105),                       # swing high? confirms low
            (105, 106, 99, 99.5),                                             # close below 100 -> bearish BOS
            (99.5, 100, 97, 98), (98, 99, 96, 97), (97, 98, 95, 96),
            (96, 107, 96, 106.5)]                                             # close above 106 -> CHOCH
    _, breaks = run(rows)
    assert [(b.kind, b.direction) for b in breaks] == [("bos", -1), ("choch", 1)]
