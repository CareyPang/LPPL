from research.data import seat_watch as sw

WATCH = {"甲": ["甲证券一部", "甲证券二部"], "乙": ["乙证券"]}


def _payload(asof, seats):
    return {"asof": asof, "seats": [
        {"seat": seat, "alias": alias, "trades": [
            {"code": c, "name": "股" + c, "side": s, "amount": a, "list": kind} for c, s, a, kind in trades
        ]} for seat, alias, trades in seats
    ]}


def test_new_add_sell_and_append_only():
    day1 = _payload("2026-12-01", [("甲证券股份有限公司一部", "甲", [("000001", "in", 100.0, "single")])])
    latest, ledger = sw.build(day1, [], WATCH)
    assert [(e["kind"], e["group"], e["code"]) for e in latest["events"]] == [("new", "甲", "000001")]
    day2 = _payload("2026-12-02", [
        ("甲证券二部", "甲", [("000001", "in", 50.0, "single"), ("000001", "in", 150.0, "multi"),
                          ("000002", "out", 30.0, "single")]),
        ("乙证券", None, [("000001", "in", 5.0, "single"), ("000001", "out", 20.0, "single")]),
        ("丙证券", "丙", [("000001", "in", 9.0, "single")]),
        ("丁证券", None, [("000001", "in", 9.0, "single")]),
    ])
    latest, ledger2 = sw.build(day2, ledger, WATCH)
    got = {(e["group"], e["code"]): e for e in latest["events"]}
    add = got[("甲", "000001")]
    assert (add["kind"], add["buy"], add["last_buy"], add["multi"]) == ("add", 50.0, "2026-12-01", False)
    assert add["with_seats"] == [{"alias": "丙", "amount": 9.0}]
    assert got[("甲", "000002")]["kind"] == "sell" and got[("甲", "000002")]["last_buy"] is None
    assert got[("乙", "000001")]["kind"] == "sell"
    assert ledger2[: len(ledger)] == ledger and len(ledger2) == 4
    # 同一天重跑：更早的日子不动，当天按最新榜单重写，变化不受当天旧行影响
    again, ledger3 = sw.build(day2, ledger2, WATCH)
    assert ledger3 == ledger2 and again["events"] == latest["events"]
    assert sw.build(day1, ledger2, WATCH)[1] == ledger2


def test_group_net_and_co_buyer_lists():
    ledger = [
        dict(date="2026-12-01", group="甲", seat="甲证券一部", code="000001", name="x", list="single", buy="10", sell="0"),
        dict(date="2026-12-01", group="甲", seat="甲证券二部", code="000001", name="x", list="single", buy="0", sell="90"),
    ]
    day = _payload("2026-12-02", [
        ("甲证券一部", "甲", [("000001", "in", 5.0, "single")]),
        ("丙证券", "丙", [("000001", "in", 9.0, "single"), ("000001", "in", 20.0, "multi")]),
    ])
    event = sw.build(day, ledger, WATCH)[0]["events"][0]
    assert event["kind"] == "new" and event["with_seats"] == [{"alias": "丙", "amount": 9.0}]


def test_new_again_after_lookback(tmp_path):
    ledger = [dict(date="2026-10-01", group="乙", seat="乙证券", code="000001", name="x", list="single", buy="9", sell="0")]
    latest, out = sw.build(_payload("2026-12-01", [("乙证券", None, [("000001", "in", 1.0, "multi")])]), ledger, WATCH)
    assert latest["events"][0]["kind"] == "new" and latest["events"][0]["multi"] is True
    sw.write_ledger(tmp_path / "l.csv", out)
    assert sw.load_ledger(tmp_path / "l.csv") == out
