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


def test_signal_just_before_the_sample_blocks_a_false_first_event():
    sig = np.zeros(200, dtype=bool)
    sig[[5, 100]] = True
    lead = np.zeros(60, dtype=bool)
    assert hb.episode_starts(sig, lead=lead).tolist() == [5, 100]
    lead[50] = True  # 样本开始前 10 日有信号：第 5 日距它只有 15 日，不是新事件
    assert hb.episode_starts(sig, lead=lead).tolist() == [100]
    fwd = np.zeros(200)
    fwd[5], fwd[100] = -0.5, 0.2
    assert hb.excess(sig, fwd, lead)[1] == 1 and np.isclose(hb.excess(sig, fwd, lead)[0], 0.2 - fwd.mean())


def test_load_drops_market_wide_closures_but_keeps_one_index_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(hb, "DATA", tmp_path)
    head = "date,open,close,high,low,volume\n"
    (tmp_path / "HSI.csv").write_text(
        head + "2023-07-13,10,11,12,9,5\n2023-07-14,11,12,13,10,5\n"
        "2023-07-17,12,12,12,12,0\n2023-07-18,12,12,12.5,11.5,5\n2023-07-19,12,13,13,12,5\n"
    )
    (tmp_path / "X.csv").write_text(
        head + "2023-07-13,5,6,6,5,1\n2023-07-14,6,7,7,6,1\n"
        "2023-07-17,7,7,7,7,0\n2023-07-18,7,7,7,7,0\n2023-07-19,7,8,8,7,1\n"  # 07-18 只有 X 缺数，市场是开的
    )
    assert [str(d.date()) for d in hb.load("HSI").index] == ["2023-07-13", "2023-07-14", "2023-07-18", "2023-07-19"]
    assert [str(d.date()) for d in hb.load("X").index] == ["2023-07-13", "2023-07-14", "2023-07-18", "2023-07-19"]


def test_shifted_runs_that_wrap_around_are_one_event():
    sig = np.zeros(1000, dtype=bool)
    sig[980:] = True  # 平移 10 日后这一段跨过首尾：开头 10 日 + 末尾 10 日，仍是同一次事件
    moved = np.roll(sig, 10)
    assert hb.episode_starts(moved).tolist() == [0, 990]
    assert hb.episode_starts(moved, lead=moved[-hb.GAP:]).tolist() == [990]


def test_valid_waits_for_the_aftershock_baseline():
    rng = np.random.default_rng(5)
    days = pd.bdate_range("2010-01-01", periods=400)
    px = pd.DataFrame(dict(close=20000 * np.exp(np.cumsum(rng.normal(0, 0.02, 400))), volume=1e9), index=days)
    valid = hb.items(px, pd.Series(25.0, index=days))["valid"].to_numpy()
    assert not valid[:251].any() and valid[251:].all()
