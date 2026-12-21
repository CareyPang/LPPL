"""Regression tests use deterministic artificial bars; no historical evidence is bundled."""

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from .__main__ import export
from .engine import ARMS, BASE, cost
from .inputs import Panel, demo, demo_frames, read
from .replay import replay
from .screen import CloseSignals
from .signals import Signals


def test_frozen_accounts():
    market, start = demo()
    pack, books = replay(market, start)
    q = pack[31, 0]
    assert q["base"] and q["v1"] and q["lead"] > 0 and q["forward"] == q["reverse"] == 10
    assert set(books) == set(ARMS)
    for name, b in books.items():
        assert len(b.trades) == 1
        entry, exit_fill = b.fills
        assert entry["time"] == "09:45" and entry["date"] == q["E"] < exit_fill["date"]
        assert entry["shares"] == entry["locked"] and entry["shares"] % 100 == 0
        assert entry["price"] * entry["shares"] + entry["fee"] <= 300000
        assert entry["fee"] == cost(entry["shares"] * entry["price"], entry["date"], BASE, False)
        assert b.trades[0]["planned_risk"] <= 15000
        assert b.trades[0]["exit_reason"] == "首次转弱"
        floor = entry["price"] - 0.8 * q["atr"] if name.endswith("_ATR") else 0.94 * entry["price"]
        assert entry["stop"] == pytest.approx(min(q["low"], floor))
        assert b.days[-1]["cash"] == pytest.approx(1e6 + b.trades[0]["net_pnl"])
    assert books["B_ATR"].fills[0]["shares"] != books["B0"].fills[0]["shares"]


def test_v1_unknown_is_not_permission():
    m, start = demo()
    m.impulse[:] = False
    pack, books = replay(m, start)
    assert pack[31, 0]["base"] and pack[31, 0]["v1"] is None
    assert books["A_ATR"].trades and not books["B_ATR"].trades


def test_future_prices_and_fill_do_not_choose_stock():
    m, start = demo()
    pack, _ = replay(m, start)
    m.tape[32, :, 8:] = np.nan
    m.tape[33:] = np.nan
    m.excess[32:] = np.nan
    m.ret15[32:] = np.nan
    m.impulse[32:] = False
    m.c, m.a = m.c.copy(), m.a.copy()
    m.c[32:, 0] *= 1.01
    m.a[32:, 0] *= 2
    blind, books = replay(m, start)
    assert pack[31, 0] == blind[31, 0]
    assert not books["B_ATR"].fills
    assert books["B_ATR"].blocked[0]["reason"] == "停牌或缺报价"


def test_limit_and_reference_change_block_execution():
    m, _ = demo()
    s = Signals(m, CloseSignals(m, until=31))
    m.tape[32, 0, m.fields["fill0945"]] = m.limits(32)[1][0]
    assert s.quote(32, 0, "09:45", True) == (None, "涨停")
    m.tape[32, 0, m.fields["fill0945"]] = 13.65
    m.p = m.p.copy()
    m.p[32, 0] = 13.1
    assert s.quote(32, 0, "09:45", True) == (None, "前收变化")


def test_public_csv_demo_and_end_embargo(tmp_path):
    daily, industry, bars = demo_frames()
    daily.to_csv(tmp_path / "daily.csv", index=False)
    industry.to_csv(tmp_path / "industries.csv", index=False)
    (tmp_path / "bars").mkdir()
    for day, df in bars.items():
        df.to_csv(tmp_path / "bars" / f"{day}.csv", index=False)
    m, start = read(tmp_path, min(bars))
    m.last = 34
    out = tmp_path / "run"
    export(m, start, out, "synthetic")
    row = pd.read_csv(out / "decisions.csv").iloc[0]
    assert row.signal_B == 1 and row.pass_B == row.scheduled == 0
    assert pd.read_csv(out / "trades.csv").empty
    for name, meta in json.loads((out / "audit.json").read_text())["files"].items():
        assert hashlib.sha256((out / (name + ".csv")).read_bytes()).hexdigest() == meta["sha256"]


def test_strict_previous_snapshot_and_reject_duplicates():
    daily, industry, bars = demo_frames()
    change = industry.assign(date="2025-02-13", industry="future")
    m = Panel(daily, pd.concat([industry, change]), min(bars))
    assert m.cal[31] == "2025-02-13" and m.group(31)[0] != m.group(32)[0]
    frame = bars[min(bars)]
    with pytest.raises(ValueError, match="duplicate"):
        m.add(m.first, pd.concat([frame, frame.iloc[:1]]))
