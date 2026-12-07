import numpy as np
import pandas as pd
import pytest

from research.eval import price_digits_backtest as bt


def _stock(code, high, low, close, volume):
    n = len(close)
    dates = pd.bdate_range("2016-01-04", periods=n).strftime("%Y-%m-%d")
    pre = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"code": code, "date": dates, "high": high, "low": low, "close": close,
                         "preclose": pre, "volume": volume})


def _top_then_heavy_break(peak):
    n = 200
    close = np.full(n, 10.0)
    high, low, volume = close + 0.2, close - 0.2, np.full(n, 1000.0)
    t = 150
    close[t - 6:t + 1] = np.linspace(10.3, 11.5, 7)
    high[t - 6:t + 1], low[t - 6:t + 1] = close[t - 6:t + 1] + 0.1, close[t - 6:t + 1] - 0.3
    high[t] = peak
    close[t + 1:], high[t + 1:], low[t + 1:] = 10.9, 11.0, 10.8
    volume[t + 1] = 3000.0
    close[t + 21:] = 9.81  # 确认日之后 20 日
    return high, low, close, volume, t


def test_pattern_lookup_follows_the_page_definition():
    assert bt.is_pattern([12.22, 22.88, 18.18, 12.34, 13.66, 13.65, 13.00]).tolist() == [True] * 5 + [False] * 2


def test_top_event_confirms_on_heavy_close_below_bar_low_and_measures_excess():
    high, low, close, volume, t = _top_then_heavy_break(11.66)
    flat = _stock("000002", np.full(200, 10.2), np.full(200, 9.8), np.full(200, 10.0), np.full(200, 1000.0))
    ev = bt.events(pd.concat([_stock("000001", high, low, close, volume), flat]))
    top = ev[(ev["side"] == "top") & (ev["window"] == 120)]
    row = top[top["date"] == top["date"].max()].iloc[0]
    assert row["pattern"] and row["period"] == "2015-2018"
    assert row["r_2.0_5"] == pytest.approx(9.81 / 10.9 - 1)
    assert row["x_2.0_5"] < 0 and row["x_2.0_5"] > row["r_2.0_5"]  # 市场平均也被这只股票拉低
    summary = bt.summarize(ev)
    assert summary["top_warn"]["pattern"]["2015-2018"]["n"] == 1
    assert summary["top_warn"]["plain"]["2015-2018"]["n"] == 0
    assert len(summary["bottom_grid"]) == 3 * 2 * 4 * 3 * 2
    assert {r["kind"] for r in summary["bottom_grid"]} == {"pattern", "plain"}


def test_new_high_after_the_bar_cancels_the_confirmation():
    high, low, close, volume, t = _top_then_heavy_break(11.66)
    volume[t + 1], high[t + 1] = 1000.0, 11.7  # 第二天先创新高
    volume[t + 2] = 3000.0
    ev = bt.events(_stock("000001", high, low, close, volume))
    row = ev[(ev["side"] == "top") & (ev["date"] == pd.bdate_range("2016-01-04", periods=200)[t].strftime("%Y-%m-%d"))].iloc[0]
    assert np.isnan(row["r_2.0_5"])


def test_industry_days_use_membership_at_the_time():
    frames = []
    for i in range(16):
        high = np.full(130, 10.5)
        if i < 8:
            high[100] = 11.0
        frames.append(_stock(f"{i:06d}", high, np.full(130, 9.5), np.full(130, 10.0), np.full(130, 1.0)))
    panel = pd.concat(frames)
    industry = pd.DataFrame({"code": [f"{i:06d}" for i in range(16)] * 2,
                             "start": ["2000-01-01"] * 16 + ["2016-06-30"] * 16, "l2": ["旧"] * 16 + ["新"] * 16})
    days = bt.industry_days(panel, industry)
    day = days[days["date"] == panel["date"].unique()[100]].iloc[0]
    assert (day["l2"], day["n"], day["k"], day["share"]) == ("旧", 16, 8, 0.5)
    extra = _stock("999999", np.full(130, 10.5), np.full(130, 9.5), np.r_[np.full(110, 10.0), np.full(20, 27.0)], np.full(130, 1.0))
    with_unclassified = bt.industry_days(pd.concat([panel, extra]), industry)
    row = with_unclassified[with_unclassified["date"] == panel["date"].unique()[100]].iloc[0]
    assert row["n"] == 16 and row["x"] == pytest.approx(-0.1)  # 没有行业归属的股票仍计入全市场平均
    assert set(days["l2"]) == {"旧"}  # 之后才生效的归属不往前用；最后 20 日没有后续涨跌，不进样本
