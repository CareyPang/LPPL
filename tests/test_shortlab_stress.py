import pandas as pd
import pytest

from research.shortlab import stress


def _make_bars(rows):
    return pd.DataFrame(rows, columns=["date", "prev_close", "open", "high", "low", "close", "amount"])


def test_simulate_x2_exits_on_first_non_limit_close_and_holds_limit_up():
    # T=0 信号日; T+1(idx=1) 高开 +3% 买入(10.30); T+2(idx=2) 封涨停续拿(11.33); T+3(idx=3) 未封板收盘离场(12.00)
    bars = _make_bars(
        [
            ("2026-12-01", 9.09, 9.20, 10.00, 9.10, 10.00, 5e8),
            ("2026-12-02", 10.00, 10.30, 11.00, 10.20, 11.00, 6e8),
            ("2026-12-03", 11.00, 11.20, 12.10, 11.10, 12.10, 7e8),
            ("2026-12-04", 12.10, 12.20, 12.80, 11.80, 12.00, 8e8),
        ]
    )
    res = stress.simulate_x2_trade(bars, 0, "000001", open_window=(0.02, 0.06), min_amount=3e8)
    assert res["executed"] is True
    assert res["hold_days"] == 2
    assert res["locked_down_deferred"] is False
    assert res["gross_ret"] == pytest.approx(12.00 / 10.30 - 1.0, abs=1e-5)


def test_simulate_x2_defers_exit_on_locked_limit_down_and_blocks_open_limit_up():
    # T+1 一字涨停买不到
    oneword = _make_bars(
        [
            ("2026-12-01", 9.09, 9.20, 10.00, 9.10, 10.00, 5e8),
            ("2026-12-02", 10.00, 11.00, 11.00, 11.00, 11.00, 2e8),
            ("2026-12-03", 11.00, 10.50, 10.60, 10.00, 10.20, 5e8),
        ]
    )
    assert stress.simulate_x2_trade(oneword, 0, "000001")["reason"] == "一字涨停买不到"

    # T+2 一字跌停卖不出，强制顺延到 T+3 收盘成交（更保守，不高估退出价）
    locked = _make_bars(
        [
            ("2026-12-01", 9.09, 9.20, 10.00, 9.10, 10.00, 5e8),
            ("2026-12-02", 10.00, 10.40, 10.60, 9.80, 9.90, 5e8),
            ("2026-12-03", 9.90, 8.91, 8.91, 8.91, 8.91, 1e8),  # 一字跌停
            ("2026-12-04", 8.91, 8.50, 8.70, 8.30, 8.40, 4e8),  # 打开跌停
        ]
    )
    res = stress.simulate_x2_trade(locked, 0, "000001", open_window=(0.02, 0.06))
    assert res["executed"] is True
    assert res["locked_down_deferred"] is True
    assert res["hold_days"] == 2
    assert res["gross_ret"] == pytest.approx(8.40 / 10.40 - 1.0, abs=1e-5)

    # 流动性低于门槛被拦
    assert stress.simulate_x2_trade(locked, 0, "000001", min_amount=1e9)["reason"] == "成交额低于防滑点门槛"
    # 市场退潮硬停手被拦
    assert stress.simulate_x2_trade(locked, 0, "000001", market_blocked=True)["reason"] == "退潮期硬停手"


def test_slippage_stress_table_reports_multiple_cost_tiers():
    tbl = stress.slippage_stress_table([0.05, -0.02, 0.03, -0.01])
    assert set(tbl) == {"0.3%", "0.5%", "0.6%", "0.8%"}
    assert tbl["0.3%"]["mean"] > tbl["0.8%"]["mean"]
    assert tbl["0.3%"]["n"] == 4 and tbl["0.3%"]["win"] == 0.5
