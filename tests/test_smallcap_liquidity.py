import math

import pandas as pd
import pytest

from research.data import smallcap_liquidity as S
from research.data.nt_options import black_price


def _chain(day_forward: float, vol: float, years: float, prefix: str) -> list[dict]:
    rows = []
    for strike in (5800, 6000, 6200, 6400):
        for kind, call in (("C", True), ("P", False)):
            price = black_price(day_forward, strike, years, vol, call)
            rows.append({"合约代码": f"{prefix}-{kind}-{strike}", "今结算": f"{price:.4f}", "今收盘": "1"})
    return rows


def test_mo_iv_recovers_flat_vol_and_interpolates_total_variance():
    day = "2026-12-01"  # 2612 到期 12-18（17 天），2701 到期 01-15（45 天）
    near, far = 0.30, 0.40
    records = _chain(6100, near, 17 / 365, "MO2612") + _chain(6100, far, 45 / 365, "MO2701")
    expected = math.sqrt((near**2 * 17 + (far**2 * 45 - near**2 * 17) * (30 - 17) / (45 - 17)) / 30) * 100
    assert S.mo_iv(records, day) == pytest.approx(expected, abs=0.05)
    assert S.mo_iv(_chain(6100, far, 45 / 365, "MO2701"), day) == pytest.approx(40, abs=0.05)
    # 离到期不足 7 天的月份不用
    late = _chain(6100, near, 4 / 365, "MO2612") + _chain(6100, far, 32 / 365, "MO2701")
    assert S.mo_iv(late, "2026-12-14") == pytest.approx(40, abs=0.05)
    assert S.mo_iv([{"合约代码": "IM2612", "今结算": "6000"}], day) is None


def test_im_basis_uses_nearest_contract_with_30_days_left():
    records = [
        {"合约代码": "IM2612", "今结算": "6090"},
        {"合约代码": "IM2701", "今结算": "6000"},
        {"合约代码": "IM2703", "今结算": "5900"},
        {"合约代码": "IF2701", "今结算": "4000"},
    ]
    basis, symbol = S.im_basis(records, 6100.0, "2026-12-01")
    assert symbol == "IM2701"
    assert basis == pytest.approx((6000 / 6100 - 1) * 365 / 45 * 100, abs=0.01)
    assert S.im_basis(records, None, "2026-12-01") == (None, "")


def test_market_counts_limits_st_and_excludes_beijing():
    frame = pd.DataFrame(
        [
            ("sh", "600001", "甲", 10.0, 9.0, 9.0, 1, 1e8),  # 主板跌停
            ("sh", "600002", "*ST乙", 10.0, 9.5, 9.5, 1, 1e8),  # ST 跌停
            ("sz", "300001", "丙", 10.0, 9.0, 9.0, 1, 1e8),  # 创业板 −10%，不是跌停
            ("sh", "688001", "丁", 10.0, 8.0, 8.0, 1, 1e8),  # 科创板跌停
            ("sz", "000001", "戊", 10.0, 10.1, 10.0, 1, 1e8),
            ("sz", "000003", "辛", 7.0, 6.51, 6.51, 1, 1e8),  # 恰好 −7% 不算跌超 7%
            ("bj", "830001", "己", 10.0, 7.0, 7.0, 1, 1e8),  # 北交所不算
            ("sz", "000002", "庚", 10.0, 9.0, 9.0, 0, 0.0),  # 停牌不算
            ("sh", "000852", "中证1000", 6000.0, 6100.0, 6000.0, 1, 1e9),
            ("sh", "000300", "沪深300", 4000.0, 4010.0, 4000.0, 1, 1e9),
        ],
        columns=["market", "code", "name", "prev_close", "close", "low", "volume", "amount"],
    )
    assert S.market_counts("2026-12-10", frame) == {
        "ld": 3,
        "down7": 3,
        "amount_yi": 6.0,
        "c1000": 6100.0,
        "c300": 4010.0,
    }


def test_seed_panel_is_complete_and_matches_the_2024_episode():
    rows = S.load_seed()
    assert rows[0]["date"] == S.START
    assert [r["date"] for r in rows] == sorted({r["date"] for r in rows})
    assert all(r["iv"] is not None and r["basis"] is not None for r in rows)
    out = S.build(rows)
    assert out["schema"] == S.SCHEMA and out["tested"] is False and out["evidence"] == "descriptive"
    by = {m["key"]: m for m in out["metrics"]}
    assert by["ld"]["refs"]["burst"][1] > 1000
    assert by["iv"]["refs"]["burst"][1] > by["iv"]["refs"]["calm"][1] * 2
    assert by["rel_pct"]["refs"]["burst"][0] == 0.0
    assert len(out["recent"]) == S.RECENT and out["recent"][0]["date"] == out["asof"]
    assert all(0 <= m["rank_pct"] <= 100 for m in out["metrics"])


