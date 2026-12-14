import numpy as np
import pandas as pd

from research.data.hk_context import available_from, monthly_to_daily, panel, past_percentile


def test_percentile_uses_only_past_values():
    values = pd.Series([1.0, 2.0, 3.0, 2.5, 100.0])
    base = past_percentile(values, 2)
    changed = past_percentile(pd.concat([values[:4], pd.Series([-50.0])], ignore_index=True), 2)
    assert np.isnan(base[0])
    assert base[:4].equals(changed[:4])
    assert base[2] == 1.0 and base[3] == 0.75


def test_month_end_value_is_visible_only_from_next_trading_day():
    days = pd.bdate_range("2024-01-25", "2024-03-05")
    monthly = pd.DataFrame({"pe": [10.0, 12.0]}, index=pd.to_datetime(["2024-01-31", "2024-02-29"]))
    daily = monthly_to_daily(monthly, days)
    assert np.isnan(daily.loc["2024-01-31", "pe"])
    assert daily.loc["2024-02-01", "pe"] == 10.0
    assert daily.loc["2024-02-29", "pe"] == 10.0
    assert daily.loc["2024-03-01", "pe"] == 12.0


def test_month_end_after_last_trading_day_is_dropped():
    days = pd.bdate_range("2024-01-25", "2024-01-31")
    assert available_from(pd.to_datetime(["2024-01-31"]), days).isna().all()


def test_panel_daily_series_lag_one_trading_day():
    days = pd.bdate_range("2020-01-01", "2021-12-31")
    months = pd.date_range("2005-01-31", "2021-11-30", freq="ME")
    valuation = pd.DataFrame({"pe": np.linspace(8, 16, len(months)), "dividend_yield": 3.0}, index=months)
    us = pd.Series(2.0, index=pd.bdate_range("2004-01-01", "2021-12-31"))
    south = pd.DataFrame({"net_buy": 1.0}, index=days)
    south.loc[days[-1], "net_buy"] = 1000.0
    ah = pd.Series(np.arange(len(days), dtype=float), index=days)
    out = panel(valuation, us, south, ah, days)
    assert out["southbound_20d"].iloc[-1] == 20.0  # 当天的 1000 不进当天的读数
    assert out["ah_premium"].iloc[-1] == len(days) - 2
    assert out["dy_minus_us10y"].iloc[-1] == 1.0
    assert out["pe_pct"].iloc[-1] == 1.0


def test_leap_february_dated_28th_is_treated_as_month_end():
    days = pd.bdate_range("2024-01-01", "2024-03-05")
    valuation = pd.DataFrame({"pe": [10.0, 12.0], "dividend_yield": 3.0}, index=pd.to_datetime(["2024-01-31", "2024-02-28"]))
    us = pd.Series(2.0, index=days)
    us.loc["2024-02-29"] = 2.5
    south = pd.DataFrame({"net_buy": 1.0}, index=days)
    out = panel(valuation, us, south, None, days)
    assert out.loc["2024-02-29", "pe"] == 10.0
    assert out.loc["2024-03-01", "pe"] == 12.0
    assert out.loc["2024-03-01", "dy_minus_us10y"] == 0.5


def test_last_session_before_closure_is_visible_during_closure():
    days = pd.bdate_range("2023-01-02", "2024-10-10")
    open_days = days[(days < "2024-10-01") | (days > "2024-10-07")]
    south = pd.DataFrame({"net_buy": 1.0}, index=open_days)
    south.loc["2024-09-30", "net_buy"] = 101.0
    valuation = pd.DataFrame({"pe": 10.0, "dividend_yield": 3.0}, index=pd.date_range("2010-01-31", "2024-09-30", freq="ME"))
    out = panel(valuation, pd.Series(2.0, index=days), south, None, days)
    assert out.loc["2024-09-30", "southbound_20d"] == 20.0
    assert out.loc["2024-10-01", "southbound_20d"] == 120.0
    assert out.loc["2024-10-08", "southbound_20d"] == 120.0
