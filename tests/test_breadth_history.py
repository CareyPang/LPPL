import numpy as np
import pandas as pd

from research.eval.breadth_history import compute


def _frame(n_days=40):
    dates = pd.bdate_range("2020-01-01", periods=n_days).strftime("%Y-%m-%d")
    rows = []
    for code, drift in (("sh.600001", 1.01), ("sz.000002", 0.99)):
        px = 10.0
        for i, day in enumerate(dates):
            pre = px
            # 第 30 天 sh.600001 十送十：前收减半，原始价腰斩但收益为正
            if code == "sh.600001" and i == 30:
                pre = px / 2
            px = round(pre * drift, 4)
            halted = code == "sz.000002" and i == 10
            rows.append({
                "date": day, "code": code, "open": px, "high": px, "low": px,
                "close": pre if halted else px, "preclose": pre,
                "volume": 0 if halted else 100, "amount": 0 if halted else 1e3,
                "tradestatus": 0 if halted else 1, "isST": 0,
                "source": "baostock:test"})
            if halted:
                px = pre
    return pd.DataFrame(rows).sort_values(["code", "date"]).reset_index(
        drop=True)


def test_counts_adjustment_and_denominators():
    day, brk = compute(_frame())
    last = day.iloc[-1]
    assert last["eligible_n"] == 2 and last["adv"] == 1 and last["dec"] == 1
    assert last["NH20_adj_n"] == 1 and last["NL20_adj_n"] == 1
    # 除权当天：原始价创新低，按收益链不算
    ex = day.iloc[30]
    assert ex["NL20_raw_n"] == 2 and ex["NL20_adj_n"] == 1
    assert ex["NH20_adj_n"] == 1
    assert len(brk) == 1 and brk["code"].iloc[0] == "sh.600001"
    halt = day.iloc[10]
    assert halt["suspended_n"] == 1 and halt["eligible_n"] == 1
    # 第 20 根有效 K 线起才有分母；停牌股晚一天
    assert day["valid20_adj"].iloc[18] == 0
    assert day["valid20_adj"].iloc[19] == 1
    assert day["valid20_adj"].iloc[20] == 2
    assert (day["missing20_adj"] == day["eligible_n"] - day["valid20_adj"]).all()


def test_truncation_does_not_change_past_rows():
    full, _ = compute(_frame())
    cut = full["date"].iloc[25]
    part, _ = compute(_frame()[lambda d: d["date"] <= cut])
    num = [c for c in full.columns if c not in ("date", "source")]
    a = part[num].astype(float).to_numpy()
    b = full[num].iloc[:26].astype(float).to_numpy()
    assert np.array_equal(a, b, equal_nan=True)


def test_mcl_is_difference_of_two_emas():
    day, _ = compute(_frame())
    net = (day["adv"] - day["dec"]).astype(float)
    want = net.ewm(alpha=0.10, adjust=False).mean() - net.ewm(
        alpha=0.05, adjust=False).mean()
    assert np.allclose(day["mcl"], want)
    assert day["ema_010"].iloc[0] == net.iloc[0]


def test_equal_prices_are_not_breakouts():
    from research.eval.breadth_history import _roll

    flat = np.full(30, 10.03)
    r = _roll(flat, 20)
    assert not r["P"].any() and not r["NH"].any() and not r["NL"].any()
    # 涨 1% 再跌回原价：连乘价格只差浮点尾差，不算新低
    x = np.exp(np.cumsum(np.log1p(np.r_[0.0, [0.01, -0.01 / 1.01] * 15])))
    r = _roll(x, 20)
    assert not r["NL"].any()


def test_touch_low_and_ratio_columns():
    f = _frame(30)
    # sz.000002 一路下跌；让最后一天收在前一天的价位：触及前低但没有跌破
    last = f[(f["code"] == "sz.000002")].index[-1]
    f.loc[last, "close"] = f.loc[last, "preclose"]
    day, _ = compute(f)
    end = day.iloc[-1]
    assert end["NL20_adj_n"] == 0
    assert end["nl60_strict_n"] == 0 and end["nl60_touch_n"] == 0  # 不足 60 根
    full, _ = compute(_frame(70))
    assert (full["nl60_touch_n"] >= full["nl60_strict_n"]).all()
    assert full["nl60_strict_n"].equals(full["NL60_adj_n"])
    assert full["ratio_net_adv"].abs().max() <= 1000
    assert full["mcl_warm"].sum() == 0
