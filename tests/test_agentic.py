"""Tests of the agent layer brought over from the older project: price agents, paper broker, audit log."""
import json
import os
from datetime import time, timedelta

import numpy as np
import pytest

from agentic.agents.strategies import ALL_V2, OiFlowV1
from agentic.audit import AuditLog, verify
from agentic.broker import PaperBroker
from agentic.data import Instrument, Market
from agentic.risk import RiskGuard
from agentic.types import Proposal
from smc_engine.synthetic import random_walk_minutes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENTS = os.path.join(ROOT, "config", "agents")


def _inst(kind="underlying"):
    with open(os.path.join(ROOT, "config", "instruments", "nifty50_underlying_proxy.json")) as f:
        raw = json.load(f)
    raw["session"]["min_bars_per_day"] = 0
    return Instrument(raw, "test")


@pytest.fixture(scope="module")
def synth():
    # wider daily vol so gap / breakout agents fire on a random walk
    return random_walk_minutes(n_sessions=45, daily_vol=0.012, overnight_vol=0.008, seed=11)


def _props(df, agent_cls, day_i):
    m = Market(df, _inst(), min_bars=0)
    a = agent_cls(os.path.join(AGENTS, f"{agent_cls.name}.json"))
    cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        a.prepare(m)
    finally:
        os.chdir(cwd)
    return [p.key() for p in a.day_proposals(m, day_i)]


LOOKAHEAD = [c for c in ALL_V2 if c is not OiFlowV1]   # oi_flow reads a precomputed 09:45 snapshot file


@pytest.mark.parametrize("agent_cls", LOOKAHEAD, ids=[c.name for c in LOOKAHEAD])
def test_prefix_invariance(synth, agent_cls):
    """Cutting the data at a random minute must not change any proposal made before the cut.
    Tested on days where the agent fires (cut just before and just after the signal) and one quiet day."""
    rng = np.random.default_rng(5)
    days = sorted(synth.ts.dt.date.unique())
    m = Market(synth, _inst(), min_bars=0)
    firing = [i for i in range(12, len(days)) if _props(synth, agent_cls, i)][:3]
    assert firing, f"{agent_cls.name} never fires on the synthetic sample: the test would prove nothing"
    quiet = [i for i in range(15, len(days)) if i not in firing][:1]
    for day_i in firing + quiet:
        full = _props(synth, agent_cls, day_i)
        day_rows = synth[synth.ts.dt.date == days[day_i]]
        cuts = list(rng.choice(np.arange(20, 370), 2, replace=False))
        for k in full:   # one minute before and exactly at each signal's decision time
            ix = int(np.searchsorted(day_rows.ts.to_numpy(), np.datetime64(k[1] - timedelta(minutes=1))))
            cuts += [max(ix - 1, 0), ix]
        for cut in cuts:
            cut_ts = day_rows.ts.iloc[int(cut)]
            got = _props(synth[synth.ts <= cut_ts], agent_cls, day_i)
            want = [k for k in full if k[1] <= cut_ts + timedelta(minutes=1)]
            assert got == want, (agent_cls.name, days[day_i], cut_ts)


def test_paper_only_guards(tmp_path):
    assert PaperBroker.REAL_MONEY is False
    raw = dict(_inst().raw)
    raw["account"] = dict(raw["account"], real_money=True)
    p = tmp_path / "i.json"
    p.write_text(json.dumps(raw))
    with pytest.raises(RuntimeError):
        Instrument.load(str(p))
    with pytest.raises(RuntimeError):
        RiskGuard({"real_money": True, "daily_loss_limit": 1})
    import agentic
    src = "".join(open(os.path.join(os.path.dirname(agentic.__file__), f), encoding="utf-8").read()
                  for f in ("broker.py", "risk.py", "trader.py", "views.py"))
    for word in ("place_order", "kiteconnect", "requests.post", "live_broker"):
        assert word not in src


def test_audit_chain(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(str(p))
    for i in range(5):
        log.write("x", i=i)
    log.close()
    assert verify(str(p)) == (True, 5)
    lines = p.read_text().splitlines()
    lines[2] = lines[2].replace('"i": 2', '"i": 3')
    p.write_text("\n".join(lines) + "\n")
    assert verify(str(p))[0] is False


def test_futures_vehicle_costs_and_fills(synth):
    with open(os.path.join(ROOT, "config", "instruments", "nifty50_futures.json")) as f:
        raw = json.load(f)
    raw["session"]["min_bars_per_day"] = 0
    raw.pop("oi_flow_path", None)
    inst = Instrument(raw, "t")
    b = PaperBroker(inst)
    from datetime import date as _d
    assert b.futures_qty(_d(2026, 2, 1)) == 65 and b.futures_qty(_d(2019, 1, 1)) == 75
    # STT on the sell side only, and higher from 1 Apr 2026
    assert b.futures_fill_cost(-1, 25000, 65, _d(2026, 5, 1)) > b.futures_fill_cost(-1, 25000, 65, _d(2026, 3, 1))
    assert b.futures_fill_cost(1, 25000, 65, _d(2026, 5, 1)) < b.futures_fill_cost(-1, 25000, 65, _d(2026, 5, 1))
    m = Market(synth, inst, min_bars=0)
    s = m.sessions[20]
    p = Proposal("x", "h", s.ts[100], 100, 1, s.c[100], s.c[100] - 10, None, time(15, 15))
    pos, why = b.try_enter(s, p, 101)
    assert why == "filled" and pos.entry_price == pytest.approx(s.o[101] + 0.5)
    tr = b.close(s, pos, 150, "stop")
    assert tr["exit_price"] == pytest.approx(min(s.o[150], p.spot_stop) - 1.5, abs=0.02) or s.o[150] < p.spot_stop
