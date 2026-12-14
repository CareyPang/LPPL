"""前瞻评分 v2：未知标签不是顶；连续正标是一个事件；分母只含有完整预警机会的事件。"""
import numpy as np

from research.eval.forward_events import PENDING, SCORED, event_positions, score
from research.eval.original_standard import _alarm_metrics

H = 120


def test_pr292_repro_unknown_tail_is_pending_not_a_perfect_score():
    y = np.r_[np.zeros(120), np.full(80, np.nan)]
    grid = np.array([77, 78, 79])
    alarm = np.array([False, False, True])
    # 旧口径：80 个 NaN 都被当成顶，A1 = A2 = 1.0
    assert len(np.flatnonzero(y)) == 80
    assert _alarm_metrics(alarm, np.flatnonzero(y), grid, H) == (1.0, 1.0)

    events, known_end = event_positions(y)
    assert len(events) == 0 and known_end == 119
    s = score(alarm, grid, events, known_end, H)
    assert s["status"] == PENDING
    assert np.isnan(s["alarm_hit"]) and np.isnan(s["recall"])
    assert s["n_alarm_pending"] == 1 and s["n_alarm_mature"] == 0


def _y(n, tops, known=None, horizon=20):
    y = np.zeros(n)
    for t in tops:
        y[t - horizon:t] = 1
    if known is not None:
        y[known + 1:] = np.nan
    return y


def test_twenty_consecutive_ones_are_one_event():
    events, _ = event_positions(_y(400, [200]))
    assert events.tolist() == [200]


def test_adjacent_tops_split_only_when_labels_separate():
    assert event_positions(_y(400, [200, 230]))[0].tolist() == [200, 230]
    assert event_positions(_y(400, [200, 215]))[0].tolist() == [215]  # 标签连在一起，分不开


def test_segment_cut_by_maturity_is_not_an_event():
    events, known_end = event_positions(_y(400, [200], known=195))
    assert known_end == 195 and events.tolist() == []


def test_event_before_review_window_is_not_in_denominator():
    y = _y(600, [50, 300])
    events, known_end = event_positions(y)
    grid = np.arange(150, 450)
    alarm = np.zeros(len(grid), bool)
    alarm[grid == 250] = True
    s = score(alarm, grid, events, known_end, H)
    assert s["n_events"] == 1 and s["recall"] == 1.0
    assert s["alarm_hit"] == 1.0 and s["lead_median"] == 50


def test_event_without_full_lookback_is_partial():
    events, known_end = event_positions(_y(600, [200]))
    grid = np.arange(150, 450)  # 事件前 120 日从 80 开始，早于首次扫描
    s = score(np.zeros(len(grid), bool), grid, events, known_end, H)
    assert s["n_events"] == 0 and s["n_events_partial"] == 1 and np.isnan(s["recall"])


def test_mature_event_with_no_alarm_gives_recall_zero_and_no_precision():
    events, known_end = event_positions(_y(600, [300]))
    grid = np.arange(150, 450)
    s = score(np.zeros(len(grid), bool), grid, events, known_end, H)
    assert s["status"] == SCORED
    assert s["recall"] == 0.0 and np.isnan(s["alarm_hit"]) and np.isnan(s["first_hit"])


def test_alarm_with_no_event_is_a_miss_once_mature():
    events, known_end = event_positions(np.zeros(600))
    grid = np.arange(150, 450)
    alarm = grid == 200
    s = score(alarm, grid, events, known_end, H)
    assert s["alarm_hit"] == 0.0 and s["first_hit"] == 0.0 and np.isnan(s["recall"])


def test_horizon_endpoints():
    events, known_end = event_positions(_y(800, [400]))
    grid = np.arange(200, 700)
    at = score(grid == 280, grid, events, known_end, H)      # 恰好 120 日
    over = score(grid == 279, grid, events, known_end, H)    # 121 日
    same_day = score(grid == 400, grid, events, known_end, H)
    assert at["alarm_hit"] == 1.0 and at["recall"] == 1.0
    assert over["alarm_hit"] == 0.0 and over["recall"] == 0.0
    assert same_day["alarm_hit"] == 0.0 and same_day["recall"] == 0.0


def test_alarm_too_recent_is_pending():
    y = _y(600, [300], known=519)
    events, known_end = event_positions(y)
    grid = np.arange(150, 520)
    s = score(grid == 450, grid, events, known_end, H)
    assert s["n_alarm_mature"] == 0 and s["n_alarm_pending"] == 1 and np.isnan(s["alarm_hit"])
    assert s["recall"] == 0.0  # 300 处的事件有完整机会而没有报警


def test_missing_scans_are_counted():
    events, known_end = event_positions(_y(600, [300]))
    grid = np.r_[np.arange(150, 250), np.arange(260, 450)]
    s = score(np.zeros(len(grid), bool), grid, events, known_end, H)
    assert s["n_missing_scans"] == 10


def test_event_with_a_gap_in_its_window_is_partial_even_if_alarmed():
    events, known_end = event_positions(_y(600, [300]))
    grid = np.r_[np.arange(150, 250), np.arange(251, 450)]  # 只缺 250 一天
    for alarm in (np.zeros(len(grid), bool), grid == 260):
        s = score(alarm, grid, events, known_end, H)
        assert s["n_events"] == 0 and s["n_events_partial"] == 1 and np.isnan(s["recall"])
        assert s["n_missing_scans"] == 1


def test_alarm_without_clean_lookback_is_not_a_first_alarm():
    events, known_end = event_positions(_y(800, [400]))
    grid = np.arange(300, 700)
    cut = score(grid == 305, grid, events, known_end, H)  # 复核起点之前可能已经在报警
    assert cut["n_first"] == 0 and cut["n_first_unknown"] == 1 and np.isnan(cut["first_hit"])
    assert cut["alarm_hit"] == 1.0
    ok = score(grid == 320, grid, events, known_end, H)   # 前 20 日 300..319 都扫过
    assert ok["n_first"] == 1 and ok["n_first_unknown"] == 0 and ok["first_hit"] == 1.0
    holed = np.r_[np.arange(300, 330), np.arange(331, 700)]
    gap = score(holed == 340, holed, events, known_end, H)
    assert gap["n_first"] == 0 and gap["n_first_unknown"] == 1
