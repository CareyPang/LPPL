import pytest

from research.data import cot


def row(day, nl, ns, cl, cs, oi=100):
    return {"report_date_as_yyyy_mm_dd": f"{day}T00:00:00.000", "noncomm_positions_long_all": str(nl),
            "noncomm_positions_short_all": str(ns), "comm_positions_long_all": str(cl),
            "comm_positions_short_all": str(cs), "open_interest_all": str(oi)}


def test_parse_rows_nets_sorts_dedups_and_drops_incomplete():
    rows = [row("2026-11-17", 10, 4, 3, 9), row("2026-11-10", 5, 5, 1, 1), row("2026-11-17", 12, 4, 3, 9),
            {"report_date_as_yyyy_mm_dd": "2026-11-03T00:00:00.000", "noncomm_positions_long_all": "1"}]
    out = cot.parse_rows(rows)
    assert [r["d"] for r in out] == ["2026-11-10", "2026-11-17"]
    assert out[-1]["spec_net"] == 8 and out[-1]["comm_net"] == -6


def test_cot_index_needs_full_window_and_a_range():
    assert cot.cot_index([1, 2, 3], 4) is None
    assert cot.cot_index([5, 5, 5], 3) is None
    assert cot.cot_index([0, 10, 5], 3) == pytest.approx(50.0)
    assert cot.cot_index([3, 0, 10, 10], 3) == pytest.approx(100.0)


def test_weekly_change_only_between_consecutive_reports():
    m = cot.MARKETS[0]
    s = cot.summarize(m, [{"d": "2026-11-10", "spec_net": 5, "comm_net": 0, "oi": 1},
                          {"d": "2026-11-17", "spec_net": 8, "comm_net": 0, "oi": 1}])
    assert s["spec_chg"] == 3 and s["spec_index"]["26"] is None
    gap = cot.summarize(m, [{"d": "2026-10-27", "spec_net": 5, "comm_net": 0, "oi": 1},
                            {"d": "2026-11-17", "spec_net": 8, "comm_net": 0, "oi": 1}])
    assert gap["spec_chg"] is None


def test_fetch_queries_each_market_and_fails_on_empty():
    calls = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    class Session:
        def __init__(self, empty=None):
            self.empty = empty

        def get(self, url, params=None, timeout=None):
            calls.append(params["$where"])
            if self.empty and self.empty in params["$where"]:
                return Response([])
            return Response([row("2026-11-10", 5, 5, 1, 1), row("2026-11-17", 10, 4, 3, 9)])

    out = cot.fetch(Session(), "2026-11-29")
    assert out["asof"] == "2026-11-17" and len(out["markets"]) == len(cot.MARKETS) == 5
    assert all(m["code"] in w for m, w in zip(cot.MARKETS, calls, strict=True))
    with pytest.raises(ValueError):
        cot.fetch(Session(empty="098662"), "2026-11-29")
