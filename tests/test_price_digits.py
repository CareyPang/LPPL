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
    assert result["concepts"]["snapshot"] == "2026-12-07" and result["concepts"]["boards"] == 1
    assert result["concepts"]["today"] == [{
        "date": result["asof"], "concept": "光模块", "n": 16, "new_high": 5, "share_pct": 31.2,
        "pattern_tops": 0, "pattern_names": [], "high_names": ["测试"] * 5,
    }]
    assert result["concepts"]["history"] == []
    empty = pdg.scan(pd.concat(frames), pd.DataFrame(rows))["concepts"]
    assert (empty["snapshot"], empty["boards"], empty["top"], empty["bottom"], empty["today"]) == (None, 0, [], [], [])


def test_concepts_are_ranked_by_how_many_members_are_on_the_list():
    def event(status="watch", date="2026-12-07"):
        return ([{"status": status, "date": date, "side": "top", "record": True, "cci": True}], np.zeros(70, bool))

    codes = ["000001", "000002", "000003", "000016"]
    frames = [_bars(code, np.full(70, 10.0), np.full(70, 10.5)) for code in codes]
    concepts = pd.DataFrame({
        "concept": ["甲"] * 20 + ["乙"] * 15 + ["丙"] * 15,
        "code": [f"{i:06d}" for i in range(20)] + [f"{i:06d}" for i in range(15)] + [f"{i:06d}" for i in range(100, 115)],
        "snapshot": "2026-12-07",
    })
    industry = pd.DataFrame(
        [{"code": code, "start": "2000-01-01", "ind": "1", "l1": "电子", "l2": "半导体", "l3": "x"} for code in codes]
    )
    original = pdg._stock_events
    try:
        calls = iter([event(), event(date="2026-12-04"), event(status="void"), event()])
        pdg._stock_events = lambda g: next(calls)
        result = pdg.scan(pd.concat(frames), industry, concepts)
    finally:
        pdg._stock_events = original
    rank = result["concepts"]["top"]
    # 甲 3 只（已作废的不算）、乙 2 只；丙没有，不进排名
    assert [(r["concept"], r["count"], r["n"], r["share_pct"]) for r in rank] == [("甲", 3, 20, 15.0), ("乙", 2, 15, 13.3)]
    assert all(type(r["share_pct"]) is float for r in rank)
    assert result["concepts"]["market_pct"]["top"] == 75.0  # 4 只股票里 3 只在名单上


def test_concept_snapshot_file_covers_all_theme_boards():
    from research.data import concept_members as cm

    members = pdg.load_concepts()
    assert members["concept"].nunique() >= cm.MIN_BOARDS and {"光通信模块", "存储芯片", "人形机器人"} <= set(members["concept"])
    assert members["code"].str.fullmatch(r"\d{6}").all() and members["snapshot"].nunique() == 1
    assert not members.duplicated(["concept", "code"]).any()
    assert not members["concept"].str.contains(cm.NOT_THEME).any()
    size = members.groupby("concept").size()
    assert size.min() >= cm.MIN_MEMBERS and size.max() <= cm.MAX_MEMBERS


def test_concept_select_drops_regions_industries_and_status_tags():
    from research.data import concept_members as cm

    codes = [f"{i:06d}" for i in range(1, 17)]
    rows = pd.DataFrame(
        [{"SECURITY_CODE": c, "BOARD_NAME": b, "BOARD_TYPE": t}
         for b, t in (("光通信模块", None), ("广东板块", "板块"), ("半导体", "行业"), ("融资融券", None), ("百日新高", None),
                      ("北上重仓", None), ("证金持股", None), ("央视50_", None), ("上海自贸", None))
         for c in codes]
        + [{"SECURITY_CODE": "920001", "BOARD_NAME": "光通信模块", "BOARD_TYPE": None},
           {"SECURITY_CODE": "000001", "BOARD_NAME": "小概念", "BOARD_TYPE": None}]
    )
    out = cm.select(rows, "2026-12-07")
    assert set(out["concept"]) == {"光通信模块"} and len(out) == 16 and list(out.columns) == ["concept", "code", "snapshot"]


