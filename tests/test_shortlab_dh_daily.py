import json
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from research.shortlab import dh_daily as dh

FLOW = lambda sym, day: (1e6, -2e6)  # noqa: E731
NOW = datetime(2026, 12, 23, 15, 30, tzinfo=ZoneInfo("Asia/Shanghai"))


def _frame(code, days, closes, turn=5.0, amt_wan=30000.0):
    c = np.array(closes, dtype=float)
    pc = np.r_[c[0], c[:-1]]
    return pd.DataFrame(
        dict(date=days, code=code, open=pc, high=np.maximum(c, pc), low=np.minimum(c, pc), close=c, preclose=pc,
             amount=amt_wan * 1e4, isST=0, turn=turn, amt_wan=amt_wan)
    )  # fmt: skip


def _days(n):
    return [d.date().isoformat() for d in pd.bdate_range(end="2026-12-23", periods=n)]


def _broken(code, washes=1):
    """横盘 → 一个涨停 → 断板回落 washes 天。"""
    days = _days(330)
    closes = [10.0] * (330 - 1 - washes) + [11.0] + [10.6 - 0.05 * k for k in range(washes)]
    return _frame(code, days, closes)


def test_frame_uses_adjusted_ratio_for_preclose_on_ex_dividend_days():
    raw = [
        [d, "0", c, "0", "0", "0", {}, "1.0", "100.0"]
        for d, c in (
            ("2026-12-01", "10.00"),
            ("2026-12-02", "11.00"),
            ("2026-12-03", "5.50"),
            ("2026-12-04", "5.61"),
        )
    ]
    qfq = [
        [d, "0", c]
        for d, c in (
            ("2026-12-01", "5.00"),
            ("2026-12-02", "5.50"),
            ("2026-12-03", "5.50"),
            ("2026-12-04", "5.61"),
        )
    ]  # d3 十送十
    g = dh.frame(raw, qfq, "sh.600001", False)
    assert g.preclose.tolist() == [10.0, 5.5, 5.5]  # 除权日的前收盘是 5.50，不是 11.00
    assert g.amount.tolist() == [1e6] * 3 and g.turn.tolist() == [1.0] * 3
    assert dh.frame(raw, qfq, "sh.600001", False, "2026-12-03").date.tolist() == [
        "2026-12-02",
        "2026-12-03",
    ]  # 晚于信号日的不用


def test_cash_dividend_later_does_not_turn_a_gain_into_a_limit_up():
    # 腾讯前复权是减分红：10.00 → 10.90（+9%）在前复权里是 9.00 → 9.90（+10%），不能按前复权涨幅反推前收盘
    c = np.array([10.0, 10.9, 10.2, 10.3, 10.4])
    q = np.array([9.0, 9.9, 10.2, 10.3, 10.4])  # 第 3 天除息 1 元，除权参考价 9.90
    assert dh.preclose(c, q)[1:].tolist() == [10.0, 9.9, 10.2, 10.3]
    # 送转前两天收盘相同：不能当成现金分红，否则更早的涨停（9.09 → 10.00）会被抹掉
    c = np.array([9.0, 9.09, 10.0, 10.0, 5.0, 5.1])
    q = np.array([4.5, 4.55, 5.0, 5.0, 5.0, 5.1])  # 第 5 天十送十
    assert dh.preclose(c, q)[1:].tolist() == [9.0, 9.09, 10.0, 5.0, 5.0]


def test_frame_rebuilds_preclose_before_cutting_to_the_signal_day():
    days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    raw = [
        [d, "0", c, "0", "0", "0", {}, "1.0", "100.0"]
        for d, c in zip(days, ["10.00", "10.90", "10.20", "10.30"], strict=True)
    ]
    qfq = [
        [d, "0", c] for d, c in zip(days, ["9.00", "9.90", "10.20", "10.30"], strict=True)
    ]  # 12-03 除息 1 元
    assert dh.frame(raw, qfq, "sh.600001", False, "2026-12-02").preclose.tolist() == [10.0]


def test_signal_needs_a_recent_limit_up_and_no_limit_up_today():
    s = dh.signal(_broken("sh.600001"), "2026-12-23")
    assert s and s["streak"] == 1 and s["gap_days"] == 1 and s["c_2b"] and s["limit_low"] == 10.0
    assert dh.signal(_broken("sh.600001"), "2026-12-22") is None  # 最后一根不是信号日
    flat = _frame("sh.600002", _days(330), [10.0] * 330)
    assert dh.signal(flat, "2026-12-23") is None
    up = _frame("sh.600003", _days(330), [10.0] * 329 + [11.0])
    assert dh.signal(up, "2026-12-23") is None  # 当天涨停不算断板
    assert dh.signal(_broken("sh.600004", washes=4), "2026-12-23") is None  # 超过 3 天


def test_lists_have_no_price_floor_and_rank_by_fit():
    base = dict(H=False, nl20=0, miss=[], above20=False, trend=False)
    sigs = [dict(base, code="b", dscore=9, close=3.2), dict(base, code="a", dscore=10, close=40.0),
            dict(base, code="c", dscore=8, close=9.0), dict(base, code="h1", dscore=2, H=True, nl20=3),
            dict(base, code="h2", dscore=2, H=True, nl20=7)]  # fmt: skip
    d, h = dh.lists(sigs)
    assert [s["code"] for s in d] == ["a", "b"] and [s["code"] for s in h] == ["h2", "h1"]
    # 并列时叠加项（20 日线上、趋势加金叉、资金净流入）多的在前；取不到资金流向不算流入
    tie = [dict(base, code="x", dscore=9, flow1=None), dict(base, code="y", dscore=9, above20=True),
           dict(base, code="z", dscore=9, above20=True, trend=True, flow1=5.0)]  # fmt: skip
    assert [s["code"] for s in dh.lists(tie)[0]] == ["z", "y", "x"]


