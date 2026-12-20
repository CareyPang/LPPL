import numpy as np
import pandas as pd

from research.eval import short_term_styles as m


def _frame(closes, code="sz.000001", opens=None, highs=None, lows=None, amount=2e9):
    closes = np.array(closes, dtype=float)
    dates = pd.bdate_range("2015-01-05", periods=len(closes)).strftime("%Y-%m-%d")
    pre = np.r_[closes[0], closes[:-1]]
    opens = pre.copy() if opens is None else np.array(opens, dtype=float)
    highs = np.maximum(opens, closes) if highs is None else np.array(highs, dtype=float)
    lows = np.minimum(opens, closes) if lows is None else np.array(lows, dtype=float)
    return pd.DataFrame(
        {
            "date": dates,
            "code": code,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "preclose": pre,
            "volume": 1,
            "amount": amount,
            "tradestatus": 1,
            "isST": 0,
        }
    )


def _signals(frame):
    return m.signals_from_frames([frame]).set_index("date")


FLAT = [10.0] * 70


def test_board_relay_buys_at_limit_price_and_skips_one_word_boards():
    # 第 70 天首板，第 71 天触板后炸板（收 11.5），第 72 天收 12.0
    frame = _frame(FLAT + [11.0, 11.5, 12.0])
    frame.loc[71, "high"] = 12.1
    s = _signals(frame)
    day = frame.date[71]
    assert bool(s.sig_a[day])
    assert not s.limit[day]
    assert np.isclose(s.a_ret[day], 12.0 / 12.1 - 1, atol=1e-6)
    assert not bool(s.sig_a[frame.date[70]])

    one_word = _frame(FLAT + [11.0, 12.1, 12.0], opens=FLAT + [10.0, 12.1, 12.1])
    assert not bool(_signals(one_word).sig_a[one_word.date[71]])


def test_break_gamble_and_rebound_confirmation():
    # 两连板 → 断板收阴 → 次日重新涨停并收复
    closes = FLAT + [11.0, 12.1, 11.5, 12.65, 12.8, 12.9]
    frame = _frame(closes)
    s = _signals(frame)
    broke, back = frame.date[72], frame.date[73]
    assert bool(s.sig_c[broke]) and not bool(s.sig_d[broke])
    assert bool(s.sig_d[back]) and not bool(s.sig_c[back])
    # C：次日开盘 11.5 买入，再下一日收盘 12.8 卖出
    assert np.isclose(s.r1[broke], 12.8 / 11.5 - 1, atol=1e-6)

    # 断板当天跌停的不算；反包没有收复最后一个连板日收盘价的不算
    down = _frame(FLAT + [11.0, 12.1, 10.89, 11.98, 12.0, 12.0])
    sd = _signals(down)
    assert not bool(sd.sig_c[down.date[72]])
    assert not bool(sd.sig_d[down.date[73]])


def test_break_after_single_board_is_not_a_signal():
    frame = _frame(FLAT + [11.0, 10.8, 11.88, 11.9, 11.9])
    s = _signals(frame)
    assert not s.sig_c.any() and not s.sig_d.any()


def test_suspension_breaks_the_chain():
    frame = _frame(FLAT + [11.0, 12.1, 11.5, 12.0, 12.0])
    other = _frame(FLAT + [10.0] * 6, code="sz.000002")
    gap = frame.drop(index=71).reset_index(drop=True)
    gap.loc[71, "preclose"] = 11.0
    rows = m.signals_from_frames([gap, other])
    assert not rows[rows.code == "sz.000001"].sig_c.any()


def test_pullback_needs_runup_limit_day_and_first_touch_of_ma10():
    rise = [10.0, 11.0, 12.1, 13.0, 14.0, 15.0]
    drift = [14.9, 14.8, 14.7, 14.6, 14.5, 14.0, 13.9]
    closes = FLAT + rise + drift
    frame = _frame(closes)
    s = _signals(frame)
    hits = s.index[s.shape_b]
    assert len(hits) == 1
    i = list(frame.date).index(hits[0])
    ma10 = np.mean(closes[i - 9 : i + 1])
    assert frame.low[i] <= ma10
    assert all(frame.low[j] > np.mean(closes[j - 9 : j + 1]) for j in range(76, i))

    small = _signals(_frame(closes, amount=5e8))
    assert not small.shape_b.any()
    no_limit = _signals(_frame(FLAT + [10.0, 10.9, 11.8, 12.8, 13.9, 15.0] + drift))
    assert not no_limit.shape_b.any()


def test_capacity_rank_keeps_top_three_per_industry():
    rows = pd.DataFrame(
        {
            "date": "2020-01-02",
            "code": list("abcde"),
            "l2": ["x"] * 4 + ["y"],
            "eligible": True,
            "amt20": [5e9, 4e9, 3e9, 2e9, 2e9],
            "shape_b": True,
        }
    )
    out = m.add_capacity(rows)
    assert list(out.sig_b) == [True, True, True, False, True]
    assert out.sig_b_loose.all()


def test_judge_requires_positive_excess_in_every_segment():
    days = pd.bdate_range("2015-01-05", "2026-11-27").strftime("%Y-%m-%d")
    rng = np.random.default_rng(0)
    good = pd.Series(0.01 + rng.normal(0, 0.01, len(days)), index=days)
    assert m.judge(good, good)["verdict"] == "可以参与"
    thin = good - 0.008
    assert m.judge(good, thin)["verdict"] == "有超额但扣成本后不赚钱"
    flipped = good.copy()
    flipped[flipped.index >= "2022-01-01"] -= 0.03
    assert m.judge(flipped, flipped)["verdict"] == "没有可分辨的超额"
    assert m.judge(good.iloc[:100], good.iloc[:100])["verdict"] == "没有可分辨的超额"
