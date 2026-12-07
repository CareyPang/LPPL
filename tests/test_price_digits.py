import numpy as np
import pandas as pd
import pytest

from research.data import price_digits as pdg


@pytest.mark.parametrize(
    "price, kind",
    [
        (13.66, "对子"), (8.88, "豹子"), (12.22, "豹子"), (4.44, "豹子"), (12.34, "拖拉机"), (17.89, "拖拉机"),
        (44.56, "拖拉机"), (22.88, "AABB"), (122.33, "AABB"), (18.18, "ABAB"), (123.23, "ABAB"), (105.05, "ABAB"),
        (7.88, "对子"), (12.21, ""), (12.12, "ABAB"), (18.00, ""), (0.88, ""), (12.35, ""), (19.01, ""),
    ],
)
def test_classify(price, kind):
    assert pdg.classify(round(price * 100)) == kind


def _bars(code, low, high=None, close=None, volume=None, market="sz", name="测试"):
    low = np.asarray(low, dtype=float)
    high = low + 0.5 if high is None else np.asarray(high, dtype=float)
    close = (low + high) / 2 if close is None else np.asarray(close, dtype=float)
    days = pd.bdate_range("2026-01-05", periods=len(low)).strftime("%Y-%m-%d")
    prev = np.concatenate(([close[0]], close[:-1]))
    volume = np.full(len(low), 1000.0) if volume is None else np.asarray(volume, dtype=float)
    return pd.DataFrame({"date": days, "market": market, "code": code, "name": name, "prev_close": prev,
                         "high": high, "low": low, "close": close, "volume": volume})


IND = pd.DataFrame({"code": ["000001"], "start": ["2000-01-01"], "ind": ["1"], "l1": ["电子"], "l2": ["半导体"], "l3": ["x"]})


def _falling(tail_low, tail_high=None, tail_close=None, tail_volume=None):
    base = np.linspace(40, 21, 130)
    n = len(tail_low)
    low = np.concatenate((base, tail_low))
    high = np.concatenate((base + 0.5, tail_high if tail_high is not None else np.asarray(tail_low) + 0.5))
    close = np.concatenate((base + 0.25, tail_close if tail_close is not None else np.asarray(tail_low) + 0.25))
    volume = np.concatenate((np.full(130, 1000.0), tail_volume if tail_volume is not None else np.full(n, 1000.0)))
    return _bars("000001", low, high, close, volume)


def _tail(result):
    """只看末尾三天里出现的底（前面匀速下跌的 130 天里也会碰巧出现形态价）。"""
    return [e for e in result["bottoms"] if e["date"] >= "2026-07-06"]


def test_bottom_waits_then_breaks_out_on_volume():
    waiting = _tail(pdg.scan(_falling([19.77, 19.9, 20.0]), IND))
    assert [(e["price"], e["type"], e["status"], e["days_left"], e["line"]) for e in waiting] == [
        (19.77, "对子", "waiting", 8, 20.27)
    ]
    assert waiting[0]["l2"] == "半导体"
    broke = _tail(pdg.scan(_falling([19.77, 19.9, 20.0], tail_close=[20.0, 20.1, 20.4], tail_high=[20.27, 20.3, 20.45],
                              tail_volume=[1000, 1000, 1600]), IND))[0]
    assert (broke["status"], broke["confirm_date"]) == ("broke_out", "2026-07-08")
    quiet = _tail(pdg.scan(_falling([19.77, 19.9, 20.0], tail_close=[20.0, 20.1, 20.4], tail_high=[20.27, 20.3, 20.45],
                              tail_volume=[1000, 1000, 1400]), IND))[0]
    assert quiet["status"] == "waiting"  # 没有放量不算突破


def test_bottom_is_void_once_the_low_is_broken():
    result = pdg.scan(_falling([19.77, 19.9, 19.76]), IND)
    first = [e for e in result["bottoms"] if e["price"] == 19.77][0]
    assert (first["status"], first["void_date"]) == ("void", "2026-07-08")
    assert result["industries"]["bottom"] == []


def test_plain_numbers_and_short_history_are_not_listed():
    assert _tail(pdg.scan(_falling([19.78, 19.9, 20.0]), IND)) == []
    assert pdg.scan(_bars("000001", np.linspace(40, 19.77, 100)), IND)["bottoms"] == []


