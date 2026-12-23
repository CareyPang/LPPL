from datetime import datetime

import pandas as pd
import pytest

from research.data import event_review as ev
from research.data.leader_capture import CN


def _at(text):
    return datetime.fromisoformat(text).replace(tzinfo=CN)


def _item(i, when, content, codes, title=""):
    return {
        "id": i, "ctime": int(_at(when).timestamp()), "title": title, "content": content,
        "stock_list": [{"StockID": c, "name": "股" + c[-2:]} for c in codes],
    }  # fmt: skip


SINCE, NOON, CLOSE = (
    _at("2026-12-22T15:00:00"),
    _at("2026-12-23T11:36:00"),
    _at("2026-12-23T15:06:00"),
)
ITEMS = [
    _item(
        1,
        "2026-12-23T10:22:00",
        "水产活跃。消息面上，秘鲁延长紧急状态。",
        ["sz002069", "sh600467", "hk00700"],
    ),
    _item(
        2,
        "2026-12-22T18:33:00",
        "财联社12月22日电，收到订单。",
        ["sh688498"],
        "源杰科技：收到约24.6亿元订单",
    ),
    _item(3, "2026-12-22T19:00:00", "x", ["sz000001"], "某公司：终止重大资产重组"),
    _item(4, "2026-12-23T10:30:00", "x", ["sz000002"], "某公司：签署合作协议"),
    _item(5, "2026-12-23T14:10:00", "机器人拉升。消息面上，部委发文。", ["sz000573"]),
    _item(6, "2026-12-23T15:03:00", "x", ["sz002156"], "某公司：中标10亿元项目"),
    _item(7, "2026-12-22T14:00:00", "旧。消息面上，旧。", ["sz000003"]),
    _item(8, "2026-12-23T10:40:00", "消息面上，没有点名股票。", []),
]
QUOTES = {
    "002069": {"pct": 1.94, "limited": False, "touched": False},
    "600467": {"pct": 10.1, "limited": True, "touched": True},
    "000573": {"pct": 9.99, "limited": True, "touched": True},
}


def test_session_only_after_noon_or_close_on_trading_days():
    assert ev.session_of(_at("2026-12-23T11:29:00")) is None
    assert ev.session_of(_at("2026-12-23T11:36:00")) == "noon"
    assert ev.session_of(_at("2026-12-23T13:00:00")) is None
    assert ev.session_of(_at("2026-12-23T15:06:00")) == "close"
    assert ev.session_of(_at("2026-12-26T15:06:00")) is None  # 周六
    assert ev.previous_close("2026-12-21") == _at("2026-12-18T15:00:00")


def test_noon_run_cannot_see_afternoon_news():
    noon = ev.classify(ITEMS, SINCE, NOON)
    assert [e["id"] for e in noon] == ["2", "1"]
    assert [s["code"] for s in noon[1]["stocks"]] == ["002069", "600467"]
    assert noon[1]["catalyst"] == "秘鲁延长紧急状态。" and noon[0]["kind"] == "filing"
    close = ev.classify(ITEMS, SINCE, CLOSE)
    assert [(e["id"], e["kind"], e["pending"]) for e in close] == [
        ("2", "filing", False), ("1", "move", False), ("5", "move", False), ("6", "filing", True),
    ]  # fmt: skip


def test_quotes_reject_other_dates_and_halted_stocks():
    def line(code, price, high, top, stamp, volume="100"):
        f = [""] * 50
        f[2], f[3], f[6], f[30], f[32], f[33], f[47] = code, price, volume, stamp, "10.1", high, top
        return "~".join(f)

    text = ";".join([
        line("600467", "5.01", "5.01", "5.01", "20261223113000"),
        line("002069", "4.80", "5.01", "5.01", "20261223113000"),
        line("000001", "4.80", "5.01", "5.01", "20261222150000"),
        line("603711", "9.00", "9.00", "9.90", "20261223113000", "0"),
    ])  # fmt: skip
    got = ev.parse_quotes(text, "2026-12-23")
    assert set(got) == {"600467", "002069"}
    assert got["600467"]["limited"] and got["002069"] == {
        "pct": 10.1,
        "limited": False,
        "touched": True,
    }


def _ledger(session, now, old=None, quotes=QUOTES, day="2026-12-23", items=ITEMS, since=SINCE):
    old = ev.read_ledger(None) if old is None else old
    return ev.update_ledger(
        old, ev.classify(items, since, now), quotes, {"600467": "10:21:59"}, day, session, "t"
    )


def test_ledger_appends_and_keeps_missing_apart_from_zero():
    noon = _ledger("noon", NOON)
    row = noon.set_index("code")
    assert row.loc["600467", ["pct", "limited", "seal_time"]].tolist() == ["10.10", "1", "10:21:59"]
    assert row.loc["688498", ["pct", "limited", "touched"]].tolist() == [
        "",
        "",
        "",
    ]  # 没取到行情不写 0
    close = _ledger("close", CLOSE, noon)
    assert ev.lost(noon, close) == []
    assert close.iloc[: len(noon)].equals(noon)
    pending = close[close.kind == "pending"]
    assert pending.code.tolist() == ["002156"] and pending.pct.tolist() == [""]
    assert len(_ledger("close", CLOSE, close)) == len(close)  # 重跑不重复


