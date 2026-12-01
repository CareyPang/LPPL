import numpy as np
import pandas as pd

from research.eval import lppls_stock_screen as screen


def _rows(n_dates=12, per_date=40, edge=0.05):
    rng = np.random.default_rng(1)
    rows = []
    for d in range(n_dates):
        for k in range(per_date):
            signal = k < per_date // 2
            rows.append({
                "date": f"2022-{d + 1:02d}-28", "code": f"c{k}", "buyable": True,
                "conf_6_12": 0.5 if signal else 0.0, "conf_12_24": 0.0,
                "r60": (edge if signal else 0.0) + rng.normal(0, 0.01), "r20": 0.0, "r120": 0.0,
                "worst_up": 0.1, "worst_down": -0.1,
            })
    return pd.DataFrame(rows)


def _regime(rows):
    dates = sorted(set(rows.date))
    return pd.Series([("bull", "bear", "range")[i % 3] for i in range(len(dates))], index=dates)


def test_month_ends_takes_last_trading_day_inside_segment():
    dates = pd.Index(["2022-01-03", "2022-01-28", "2022-02-25", "2022-02-28", "2022-03-01"])
    assert screen.month_ends(dates, "2022-01-01", "2022-02-28") == ["2022-01-28", "2022-02-28"]


def test_screen_cap_is_a_fixed_random_sample():
    table = pd.DataFrame({"date": "2022-01-28", "code": [f"c{i:04d}" for i in range(500)],
                          "amount": 1e9, "drop": -0.5, "rise": 0.0, "raw": 10.0})
    first, second = screen.screened(table, "cn"), screen.screened(table.sample(frac=1, random_state=3), "cn")
    assert len(first) == screen.CAP and set(first.code) == set(second.code)
    assert first.n_screened.eq(500).all()


def test_cn_screen_needs_depth_and_liquidity():
    table = pd.DataFrame({"date": "2022-01-28", "code": ["a", "b", "c"], "amount": [1e9, 1e9, 1e6],
                          "drop": [-0.4, -0.2, -0.5], "rise": 0.0, "raw": 10.0})
    assert list(screen.screened(table, "cn").code) == ["a"]


def test_long_signal_beating_control_passes():
    rows = _rows()
    result = screen.summarise(rows, "cn", 0.5, _regime(rows), True)
    assert result["main"]["n"] == 240 and result["passed"]
    assert abs(result["main"]["excess_mean"] - (0.05 - 0.003)) < 0.005


def test_short_side_flips_sign_and_charges_borrow():
    rows = _rows(edge=-0.05)
    result = screen.summarise(rows, "us", 0.5, _regime(rows), True)
    drag = 0.001 + 0.03 * 60 / 250
    assert abs(result["main"]["excess_mean"] - (0.05 - drag)) < 0.005 and result["passed"]
    losing = screen.summarise(_rows(edge=0.05), "us", 0.5, _regime(rows), True)
    assert not losing["passed"]


def test_choose_keeps_default_when_close_and_skips_thin_grids():
    def r(c, n, mean):
        return {"c": c, "main": {"n": n, "excess_mean": mean}}
    assert screen.choose([r(0.2, 900, 0.012), r(0.35, 500, 0.011), r(0.5, 300, 0.010)])["c"] == 0.5
    assert screen.choose([r(0.2, 900, 0.03), r(0.35, 500, 0.011), r(0.5, 300, 0.010)])["c"] == 0.2
    assert screen.choose([r(0.2, 900, 0.01), r(0.35, 150, 0.09), r(0.5, 100, 0.02)])["c"] == 0.2


def _us_frame(n=700, split_at=None):
    dates = pd.bdate_range("2012-01-02", periods=n).strftime("%Y-%m-%d")
    close = 10 * np.exp(np.linspace(0, 2, n))
    adj = close.copy()
    if split_at is not None:
        adj[split_at:] = adj[split_at:] / 2
    return screen.prepare_us(pd.DataFrame({"date": dates, "open": close, "close": close, "volume": 1e6,
                                           "amount": close * 1e6, "adj": adj}), "T")


def test_us_jump_inside_fit_window_is_excluded_but_older_jump_is_not():
    asof = _us_frame().date.iloc[-61]
    clean = screen.coarse(_us_frame(), "us", [asof])
    recent = screen.coarse(_us_frame(split_at=400), "us", [asof])
    old = screen.coarse(_us_frame(split_at=100), "us", [asof])
    assert not clean.jump.iloc[0] and recent.jump.iloc[0] and not old.jump.iloc[0]
    assert screen.screened(recent, "us").empty and len(screen.screened(clean, "us")) == 1
    assert not clean.jump_ahead.iloc[0]
    assert abs(clean.r60.iloc[0] - (_us_frame().adj.iloc[-1] / _us_frame().open_adj.iloc[-60] - 1)) < 1e-9


def test_us_bad_adjusted_price_only_cuts_what_follows():
    frame = pd.DataFrame({"date": ["2020-01-02", "2020-01-03", "2020-01-06"], "open": [1.0, 0.0, 1.0], "close": 1.0,
                          "volume": 1.0, "amount": 0.0, "adj": [1.0, 1.0, -2.0]})
    kept = screen.prepare_us(frame, "T")
    assert list(kept.date) == ["2020-01-02", "2020-01-03"] and list(kept.buyable) == [True, False]
    assert screen.prepare_us(frame.assign(adj=-1.0), "T") is None
