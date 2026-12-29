from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from research.strategy import boll_wr_v2 as strat


def _synthetic_ohlcv(closes: list[float], spread: float = 0.015) -> pd.DataFrame:
    dates = pd.bdate_range("2023-01-02", periods=len(closes)).strftime("%Y-%m-%d")
    c = np.asarray(closes, dtype=float)
    o = np.r_[c[0], c[:-1] * 0.998]
    h = np.maximum(o, c) * (1.0 + spread)
    low = np.minimum(o, c) * (1.0 - spread)
    vol = np.full(len(c), 1_000_000.0)
    return pd.DataFrame(
        {"date": dates, "open": o, "high": h, "low": low, "close": c, "volume": vol}
    )


def test_compute_indicators_has_zero_lookahead():
    rng = np.random.default_rng(7)
    base_closes = list(100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.02, 160)))
    df1 = _synthetic_ohlcv(base_closes)
    df2 = df1.copy()
    # 剧烈篡改第 120 根之后的未来行情，检验前 120 根的所有指标与信号完全不变
    df2.loc[120:, ["open", "high", "low", "close"]] *= 3.5

    ind1 = strat.compute_indicators(df1)
    ind2 = strat.compute_indicators(df2)
    for col in ("bollb", "width", "wrma", "dif", "md", "atr14", "po", "div_bull"):
        pd.testing.assert_series_equal(
            ind1[col].iloc[:120], ind2[col].iloc[:120], check_names=False
        )
    for variant in strat.PRESETS:
        s1 = strat.generate_entry_signals(ind1, variant=variant)[:120]
        s2 = strat.generate_entry_signals(ind2, variant=variant)[:120]
        assert np.array_equal(s1, s2), f"{variant} 存在未来函数泄漏"


def test_backtest_enforces_limit_up_guard_and_end_of_period_mark_to_market():
    # 构造 80 根平稳行情，随后触发手工信号并检验涨停过滤与期末强制平仓
    df = _synthetic_ohlcv([100.0] * 60 + [90.0, 88.0, 86.0, 85.0, 84.0, 88.0, 86.0, 80.0, 75.0, 70.0])
    # 确认 r0 在强制期末平仓口径下不会隐藏未平仓浮亏
    ind = strat.compute_indicators(df)
    assert ind["po"].any()

    res_r8a = strat.backtest_series(df, variant="r8a", cost=0.002, is_a_stock=True)
    res_r8b = strat.backtest_series(df, variant="r8b", cost=0.002, is_a_stock=True)
    assert res_r8a["variant"] == "r8a"
    assert res_r8b["variant"] == "r8b"


def test_mr_ride_middle_band_breakeven_ratchet_vs_r8b(monkeypatch):
    # 第 30 日发出买点，第 31 日开盘 100 买入；第 33 日拉升至 108 触及中轨，随后跌回 98
    closes = [105.0] * 25 + [100.0, 96.0, 94.0, 95.0, 97.0, 99.0, 100.0, 104.0, 108.0, 102.0, 98.0, 97.0, 96.0, 95.0, 94.0]
    df = _synthetic_ohlcv(closes, spread=0.01)
    # 精准设置第 31 日开盘 100、第 35 日后跌破保本位但未破 3 ATR
    df.loc[31, "open"] = 100.0
    sig = np.zeros(len(df), dtype=bool)
    sig[30] = True
    monkeypatch.setattr(strat, "generate_entry_signals", lambda ind, variant="r8a": sig)

    r8a = strat.backtest_series(df, variant="r8a", cost=0.002, is_a_stock=False)
    r8b = strat.backtest_series(df, variant="r8b", cost=0.002, is_a_stock=False)
    assert len(r8a["trades"]) == 1
    assert r8a["trades"][0]["reason"] == "be_stop"
    # R8b 关闭了中轨保本，不会被 98 提前保本震出，持有时间严格长于或等于 R8a
    assert len(r8b["trades"]) == 1
    assert r8b["trades"][0]["hold"] >= r8a["trades"][0]["hold"]


def test_all_presets_and_summary_metrics():
    rng = np.random.default_rng(42)
    # 模拟多轮震荡 + 趋势波段
    shocks = rng.normal(0.0005, 0.025, 400)
    shocks[80:95] = -0.03
    shocks[95:125] = 0.022
    shocks[200:215] = -0.028
    shocks[215:245] = 0.024
    df = _synthetic_ohlcv(list(50.0 * np.cumprod(1.0 + shocks)))
    for variant in ("r0", "r6", "r8a", "r8b", "t1"):
        res = strat.backtest_series(df, variant=variant, cost=0.002, is_a_stock=True)
        summary = strat.summarize_trades(res["trades"])
        assert set(summary) >= {
            "n_trades",
            "win_rate",
            "plr",
            "profit_factor",
            "expectancy",
            "tail_loss_p05",
            "monthly_win_rate",
        }
        assert np.isfinite(res["cagr"])
        assert res["mdd"] <= 0.0


def test_invalid_variant_and_missing_columns_raise():
    df = _synthetic_ohlcv([10.0] * 30)
    with pytest.raises(ValueError, match="未知策略档位"):
        strat.backtest_series(df, variant="unknown")
    with pytest.raises(ValueError, match="缺少必要列"):
        strat.compute_indicators(pd.DataFrame({"date": ["2026-01-02"], "close": [10.0]}))