def test_top_warns_on_heavy_close_below_the_bar_low():
    base = np.linspace(10, 29, 130)
    low = np.concatenate((base, [29.5, 28.5, 27.0]))
    high = np.concatenate((base + 0.5, [30.88, 29.6, 28.6]))
    close = np.concatenate((base + 0.25, [30.5, 29.0, 27.2]))
    volume = np.concatenate((np.full(130, 1000.0), [1000, 1000, 2500]))
    top = pdg.scan(_bars("000001", low, high, close, volume), IND)["tops"][0]
    assert (top["price"], top["type"], top["status"], top["line"]) == (30.88, "对子", "warn", 29.5)
    volume[-1] = 1500
    assert pdg.scan(_bars("000001", low, high, close, volume), IND)["tops"][0]["status"] == "waiting"


def test_industry_alert_counts_new_highs_by_sw_level_two():
    frames, rows = [], []
    for i in range(20):
        code = f"{i:06d}"
        up = i < 9  # 20 只里 9 只最后一天创 60 日新高
        low = np.full(70, 10.0)
        high = np.full(70, 10.5)
        if up:
            high[-1] = 11.22 if i < 2 else 11.3
        frames.append(_bars(code, low, high))
        rows.append({"code": code, "start": "2000-01-01", "ind": "1", "l1": "电子", "l2": "半导体", "l3": "x"})
    concepts = pd.DataFrame({"concept": "光模块", "code": [f"{i:06d}" for i in range(4, 20)], "snapshot": "2026-12-07"})
    result = pdg.scan(pd.concat(frames), pd.DataFrame(rows), concepts)
    assert result["alerts"] == [{
        "date": result["asof"], "l1": "电子", "l2": "半导体", "n": 20, "new_high": 9, "share_pct": 45.0,
        "pattern_tops": 2, "pattern_names": ["测试", "测试"], "level": "alert", "high_names": ["测试"] * 9,
    }]
    # 概念板块用快照名单：16 只里 5 只创新高，只记录，不进行业报警
    assert result["concepts"]["snapshot"] == "2026-12-07"
    assert result["concepts"]["today"] == [{
        "date": result["asof"], "concept": "光模块", "n": 16, "new_high": 5, "share_pct": 31.2,
        "pattern_tops": 0, "pattern_names": [], "high_names": ["测试"] * 5,
    }]
    assert result["concepts"]["history"] == []
    assert pdg.scan(pd.concat(frames), pd.DataFrame(rows))["concepts"] == {"snapshot": None, "today": [], "history": []}


def test_concept_snapshot_file_is_complete_and_dated():
    members = pdg.load_concepts()
    assert set(members["concept"]) == {"CPO", "光模块", "存储芯片"}
    assert members["code"].str.fullmatch(r"\d{6}").all() and members["snapshot"].nunique() == 1
    assert not members.duplicated(["concept", "code"]).any()


def test_industry_asof_ignores_later_reclassification():
    ind = pd.DataFrame({"code": ["000001"] * 2, "start": ["2000-01-01", "2026-08-01"], "ind": ["1", "2"],
                        "l1": ["a", "b"], "l2": ["a2", "b2"], "l3": ["a3", "b3"]})
    assert pdg.industry_asof(ind, "2026-07-31").loc["000001", "l2"] == "a2"
    assert pdg.industry_asof(ind, "2026-08-01").loc["000001", "l2"] == "b2"


def test_limit_close_does_not_confirm_and_line_follows_ex_dividend_scale():
    tail = dict(tail_close=[20.0, 20.1, 22.11], tail_high=[20.27, 20.3, 22.11], tail_volume=[1000, 1000, 1600])
    bars = _falling([19.77, 19.9, 20.0], **tail)
    assert _tail(pdg.scan(bars, IND))[0]["status"] == "waiting"  # 主板 10% 涨停收盘，买不到
    chinext = bars.assign(code="300001")
    ind = IND.assign(code="300001")
    assert _tail(pdg.scan(chinext, ind))[0]["status"] == "broke_out"  # 创业板 20%，+10% 不是涨停

    split = _falling([19.77, 19.9, 10.0], tail_close=[20.0, 20.1, 10.1], tail_high=[20.27, 20.3, 10.12])
    split.loc[split.index[-1], "prev_close"] = 10.05  # 10 送 10 除权
    event = _tail(pdg.scan(split, IND))[0]
    assert (event["price"], event["status"], event["line"]) == (19.77, "waiting", 10.13)
