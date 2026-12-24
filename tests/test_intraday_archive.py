import pandas as pd

from research.data import intraday_archive as ia

RECORD = {
    "date": "2026-12-25", "plan": "plan_v1",
    "stocks": {
        "sell:000001": {
            "code": "000001", "name": "甲", "list": "L5", "role": "sell", "signal_date": "2026-12-23",
            "decision": {"state": "sell", "by": "sell_late", "time": "14:50", "price": 10.5},
            "events": [{"id": "sell_late", "time": "14:50"}], "open": 10.4, "prev_close": 11.0, "limit_up": 12.1,
        },
        "sell:000002": {
            "code": "000002", "name": "乙", "list": "S5", "role": "sell", "signal_date": "2026-12-23",
            "decision": {"state": "hold", "by": None, "time": None, "price": None},
            "events": [], "open": 11.0, "prev_close": 10.0, "limit_up": 11.0,
        },
        "buy:000003": {"code": "000003", "name": "丙", "list": "EV", "role": "buy", "signal_date": "2026-12-24",
                       "events": [], "problem": "分时没有取到"},
    },
}  # fmt: skip


def test_minute_rows_reject_other_dates_and_cut_after_close():
    payload = {"data": {"sz000001": {"data": {"date": "20261225", "data": ["0930 10.00 5 5000.00", "1501 10.10 9 9000"]}}}}
    assert ia.minute_rows(payload, "sz000001", "2026-12-25") == [["0930", 10.0, 5, 5000.0]]
    assert ia.minute_rows(payload, "sz000001", "2026-12-24") is None


def test_ledger_pairs_sell_day_with_a_triggered_buy_and_never_rewrites():
    previous = pd.DataFrame(
        [
            {"date": "2026-12-24", "role": "buy", "signal_date": "2026-12-23", "code": "000001", "state": "buy", "price": 11.0},
            {"date": "2026-12-24", "role": "buy", "signal_date": "2026-12-23", "code": "000002", "state": "skip", "price": None},
        ]
    ).reindex(columns=ia.COLS)  # fmt: skip
    minutes = {"000001": [["1500", 10.6, 1, 1.0]], "000002": [["1500", 11.0, 1, 1.0]]}
    rows = ia.ledger_rows(RECORD, minutes, previous, "t").set_index("code")
    a, b, c = rows.loc["000001"], rows.loc["000002"], rows.loc["000003"]
    assert a.buy_price == 11.0 and a.exit_price == 10.5 and a.exit_kind == "sell_late"
    assert a.ret_net == round(10.5 / 11 - 1 - ia.COST, 5)
    assert pd.isna(b.buy_price) and pd.isna(b.ret_net) and b.sealed_close == 1  # 前一日没触发买点，不算收益
    assert pd.isna(c.close) and pd.isna(c.state) and c.problem == "分时没有取到"
    both = pd.concat([previous, rows.reset_index()], ignore_index=True)
    assert ia.ledger_rows(RECORD, minutes, both, "t2").empty


def test_main_appends_to_the_ledger_without_touching_existing_bytes(tmp_path, monkeypatch):
    prev = tmp_path / "prev"
    prev.mkdir()
    old = ",".join(ia.COLS) + "\n" + ",".join("1" if c == "sealed_close" else "x" for c in ia.COLS) + "\n"
    (prev / "intraday_ledger.csv").write_text(old, encoding="utf-8")

    class R:
        status_code = 200

        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    class S:
        got = True

        def get(self, url, params=None, timeout=None):
            if "/intraday" in url:
                return R(RECORD)
            sym = params["code"]
            rows = ["0930 10.00 1 1000.00"] if S.got and sym.endswith("000001") else []
            return R({"data": {sym: {"data": {"date": RECORD["date"].replace("-", ""), "data": rows}}}})

    monkeypatch.setattr(ia.requests, "Session", S)
    monkeypatch.setattr(ia.time, "sleep", lambda _: None)
    out = tmp_path / "out"
    assert ia.main(["--date", RECORD["date"], "--previous", str(prev), "--out", str(out)]) == 0
    text = (out / "intraday_ledger.csv").read_text(encoding="utf-8")
    assert text.startswith(old) and len(text) > len(old)
    S.got = False
    out2 = tmp_path / "out2"
    assert ia.main(["--date", RECORD["date"], "--previous", str(prev), "--out", str(out2)]) == 0
    assert not out2.exists()
