import numpy as np
import pandas as pd

from research.eval import etf_divergence as E


def test_load_rows_prefers_daily_rows_and_flow_ratio_uses_previous_value():
    history = {"dates": ["2020-01-02", "2020-01-03"], "etfs": {"510300": {"from": 0, "shares": [10, 11], "close": [2.0, 2.0], "flow": [None, 2.0]}}}
    latest = {"etfs": [
        {"code": "510300", "series": [["2020-01-03", 12, 2.0, 4.0, None, {}], ["2020-01-06", 12, 2.0, None, None, {}]]},
        {"code": "159919", "series": [["2020-01-03", 5, 4.0, None, None, {}], ["2020-01-06", 6, 4.0, 4.0, None, {}]]},
    ]}
    rows = E.load_rows(history, latest)
    assert rows["510300"]["2020-01-03"] == (12, 2.0, 4.0)
    ratio = E.flow_ratio(rows)
    assert np.isnan(ratio["2020-01-02"])
    assert ratio["2020-01-03"] == 4.0 / 20.0  # 只有 510300 有估算，分母是它前一日规模
    assert ratio["2020-01-06"] == 4.0 / 20.0  # 只有 159919 有估算


def test_expanding_statistics_use_only_past_and_current_values():
    x = pd.Series(np.arange(200, dtype=float))
    pct, z = E.expanding_pct(x), E.expanding_z(x)
    assert pct.iloc[: E.MIN_OBS - 1].isna().all() and pct.iloc[E.MIN_OBS - 1 :].eq(1.0).all()
    changed = x.copy()
    changed.iloc[150:] = -1000.0
    assert E.expanding_pct(changed).iloc[:150].equals(pct.iloc[:150])
    assert np.allclose(E.expanding_z(changed).iloc[E.MIN_OBS - 1 : 150], z.iloc[E.MIN_OBS - 1 : 150])


def test_signal_takes_effect_on_the_next_trading_day():
    rng = np.random.default_rng(1)
    days = pd.bdate_range("2020-01-01", periods=400).strftime("%Y-%m-%d")
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400))), index=days)
    ratio = pd.Series(rng.normal(0, 0.001, 400), index=days)
    ratio.iloc[300] = 0.2
    frame = E.signals(ratio, close)
    assert frame["pD"].iloc[300] == 1.0
    assert not frame["DB"].iloc[300] and frame["DB"].iloc[301]
    result = E.evaluate(frame)
    assert set(result["candidates"]) == {"DB", "DS", "FB", "PB", "FS", "PS"}
    assert result["candidates"]["FB"]["verdict"] == "只报告"
    assert result["candidates"]["DB"]["verdict"] in {"样本不足", "未通过", "通过"}


def test_published_rows_only_cover_days_with_a_divergence_value():
    rng = np.random.default_rng(2)
    days = list(pd.bdate_range("2020-01-01", periods=400).strftime("%Y-%m-%d"))
    shares = list(100 + np.cumsum(rng.normal(0, 1, 400)))
    flow = [None] + [float(shares[i] - shares[i - 1]) * 2.0 for i in range(1, 400)]
    history = {"dates": days, "etfs": {"510300": {"from": 0, "shares": shares, "close": [2.0] * 400, "flow": flow}}}
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400))), index=days)
    doc = E.published(history, {"etfs": []}, close)
    assert doc["rows"][0][0] == days[E.WINDOW + E.MIN_OBS - 1]
    assert doc["rows"][-1][0] == days[-1] and len(doc["rows"][-1]) == 5
    assert doc["rows"][0][4] is None and doc["rows"][-1][4] is not None
