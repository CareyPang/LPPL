from research.data import etf_minute as M


def _payload(symbol, days, step=100.0, drop=None):
    data = []
    for date in days:
        rows, total = [], 0.0
        for minute in M.MINUTES + ["1515", "1530"]:
            total += step
            if minute != drop:
                rows.append(f"{minute} 4.1 {int(total)} {total:.2f}")
        data.append({"date": date, "data": rows})
    return {"data": {symbol: {"data": data}}}


UNIVERSE = [{"code": "510300", "exchange": "SH"}, {"code": "159919", "exchange": "SZ"}]


def test_parse_differences_cumulative_amount_and_drops_after_hours_and_incomplete_days():
    assert len(M.MINUTES) == 242 and M.MINUTES[0] == "0930" and M.MINUTES[120] == "1130" and M.MINUTES[121] == "1300"
    out = M.parse(_payload("sh510300", ["20261203", "20261204"]), "sh510300")
    assert list(out) == ["2026-12-03", "2026-12-04"]
    assert out["2026-12-04"] == [100.0] * 242
    assert M.parse(_payload("sh510300", ["20261204"], drop="1000"), "sh510300") == {}


def test_update_sums_etfs_keeps_archive_and_ignores_days_after_asof():
    previous = {"days": {"2026-11-27": [1.0] * 242, "2026-12-03": [9.0] * 242}}
    doc = M.update(UNIVERSE, "2026-12-04", previous, lambda s: _payload(s, ["20261203", "20261204", "20261207"], step=1e8))
    assert list(doc["days"]) == ["2026-11-27", "2026-12-03", "2026-12-04"]
    assert doc["days"]["2026-12-03"] == [2.0] * 242 and doc["days"]["2026-11-27"] == [1.0] * 242
    assert doc["asof"] == "2026-12-04" and doc["error"] is None and doc["n_etfs"] == 2


def test_update_keeps_previous_archive_when_any_etf_fails():
    def fetch(symbol):
        if symbol == "sz159919":
            raise RuntimeError("boom")
        return _payload(symbol, ["20261204"])

    doc = M.update(UNIVERSE, "2026-12-04", {"days": {"2026-12-03": [9.0] * 242}}, fetch)
    assert list(doc["days"]) == ["2026-12-03"] and "159919" in doc["error"]


def test_update_keeps_only_the_latest_days():
    previous = {"days": {f"2026-{m:02d}-{d:02d}": [1.0] * 242 for m in (1, 2, 3) for d in range(1, 29)}}
    doc = M.update([], "2026-12-04", previous)
    assert len(doc["days"]) == M.KEEP and min(doc["days"]) == "2026-01-24"


def test_parse_tolerates_rounding_but_drops_real_decreases():
    payload = _payload("sh510300", ["20261204"])
    rows = payload["data"]["sh510300"]["data"][0]["data"]
    rows[5] = "0935 4.1 600 499.00"
    assert M.parse(payload, "sh510300")["2026-12-04"][5] == 0.0
    rows[5] = "0935 4.1 600 -5000.00"
    assert M.parse(payload, "sh510300") == {}
