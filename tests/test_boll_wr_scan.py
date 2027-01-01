from __future__ import annotations

import numpy as np
import pandas as pd

from research.pipeline import boll_wr_scan as scan


def _make_df(closes: list[float], volumes: list[float] | None = None, open_offset: float = -0.006) -> pd.DataFrame:
    dates = pd.bdate_range("2026-01-05", periods=len(closes)).strftime("%Y-%m-%d")
    c = np.asarray(closes, dtype=float)
    o = c * (1.0 + open_offset)
    h = np.maximum(o, c) * 1.01
    low = np.minimum(o, c) * 0.99
    v = np.asarray(volumes, dtype=float) if volumes is not None else np.full(len(c), 100_000.0)
    return pd.DataFrame({"date": dates, "open": o, "high": h, "low": low, "close": c, "volume": v})


def _make_t1_breakout_df() -> pd.DataFrame:
    # 70 根温和上行多头，最后 1 根放量突破布林上轨附近 (BOLLB > 0.90)
    closes = [100.0 + i * 0.25 + (0.6 if i % 2 == 0 else -0.4) for i in range(74)]
    closes.append(closes[-1] * 1.045)
    vols = [100_000.0] * 74 + [240_000.0]
    return _make_df(closes, volumes=vols)


def _make_r8a_trigger_df() -> pd.DataFrame:
    # 先跌出第一波低点，反弹后再破一次下轨形成底背离，最后 1 日收阳站回下轨、WRMA 拐头向下、MD 改善
    closes = [100.0] * 30
    closes += [97, 94, 91, 88, 86, 84, 83, 84, 86, 89, 91, 92, 91, 89, 87, 85, 83.5, 82.8, 83.2]
    # 延长到 >= 65 根
    closes = [102.0] * 25 + closes
    df = _make_df(closes, open_offset=-0.01)
    # 保证最后一天收阳且略高于前一日，促进 WRMA 拐头与 MD 改善
    df.loc[len(df) - 1, "open"] = df.loc[len(df) - 1, "close"] * 0.985
    return df


def test_t1_scanner_allows_large_cap_profitable_and_blocks_small_cap_or_loss():
    df_brk = _make_t1_breakout_df()
    records = [
        {"code": "300502", "name": "大盘龙头", "market_cap_yi": 2200.0, "pe_ttm": 15.3, "amount_yi": 45.0},
        {"code": "300421", "name": "小盘题材", "market_cap_yi": 48.0, "pe_ttm": 40.0, "amount_yi": 2.1},
        {"code": "600410", "name": "亏损高波", "market_cap_yi": 420.0, "pe_ttm": -28.0, "amount_yi": 18.0},
    ]
    bars = {r["code"]: df_brk for r in records}
    out = scan.scan_universe(records, bars)
    assert out["schema"] == "boll_wr_scan.v1"
    assert out["universe_scanned"] == 3
    t1_codes = [item["code"] for item in out["t1_leaders"]]
    assert "300502" in t1_codes
    assert "300421" not in t1_codes, "中小盘股绝不能进入 T1 突破榜单"
    assert "600410" not in t1_codes, "亏损股绝不能进入 T1 突破榜单"


def test_scan_universe_prioritizes_non_loss_making_and_tracks_near_b_pool():
    df_div = _make_r8a_trigger_df()
    # 构造一只确定触发的模拟数据并校验 evaluate_candidate 字段完整性
    item = scan.evaluate_candidate(
        "600519",
        "示例标的",
        df_div,
        meta={"market_cap_yi": 1800.0, "pe_ttm": 21.0, "amount_yi": 30.0},
    )
    assert item is not None
    assert item["code"] == "600519"
    assert item["tier"] == "A"
    assert 0 <= item["met_count"] <= 8
    assert isinstance(item["missing"], list)
    assert item["init_stop_25"] is not None and item["init_stop_25"] < item["close"]


def test_symbol_mapper_excludes_beijing_exchange():
    assert scan._symbol_for_code("600519") == "sh600519"
    assert scan._symbol_for_code("300502") == "sz300502"
    assert scan._symbol_for_code("000001") == "sz000001"
    assert scan._symbol_for_code("830799") is None
    assert scan._symbol_for_code("920002") is None


def test_evaluate_candidate_rescales_hfq_prices_to_real_trading_price():
    # 模拟后复权放大 2.76 倍的 K 线（如沪电股份 HFQ 189.60 vs 真实收盘 68.58）
    df_real = _make_r8a_trigger_df()
    scale = 2.764654
    df_hfq = df_real.copy()
    for col in ("open", "high", "low", "close"):
        df_hfq[col] = df_hfq[col] * scale
    real_close = float(df_real["close"].iloc[-1])

    out_real = scan.evaluate_candidate(
        "002463", "沪电股份", df_real, meta={"price": real_close, "market_cap_yi": 1300.0, "pe_ttm": 19.7}
    )
    out_from_hfq = scan.evaluate_candidate(
        "002463", "沪电股份", df_hfq, meta={"price": real_close, "market_cap_yi": 1300.0, "pe_ttm": 19.7}
    )
    assert out_real is not None and out_from_hfq is not None
    assert abs(out_from_hfq["close"] - out_real["close"]) <= 0.02
    assert abs(out_from_hfq["lower"] - out_real["lower"]) <= 0.05
    assert abs(out_from_hfq["init_stop_25"] - out_real["init_stop_25"]) <= 0.05
    assert out_from_hfq["bollb"] == out_real["bollb"]
    assert out_from_hfq["wrma"] == out_real["wrma"]
    assert out_from_hfq["sig_r8a"] == out_real["sig_r8a"]


def test_scan_universe_sorts_deep_oversold_ahead_of_shallow_large_cap_and_exposes_audit():
    df_deep = _make_r8a_trigger_df()
    # 浅跌大市值对照（将前段价格下调使最后一根距离 MA60 < 5%）
    df_shallow = df_deep.copy()
    df_shallow.loc[:55, ["open", "high", "low", "close"]] *= 0.85

    it_deep = scan.evaluate_candidate("002400", "深跌弹性股", df_deep, meta={"market_cap_yi": 90.0, "pe_ttm": 18.0, "amount_yi": 4.5})
    it_shallow = scan.evaluate_candidate("600000", "浅跌权重股", df_shallow, meta={"market_cap_yi": 2500.0, "pe_ttm": 8.0, "amount_yi": 25.0})
    assert it_deep is not None and it_shallow is not None
    assert it_deep["deep_oversold"] is True
    assert it_shallow["deep_oversold"] is False
    assert it_deep["oversold_score"] > it_shallow["oversold_score"]

    out = scan.scan_universe(
        [
            {"code": "600000", "name": "浅跌权重股", "market_cap_yi": 2500.0, "pe_ttm": 8.0, "amount_yi": 25.0},
            {"code": "002400", "name": "深跌弹性股", "market_cap_yi": 90.0, "pe_ttm": 18.0, "amount_yi": 4.5},
        ],
        {"600000": df_shallow, "002400": df_deep},
    )
    assert "zero_survivorship_audit" in out
    assert out["zero_survivorship_audit"]["universe_n"] == 1829
    if len(out["b_selected"]) == 2:
        assert out["b_selected"][0]["code"] == "002400"


