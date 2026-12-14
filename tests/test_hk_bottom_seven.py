import numpy as np
import pandas as pd

from research.eval import hk_bottom_seven as hb


def test_episode_starts_merge_runs_and_need_a_clean_gap():
    sig = np.zeros(300, dtype=bool)
    sig[[10, 11, 12, 50, 72, 140, 201]] = True  # 50 距 12 只有 38 日；72 距 50 只有 22 日；201 距 140 是 61 日
    assert hb.episode_starts(sig).tolist() == [10, 140, 201]
    assert hb.episode_starts(np.zeros(5, dtype=bool)).tolist() == []


def test_gap_boundary_exactly_60_days_is_the_same_event():
    sig = np.zeros(200, dtype=bool)
    sig[[10, 70]] = True
    assert hb.episode_starts(sig).tolist() == [10]
    sig[70], sig[71] = False, True
    assert hb.episode_starts(sig).tolist() == [10, 71]


def test_excess_counts_each_event_once_not_each_signal_day():
    fwd = np.zeros(400)
    fwd[100] = 0.40
    sig = np.zeros(400, dtype=bool)
    sig[100:160] = True  # 60 个信号日，一次事件
    s, n = hb.excess(sig, fwd)
    assert n == 1 and np.isclose(s, 0.40 - fwd.mean())
    assert np.isnan(hb.excess(np.zeros(400, dtype=bool), fwd)[0])


def test_shift_p_small_for_a_real_edge_and_large_for_noise():
    rng = np.random.default_rng(7)
    n = 3000
    fwd = rng.normal(0, 0.05, n)
    sig = np.zeros(n, dtype=bool)
    starts = np.arange(100, n - 100, 300)
    sig[starts] = True
    fwd[starts] = 0.50
    p, shifts = hb.shift_p(sig, fwd)
    assert shifts == n - 2 * hb.MIN_SHIFT + 1 and p <= 0.01
    noise, _ = hb.shift_p(sig, rng.normal(0, 0.05, n))
    assert noise > 0.05


def test_items_use_only_past_data():
    rng = np.random.default_rng(3)
    days = pd.bdate_range("2010-01-01", periods=900)
    close = pd.Series(20000 * np.exp(np.cumsum(rng.normal(-0.0005, 0.02, 900))), index=days)
    px = pd.DataFrame(dict(close=close, volume=rng.uniform(1, 3, 900) * 1e9))
    v = pd.Series(rng.uniform(15, 60, 900), index=days)
    full = hb.items(px, v)
    cut = hb.items(px.iloc[:700], v.iloc[:700])
    pd.testing.assert_frame_equal(full.iloc[:700], cut)


def test_major_lows_need_a_30pct_fall_and_a_30pct_rebound():
    days = pd.bdate_range("2020-01-01", periods=8)
    c = pd.Series([100, 80, 69, 60, 70, 79, 95, 96], index=days)  # 低点 60，79 时反弹 31.7%
    assert hb.major_lows(c) == [days[3]]
    assert hb.major_lows(pd.Series([100, 75, 100, 74, 99], index=days[:5])) == []


def test_verdict_rules():
    row = pd.Series(dict(events=5, S=0.3, p=0.001))
    assert hb.verdict(row, 0.1) == "样本不足"
    row["events"] = 6
    assert hb.verdict(row, 0.1) == "通过"
    assert hb.verdict(row, -0.1) == "无证据"
    row["p"] = 0.02
    assert hb.verdict(row, 0.1) == "无证据"
