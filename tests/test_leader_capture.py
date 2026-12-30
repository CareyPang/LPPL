"""Offline coverage of time boundaries, source validation and append-only capture."""

import json
from datetime import datetime

import pytest

from research.data import leader_capture as cap
from research.data import leader_radar

DAY = "2026-12-18"


def at(time, day=DAY):
    return datetime.fromisoformat(f"{day}T{time}+08:00")


def frame(time, day=DAY):
    return {"asof": day, "captured_at": at(time, day).isoformat()}


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf8")


def test_calendar_and_session_guard():
    assert cap._window(at("09:38")) == "morning"
    assert cap._window(at("14:56")) == "afternoon"
    assert cap._window(at("15:12")) == "close"
    assert cap._window(at("17:30")) == "close"
    assert cap._window(at("23:00")) == "close"
    for t in ("09:30", "11:42", "13:00", "23:56"):
        assert cap._window(at(t)) is None
    assert cap._window(at("09:38", "2026-12-19")) is None
    assert cap._window(at("09:38", "2027-01-01")) is None


def test_previous_frame_rejects_same_minute_future_and_duplicate_close(tmp_path):
    path = tmp_path / cap.LATEST
    save(path, {"schema": 1, "asof": DAY, "frames": [frame("09:48"), frame("09:38")]})
    assert cap._previous(path, DAY, at("09:48:59")) is None
    assert cap._previous(path, DAY, at("09:40")) is None
    assert cap._previous(path, DAY, at("15:12")) == [frame("09:38"), frame("09:48")]
    assert cap._previous(path, "2026-12-21", at("09:38", "2026-12-21")) == []
    assert cap._previous(path, "2026-12-17", at("09:38", "2026-12-17")) is None
    # 已有当日收盘帧后，晚间延迟触发不再重复追加收盘帧
    save(path, {"schema": 1, "asof": DAY, "frames": [frame("09:38"), frame("15:12")]})
    assert cap._previous(path, DAY, at("18:30")) is None


def test_late_archives_and_unavailable_prior_days_never_enter_history(tmp_path):
    for date, generated in [
        ("2026-12-15", "2026-12-17T10:30:00+08:00"),
        ("2026-12-16", "2026-12-18T10:30:00+08:00"),
        ("2026-12-17", "2026-12-17T10:30:00"),
        (DAY, "2026-12-18T01:00:00+08:00"),
    ]:
        save(
            tmp_path / f"{date}.json",
            {
                "asof": date,
                "generated_at": generated,
                "limit_pools": {"zt": 13, "date": date},
                "sources": {"limit_pools": {"ok": True}},
            },
        )
    assert cap._history(tmp_path, DAY, at("09:38")) == []
    yesterday = tmp_path / "2026-12-17.json"
    valid = json.loads(yesterday.read_bytes())
    valid["generated_at"] = "2026-12-18T09:05:00+08:00"
    save(yesterday, valid)
    assert cap._history(tmp_path, DAY, at("09:38")) == [valid]


def test_duplicated_or_mistimed_source_pool_blocked(monkeypatch):
    rows = [{"c": "600001"}, {"c": "600002"}]
    data = {"pool": rows, "tc": 2, "qdate": 20261218}
    monkeypatch.setattr(cap.market.EMClient, "get_json", lambda *a, **kw: {"data": data})
    client = cap._DatedPools()
    with pytest.raises(ValueError, match="wrong session"):
        client.get_json("test", {"date": "20261217"})
    assert client.get_json("test", {"date": "20261218"})["data"] == data
    rows[0] = rows[1]
    with pytest.raises(ValueError, match="duplicate"):
        client.get_json("test", {"date": "20261218"})


def test_flow_coverage_alignment_units_and_missing_fields():
    base = {"amount": "1234", "netamount": "102", "inamount": "502", "outamount": "400"}
    rows = [{**base, "symbol": f"sh{i}"} for i in range(600000, 604000) if not 602000 <= i < 603000]
    rows.extend({**base, "symbol": f"sz{i:06d}"} for i in range(1700))
    rows.extend({**base, "symbol": name} for name in ["sh510300", "sz200001", "bj920000"])
    pools = {
        "zt_rows": [{"code": str(i), "amount": 1234} for i in range(600000, 600003)],
        "dt_rows": [],
        "zb_rows": [],
    }
    rows[4]["netamount"] = "-"
    flows = cap._parse_flows(rows, pools)
    assert flows["600000"] == {"amount": 1234, "net": 102, "inflow": 502, "outflow": 400}
    assert len(flows) == 4700
    assert flows["600004"]["net"] is None
    for code in ("510300", "200001", "920000"):
        assert code not in flows
    with pytest.raises(ValueError, match="duplicate"):
        cap._parse_flows(rows + rows[:1], pools)
    with pytest.raises(ValueError, match="coverage"):
        cap._parse_flows(rows[:20], pools)
    pools["zt_rows"][0]["amount"] = 987654
    with pytest.raises(ValueError, match="coverage"):
        cap._parse_flows(rows, pools)


def test_capture_keeps_earlier_frames_and_checks_actual_clock(tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "_now", lambda: at("09:48"))
    monkeypatch.setattr(cap, "_collect", lambda day: dict(frame("09:49"), warnings=[]))
    monkeypatch.setattr(leader_radar, "build_frame", lambda **kw: frame("09:49"))
    path = tmp_path / cap.LATEST
    saved = {"schema": 1, "asof": DAY, "frames": [frame("09:38")]}
    save(path, saved)
    assert cap.capture(tmp_path)["frames"] == [frame("09:38"), frame("09:49")]
    assert json.loads(path.read_bytes()) == saved
    monkeypatch.setattr(cap, "_collect", lambda day: frame("10:30"))
    with pytest.raises(ValueError, match="capture crossed"):
        cap.capture(tmp_path)
    monkeypatch.setattr(cap, "_now", lambda: at("14:59"))
    monkeypatch.setattr(cap, "_collect", lambda day: frame("15:00"))
    with pytest.raises(ValueError, match="capture crossed"):
        cap.capture(tmp_path)
    monkeypatch.setattr(cap, "_now", lambda: at("23:58"))
    assert cap.capture(tmp_path) is None


def test_pool_conflict_and_optional_sources(monkeypatch):
    monkeypatch.setattr(cap, "_now", lambda: at("10:08"))
    pool = {"zt_rows": [{"code": "002001", "first_seal": "09:37:00"}], "dt_rows": [], "zb_rows": []}
    monkeypatch.setattr(cap.market, "limit_pools", lambda *a, **k: pool)
    monkeypatch.setattr(cap.market, "_sina_pages", lambda *a, **k: [])
    monkeypatch.setattr(cap.market, "fetch_themes", lambda *a, **k: {})
    inputs = cap._collect(DAY)
    assert inputs["flows"] == {} and inputs["themes"] == {} and len(inputs["warnings"]) == 2
    pool["zt_rows"][0]["first_seal"] = "14:00:00"
    with pytest.raises(ValueError, match="future seal timestamp"):
        cap._collect(DAY)
    pool["zb_rows"] = pool["zt_rows"]
    with pytest.raises(ValueError, match="moved between pools"):
        cap._collect(DAY)