def test_run_appends_ledger_keeps_day_files_and_saves_minutes(tmp_path):
    names = {f"sh60000{i}": f"股{i}" for i in range(1, 5)}
    frames = {
        "sh600001": _broken("sh.600001"),
        **{f"sh60000{i}": _frame(f"sh.60000{i}", _days(330), [10.0] * 330) for i in (2, 3, 4)},
    }
    load = lambda item, day: frames[item[0]]  # noqa: E731
    seen = []

    def load_minute(sym):
        seen.append(sym)
        return {"date": "20261223", "bars": ["0930 10.60 100 106000.00"]}

    orig = dh.lists
    try:
        dh.lists = lambda sigs: (sigs, [])  # 测试里把候选都放进 D
        prev, out = tmp_path / "prev", tmp_path / "out"
        doc = dh.run("2026-12-23", prev, out, names, load, load_minute, NOW, FLOW)
        assert doc["pool"] == 1 and doc["D"][0]["name"] == "股1" and doc["loaded"] == 4
        assert doc["D"][0]["flow1"] == 1e6 and doc["D"][0]["flow3"] == -2e6  # 资金流向记进名单
        ledger = pd.read_csv(out / "dh_ledger.csv", dtype=str)
        assert ledger[["date", "kind", "rank", "code"]].values.tolist() == [
            ["2026-12-23", "D", "1", "sh.600001"]
        ]
        mins = pd.read_json(out / "dh_min_2026-12-23.json", typ="series")
        assert seen == ["sh600001"] and list(mins["minutes"]) == ["sh.600001"]
        # 第二次跑：已发布的不重算、账本不变
        out.rename(prev)
        assert dh.run("2026-12-23", prev, out, names, load, load_minute, NOW, FLOW) is None
        assert (out / "dh_ledger.csv").read_text() == (prev / "dh_ledger.csv").read_text()
        assert (
            not (out / "dh_2026-12-23.json").exists()
            and not (out / "dh_min_2026-12-23.json").exists()
            and not (out / "dh_min_2026-12-23_fill.json").exists()  # 第一次都取到了，没有要补的
        )
        # 第一次有没取到的：第二次只补这几只，写进补缺文件，不动第一次的文件
        first = json.loads((prev / "dh_min_2026-12-23.json").read_text())
        first["missing"] = ["sh.600009"]
        (prev / "dh_min_2026-12-23.json").write_text(json.dumps(first))
        seen.clear()
        dh.run("2026-12-23", prev, tmp_path / "out2", names, load, load_minute, NOW, FLOW)
        fill = json.loads((tmp_path / "out2" / "dh_min_2026-12-23_fill.json").read_text())
        assert seen == ["sh600009"] and list(fill["minutes"]) == ["sh.600009"]
        assert not (tmp_path / "out2" / "dh_min_2026-12-23.json").exists()
    finally:
        dh.lists = orig


def test_run_refuses_when_the_day_is_missing_or_too_few_loaded(tmp_path):
    names = {f"sh60000{i}": "" for i in range(1, 5)}
    stale = lambda item, day: _frame("sh.600001", _days(330)[:-1], [10.0] * 329)  # noqa: E731
    with pytest.raises(RuntimeError, match="没有 2026-12-23"):
        dh.run("2026-12-23", tmp_path / "p", tmp_path / "o", names, stale, lambda s: None, NOW)
    with pytest.raises(RuntimeError, match="只取到"):
        dh.run(
            "2026-12-23",
            tmp_path / "p",
            tmp_path / "o2",
            names,
            lambda item, day: None,
            lambda s: None,
            NOW,
        )


def test_cross_midnight_catchup_archives_daily_and_latest_without_fetching_stale_minutes(tmp_path):
    names = {f"sh60000{i}": f"股{i}" for i in range(1, 5)}
    frames = {
        "sh600001": _broken("sh.600001"),
        **{f"sh60000{i}": _frame(f"sh.60000{i}", _days(330), [10.0] * 330) for i in (2, 3, 4)},
    }
    load = lambda item, day: frames[item[0]]  # noqa: E731
    minute_called = []
    # 模拟 GitHub Actions cron 漂移到次日凌晨 02:07 补跑前一日收盘名单
    next_morning = datetime(2026, 12, 24, 2, 7, tzinfo=ZoneInfo("Asia/Shanghai"))
    orig = dh.lists
    try:
        dh.lists = lambda sigs: (sigs, [])
        out = tmp_path / "out"
        doc = dh.run(
            "2026-12-23",
            tmp_path / "prev",
            out,
            names,
            load,
            lambda s: minute_called.append(s),
            next_morning,
            FLOW,
        )
        assert doc is not None and doc["date"] == "2026-12-23"
        assert (out / "dh_2026-12-23.json").is_file()
        assert (out / "dh_latest.json").is_file()
        assert json.loads((out / "dh_latest.json").read_text(encoding="utf-8"))["date"] == "2026-12-23"
        assert minute_called == []
        assert not (out / "dh_min_2026-12-23.json").exists()
    finally:
        dh.lists = orig