def test_day_high_needs_no_new_high_and_flags_industry_wide_spikes():
    frames = []
    for i in range(20):
        code = f"{i + 1:06d}"
        low, high, close = np.full(10, 9.9), np.full(10, 10.2), np.full(10, 10.0)
        if i < 8:
            high[-1], close[-1] = (10.88 if i < 3 else 11.0 if i == 3 else 10.87), 10.3
        frames.append(_bars(code, low, high, close))
    bars = pd.concat(frames, ignore_index=True)
    ind = pd.DataFrame({"code": [f"{i + 1:06d}" for i in range(20)], "start": "2000-01-01", "ind": "1", "l1": "电子", "l2": "半导体", "l3": "x"})
    out = pdg.scan(bars, ind)
    assert out["tops"] == []
    day = out["day_high"]
    assert (day["stocks"], day["pattern"], day["spike"], day["both"]) == (20, 4, 8, 4)
    assert {e["type"] for e in day["items"]} == {"对子", "整数"}
    alert = day["alerts"][0]
    assert (alert["l2"], alert["n"], alert["spike"], alert["share_pct"], alert["pattern"]) == ("半导体", 20, 8, 40.0, 4)
    assert pdg.classify_high(74600) == "整数" and pdg.classify_high(13488) == "对子" and pdg.classify_high(16660) == ""
    tech = day["tech_alert"]
    assert (tech["l1"], tech["n"], tech["spike"], tech["share_pct"], tech["pattern"]) == (["电子", "计算机", "通信"], 20, 8, 40.0, 4)
    assert tech["parts"] == [{"l2": "半导体", "n": 20, "spike": 8, "share_pct": 40.0}]
    for row in (alert, tech):
        assert len(row["spike_codes"]) == len(row["spike_names"]) == 8
        names = dict(zip(bars["code"], bars["name"], strict=True))
        assert [names[c] for c in row["spike_codes"]] == row["spike_names"]
    assert all("spike_codes" not in r for r in day["tech_history"])
    assert day["tech_history"] == []
    other = pdg.scan(bars, ind.assign(l1="食品饮料", l2="白酒Ⅱ"))["day_high"]
    assert other["tech_alert"] is None and other["alerts"][0]["l2"] == "白酒Ⅱ"


def test_pattern_high_without_new_high_or_cci_is_listed_and_only_marked():
    flat = np.full(128, 20.0)
    low = np.concatenate((flat - 0.5, [19.6, 19.6, 19.6, 19.6, 19.6]))
    high = np.concatenate(([25.0], flat[1:] + 0.5, [20.4, 20.33, 20.4, 20.4, 20.3]))  # 20.33 低于 120 日内的 20.5
    close = np.concatenate((flat, [20.0, 20.0, 20.0, 20.0, 20.0]))
    out = pdg.scan(_bars("000001", low, high, close), IND)
    top = [e for e in out["tops"] if e["price"] == 20.33][0]
    assert (top["type"], top["record"], top["cci"]) == ("对子", False, False)
    rising = np.linspace(10, 29, 130)
    marked = pdg.scan(_bars("000001", np.concatenate((rising, [29.5])), np.concatenate((rising + 0.5, [30.88])),
                            np.concatenate((rising + 0.25, [30.5]))), IND)["tops"][0]
    assert (marked["price"], marked["record"], marked["cci"]) == (30.88, True, True)


def test_unmarked_entries_are_kept_for_five_days_only():
    flat = np.full(125, 20.0)
    low = np.concatenate((flat - 0.5, np.full(10, 19.6)))
    high = np.concatenate(([25.0], flat[1:] + 0.5, [20.33, 20.4, 20.4, 20.4, 20.4, 20.4, 20.4, 20.22, 20.3, 20.3]))
    out = pdg.scan(_bars("000001", low, high, np.full(135, 20.0)), IND)
    assert [e["price"] for e in out["tops"]] == [20.22]
    assert out["params"]["plain_days"] == 5


def test_industry_line_counts_a_stock_once_even_with_patterns_on_several_days():
    flat = np.full(130, 20.0)
    high = np.concatenate(([25.0], flat[1:] + 0.5, [20.33, 20.33, 20.33]))
    out = pdg.scan(_bars("000001", np.concatenate((flat - 0.5, np.full(3, 19.6))), high, np.full(133, 20.0)), IND)
    assert len([e for e in out["tops"] if e["status"] != "void"]) > 1
    assert [(r["l2"], r["count"]) for r in out["industries"]["top"]] == [("半导体", 1)]