def test_update_appends_fills_gaps_and_keeps_going_without_cffex():
    seed = S.load_seed()
    previous = S.build(seed[:-3])
    last = seed[-1]["date"]
    calls = []

    def fetch(day, session):
        calls.append(day)
        row = dict(next(r for r in seed if r["date"] == day))
        if day == last:
            row.update(iv=None, basis=None, basis_sym="")
            return row, ["中金所日行情：取不到"]
        return row, []

    out = S.update(last, previous, fetch=fetch)
    assert calls == [r["date"] for r in seed[-3:]]
    assert len(out["rows"]) == len(seed)
    assert out["errors"] == [f"{last} 中金所日行情：取不到"]
    by = {m["key"]: m for m in out["metrics"]}
    assert by["iv"]["now"] is None and by["iv"]["rank_pct"] is None
    assert by["ld"]["now"] == seed[-1]["ld"]
    # 重跑同一天不重复
    assert len(S.update(last, out, fetch=fetch)["rows"]) == len(seed)
    with pytest.raises(RuntimeError, match="需要先补历史"):
        S.update(last, S.build(seed[:-30]), fetch=fetch)


def test_update_refetches_recent_rows_that_lacked_cffex_readings():
    seed = S.load_seed()
    holed = [dict(r) for r in seed[:-1]]
    holed[-2].update(iv=None, basis=None, basis_sym="")
    calls = []

    def fetch(day, session):
        calls.append(day)
        return dict(next(r for r in seed if r["date"] == day)), []

    out = S.update(seed[-1]["date"], S.build(holed), fetch=fetch)
    assert calls == [r["date"] for r in seed[-3:]]
    assert all(r["iv"] is not None for r in out["rows"][-3:])
    assert len(out["rows"]) == len(seed)


def test_refetching_old_missing_rows_does_not_count_towards_the_gap_limit():
    seed = S.load_seed()
    holed = [dict(r) for r in seed[:-2]]  # 少一个交易日
    holed[-S.MAX_GAP].update(iv=None, basis=None, basis_sym="")

    def fetch(day, session):
        return dict(next(r for r in seed if r["date"] == day)), []

    out = S.update(seed[-1]["date"], S.build(holed), fetch=fetch)
    assert [r["date"] for r in out["rows"]] == [r["date"] for r in seed]
    assert all(r["iv"] is not None for r in out["rows"])


def test_margin_ratio_block_uses_only_rows_up_to_asof():
    from research.data import margin_ratio as M

    days = [str(d.date()) for d in pd.bdate_range("2025-01-01", periods=300)]
    rows = [{"date": d, "ratio": 250.0 + i % 50, "balance_yi": 20000.0 + i} for i, d in enumerate(days)]
    rows[10]["ratio"] = None
    out = M.block(rows + [{"date": "2099-01-01", "ratio": 100.0, "balance_yi": 1.0}], days[-1])
    assert out["asof"] == days[-1] and out["n"] == 299 and out["tested"] is False
    assert out["ratio"] == 299.0 and out["rank_pct"] == 100 and out["low"]["ratio"] == 250.0
    assert out["below"] == [{"level": 240, "pct": 0.0}, {"level": 230, "pct": 0.0}]
    assert [r["date"] for r in out["recent"]] == days[-1:-21:-1]
    earlier = M.block(rows, days[-2])
    assert earlier["asof"] == days[-2] and earlier["ratio"] == 298.0
    with pytest.raises(RuntimeError):
        M.block(rows[:100], days[-1])


def test_margin_ratio_fetch_reads_every_page():
    from research.data import margin_ratio as M

    class Reply:
        def __init__(self, page):
            self.page = page

        def raise_for_status(self):
            pass

        def json(self):
            day = "2026-12-22 00:00:00" if self.page == 1 else "2026-12-21 00:00:00"
            if self.page == self.broken:
                return {"result": None}
            return {"result": {"pages": 2, "count": 2, "data": [{"STATISTICS_DATE": day, "AVG_GUARANTEE_RATIO": 250.0 + self.page, "MARGIN_BALANCE": 1.0}]}}

    class Session:
        broken = 0

        def get(self, url, params, timeout):
            reply = Reply(params["pageNumber"])
            reply.broken = self.broken
            return reply

    assert [(r["date"], r["ratio"]) for r in M.fetch(Session())] == [("2026-12-21", 252.0), ("2026-12-22", 251.0)]
    bad = Session()
    bad.broken = 2
    with pytest.raises(RuntimeError):
        M.fetch(bad)