def test_next_day_is_filled_only_at_the_next_close_and_never_rewritten():
    first = _ledger("close", CLOSE)
    nxt = {
        "002156": {"pct": 10.0, "limited": True, "touched": True},
        "600467": {"pct": -3.2, "limited": False, "touched": False},
    }
    noon = ev.update_ledger(first, [], nxt, {}, "2026-12-24", "noon", "t")
    assert (noon.next_date == "").all()
    done = ev.update_ledger(first, [], nxt, {}, "2026-12-24", "close", "t").set_index("code")
    assert done.loc["002156", ev.FILLED].tolist() == ["2026-12-24", "10.00", "1"]
    assert done.loc["600467", ev.FILLED].tolist() == ["2026-12-24", "-3.20", "0"]
    assert done.loc["002069", "next_date"] == ""  # 次日没有行情，留空
    done = done.reset_index()[ev.COLUMNS]
    assert ev.lost(first, done) == []
    again = ev.update_ledger(
        done,
        [],
        {"600467": {"pct": 5.0, "limited": False, "touched": False}},
        {},
        "2026-12-24",
        "close",
        "t",
    )
    assert again.set_index("code").loc["600467", "next_pct"] == "-3.20"
    tampered = done.copy()
    tampered.loc[tampered.code == "600467", ["pct", "next_limited"]] = ["9.00", "1"]
    assert len(ev.lost(done, tampered)) == 2
    assert ev.lost(done, done.iloc[1:])[0].startswith("缺少")


def test_payload_separates_today_pending_and_history():
    first = _ledger("close", CLOSE)
    ledger = ev.update_ledger(
        first,
        [],
        {"600467": {"pct": 10.0, "limited": True, "touched": True}},
        {},
        "2026-12-24",
        "close",
        "t",
    )
    payload = ev.build(ledger, [], "2026-12-24", "close", "2026-12-24T15:06:00+08:00")
    assert payload["events"] == [] and payload["pending"] == []
    day = payload["history"][0]
    assert day["date"] == "2026-12-23" and day["session"] == "close"
    assert payload["tally"] == {
        "days": 1,
        "stocks": 3,
        "limited": 2,
        "next_done": 1,
        "next_limited": 1,
    }
    today = ev.build(first, ev.classify(ITEMS, SINCE, CLOSE), "2026-12-23", "close", "t")
    assert [e["id"] for e in today["pending"]] == ["6"] and len(today["events"]) == 3
    assert today["events"][0]["catalyst"] == "部委发文。"
    assert today["pending"][0]["stocks"][0]["pct"] is None


class _Http:
    def __init__(self, stamp):
        self.stamp = stamp

    def get(self, url, timeout):
        f = [""] * 50
        f[2], f[30] = "000001", self.stamp
        body = "v_sh000001=" + "~".join(f) + ";"
        return type(
            "R", (), {"content": body.encode("gbk"), "raise_for_status": lambda self: None}
        )()


def test_stale_quote_source_is_refused_but_no_quotes_is_fine():
    with pytest.raises(RuntimeError):
        ev.fetch_quotes(["600467"], "2026-12-23", _Http("20261222150000"))
    assert ev.fetch_quotes(["600467"], "2026-12-23", _Http("20261223113000")) == {}
    assert ev.fetch_quotes([], "2026-12-23", _Http("20261223113000")) == {}
    with pytest.raises(RuntimeError):
        ev.fetch_quotes(["600467", "002069", "000573"], "2026-12-23", _Http("20261223113000"))


def test_skipped_day_is_not_backfilled_as_next_day():
    first = _ledger("close", CLOSE)
    quotes = {"600467": {"pct": 5.0, "limited": False, "touched": False}}
    late = ev.update_ledger(first, [], quotes, {}, "2026-12-25", "close", "t")
    assert (late.next_date == "").all()


def test_run_only_in_its_window_and_keeps_catalyst_in_history(monkeypatch, tmp_path):
    monkeypatch.setattr(ev, "fetch_news", lambda *a, **k: ITEMS)
    monkeypatch.setattr(ev, "fetch_quotes", lambda *a, **k: QUOTES)
    monkeypatch.setattr(ev, "seal_times", lambda day: {})
    assert ev.run(None, tmp_path, _at("2026-12-23T14:00:00")) is None
    assert not list(tmp_path.iterdir())
    payload = ev.run(None, tmp_path, NOON)
    assert payload["session"] == "noon" and len(pd.read_csv(tmp_path / ev.LEDGER)) == 3
    monkeypatch.setattr(ev, "fetch_news", lambda *a, **k: [])
    nxt = ev.run(tmp_path / ev.LEDGER, tmp_path / "b", _at("2026-12-24T15:06:00"))
    assert nxt["history"][0]["events"][0]["catalyst"] == "秘鲁延长紧急状态。"
