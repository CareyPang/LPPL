from datetime import date, timedelta

from research.data import turning_signals as ts


def series(values):
    start = date(2025, 1, 1)
    return [((start + timedelta(days=i)).isoformat(), float(v)) for i, v in enumerate(values)]


def test_dollar_needs_both_parts():
    falling = series([100] * 200 + [110] * 30 + [95] * 30)
    assert ts.eval_dollar(falling, 4.2, 4.1)["status"] == "met"
    assert ts.eval_dollar(falling, 5.0, 4.1)["status"] == "partial"
    rising = series(range(100, 360))
    assert ts.eval_dollar(rising, 5.0, 4.1)["status"] == "not_met"
    assert ts.eval_dollar(rising[:50], 4.2, 4.1)["status"] == "unknown"
    assert ts.eval_dollar(falling, None, 4.1)["status"] == "unknown"


def test_cny_requires_three_narrowing_months():
    base = [7.0] * 250
    narrowing = base + [6.5] * 15 + [6.55] * 21 + [6.6] * 21 + [6.65] * 21
    assert ts.eval_cny(series(narrowing))["status"] == "met"
    widening = base + [6.9] * 15 + [6.8] * 21 + [6.7] * 21 + [6.6] * 21
    assert ts.eval_cny(series(widening))["status"] == "not_met"
    mixed = base + [6.5] * 15 + [6.6] * 21 + [6.55] * 21 + [6.58] * 21
    assert ts.eval_cny(series(mixed))["status"] == "partial"
    assert ts.eval_cny(series(base))["status"] == "unknown"


def pboc_rows(assets, gov):
    return [(f"{2025 + i // 12}-{i % 12 + 1:02d}", float(a), float(g)) for i, (a, g) in enumerate(zip(assets, gov, strict=True))]


def test_pboc_expansion():
    flat = [100.0] * 13
    assert ts.eval_pboc(pboc_rows(flat + [101, 103, 106], [10] * 13 + [11, 12, 13]))["status"] == "met"
    assert ts.eval_pboc(pboc_rows(flat + [101, 100, 106], [10] * 13 + [11, 12, 13]))["status"] == "partial"
    assert ts.eval_pboc(pboc_rows(flat + [100, 100, 100], [10] * 16))["status"] == "not_met"
    assert ts.eval_pboc(pboc_rows(flat, [10] * 13))["status"] == "unknown"


def test_credit_local_versus_spread():
    n = 260
    flat = series([100] * n)
    down = series([100] * (n - 5) + [90] * 5)
    calm = {k: flat for k in ("hyg", "lqd", "ief", "bkln", "bizd")}
    assert ts.eval_credit(calm)["status"] == "calm"
    assert ts.eval_credit({**calm, "hyg": down})["status"] == "local"
    assert ts.eval_credit({**calm, "lqd": down})["status"] == "local"
    assert ts.eval_credit({**calm, "lqd": down, "bkln": down})["status"] == "spread"
    assert ts.eval_credit({**calm, "bizd": flat[:10]})["status"] == "unknown"


def test_parse_pboc_and_yahoo():
    text = 'data:[["2026.10","1","2","3","4","5","22700.5","7","8",null,null,"11","513800.2","13"],["2026.9","1","2","3","4","5",null,"7","8",null,null,"11","500000","13"]]'
    assert ts.parse_pboc(text) == [("2026-10", 513800.2, 22700.5)]
    payload = {"chart": {"result": [{"timestamp": [1765238400, 1765324800], "indicators": {"quote": [{"close": [1.0, None]}]}}]}}
    assert ts.parse_yahoo(payload) == [("2025-12-09", 1.0)]


class FailingSession:
    def get(self, *args, **kwargs):
        raise OSError("offline")


def previous(status, label, key="dollar"):
    return {"signals": [{"key": key, "title": "t", "status": status, "status_label": label, "asof": "2026-12-01", "metrics": [], "parts": []}]}


def test_missing_data_keeps_previous_state_without_alert():
    out = ts.build({}, previous("partial", "部分符合"), session=FailingSession())
    dollar = next(s for s in out["signals"] if s["key"] == "dollar")
    assert dollar["status"] == "partial" and dollar["stale"] is True
    assert out["changes"] == []
    assert out["tested"] is False and out["evidence"] == "descriptive"
    assert ts.send_alert(out) is False


def test_change_only_on_edge(monkeypatch):
    falling = series([100] * 200 + [110] * 30 + [95] * 30)
    monkeypatch.setattr(ts, "_yahoo", lambda session, symbol: falling if symbol == "DX-Y.NYB" else [])
    monkeypatch.setattr(ts, "_pboc", lambda session: [])
    macro = {"sources": {"treasury": {"ok": True}, "nyfed": {"ok": True}}, "treasury": {"latest": {"curve": {"2 Yr": 4.2}}}, "rates": {"effr": {"latest": {"rate": 4.1}}}}
    first = ts.build(macro, previous("not_met", "未出现"))
    assert [(c["key"], c["from"], c["to"]) for c in first["changes"]] == [("dollar", "未出现", "符合")]
    assert "未出现 → 符合" in ts.alert_body(first)
    assert ts.build(macro, first)["changes"] == []
    assert ts.build(macro, None)["changes"] == []
    monkeypatch.setattr(ts, "_macro_rates", lambda macro: (5.0, 4.1))
    left = ts.build(macro, first)
    assert [(c["from"], c["to"]) for c in left["changes"]] == [("符合", "部分符合")]
    entered = ts.build(macro, previous("not_met", "未出现"))
    assert [(c["from"], c["to"]) for c in entered["changes"]] == [("未出现", "部分符合")]
    assert ts.build(macro, entered)["changes"] == []
    monkeypatch.setattr(ts, "_yahoo", lambda session, symbol: series([100] * 260) if symbol == "DX-Y.NYB" else [])
    gone = ts.build(macro, entered)
    assert next(s for s in gone["signals"] if s["key"] == "dollar")["status"] == "not_met"
    assert gone["changes"] == []


def test_stale_official_rates_do_not_move_the_dollar_signal(monkeypatch):
    falling = series([100] * 200 + [110] * 30 + [95] * 30)
    monkeypatch.setattr(ts, "_yahoo", lambda session, symbol: falling if symbol == "DX-Y.NYB" else [])
    monkeypatch.setattr(ts, "_pboc", lambda session: [])
    macro = {
        "sources": {"treasury": {"ok": True}, "nyfed": {"ok": False, "stale": True}},
        "treasury": {"latest": {"curve": {"2 Yr": 4.2}}},
        "rates": {"effr": {"latest": {"rate": 4.1}}},
    }
    out = ts.build(macro, previous("not_met", "未出现"))
    dollar = next(s for s in out["signals"] if s["key"] == "dollar")
    assert dollar["status"] == "not_met" and dollar["stale"] is True and out["changes"] == []


def test_records_are_judged_on_their_own_day():
    rolled = [80.0] + [100.0] * 245 + [90.0] * 5
    assert ts._record(rolled[1:], 10, -1) is True
    assert ts._record(rolled[:-4] + [95.0] * 4, 10, -1) is False
    assert ts.eval_dollar(series([100] * 259 + [99]), 4.07, 3.82)["parts"][1]["ok"] is True
