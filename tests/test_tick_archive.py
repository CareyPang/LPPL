import math

import pandas as pd
import pytest

from research.data import tick_archive as ta


def _rows(sides, volume=10.0, amount=1000.0):
    return [{"seq": i, "time": "10:00:00", "price": 10.0, "volume": volume,
             "amount": amount, "side": s} for i, s in enumerate(sides)]


@pytest.mark.parametrize(
    ("when", "day", "ok"),
    [
        ("2026-12-15 04:02+00:00", "2026-12-14", False),
        ("2026-12-15 09:14", "2026-12-14", True),
        ("2026-12-15 09:15", "2026-12-14", False),
        ("2026-12-15 15:29", "2026-12-15", False),
        ("2026-12-15 15:30", "2026-12-15", True),
        ("2026-12-15 19:40", "2026-12-14", False),
        ("2026-12-12 17:00", "2026-12-11", True),
    ],
)
def test_archive_window(when, day, ok):
    assert (ta.archive_window(day, pd.Timestamp(when)) is None) == ok


def test_delayed_intraday_archive_does_not_fetch_or_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(ta, "archive_window", lambda day: "盘中")
    monkeypatch.setattr(ta, "csi300", lambda: pytest.fail("must not request the roster"))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert ta.main(["--date", "2026-12-14", "--out", str(tmp_path)]) == 0
    assert "盘中" in summary.read_text(encoding="utf-8")
    assert not (tmp_path / "tick_daily.csv").exists()


def test_symbol_of_routes_exchange_and_rejects_others():
    assert ta.symbol_of("600519") == "sh600519"
    assert ta.symbol_of("sz002025") == "sz002025"
    assert ta.symbol_of("510300") == "sh510300"
    with pytest.raises(ValueError):
        ta.symbol_of("830799")
    with pytest.raises(ValueError):
        ta.symbol_of("12345")


def test_parse_page_reads_records_and_rejects_format_change():
    text = 'v_detail_data_sz002025=[0,"0/09:25:00/62.10/0.00/120/745200/B|1/09:30:03/62.12/0.02/5/31060/S"];'
    rows = ta.parse_page("sz002025", 0, text)
    assert [r["side"] for r in rows] == ["B", "S"]
    assert rows[0]["amount"] == 745200.0
    assert ta.parse_page("sz002025", 3, "") is None
    with pytest.raises(RuntimeError):
        ta.parse_page("sz002025", 1, text)
    with pytest.raises(RuntimeError):
        ta.parse_page("sz002025", 0, 'v_detail_data_sz002025=[0,"0/09:25:00/62.10/0.00/120/745200/X"];')


def test_vpin_is_one_for_one_sided_flow_and_zero_for_alternating():
    assert ta.vpin(_rows("B" * 200)) == pytest.approx(1.0)
    assert ta.vpin(_rows("BS" * 100)) == pytest.approx(0.0, abs=1e-9)
    assert ta.vpin(_rows("M" * 200)) == pytest.approx(0.0, abs=1e-9)
    assert ta.vpin(_rows("B" * 10)) is None


def test_direction_entropy_bounds():
    assert ta.direction_entropy(_rows("B" * 400)) == pytest.approx(0.0)
    cycle = "BBBSBSSS" * 60  # 八种三连片段出现次数接近相等
    assert ta.direction_entropy(_rows(cycle)) == pytest.approx(3.0, abs=0.01)
    assert ta.direction_entropy(_rows("BS" * 20)) is None


def test_summarize_splits_net_amount_by_tick_size():
    rows = (_rows("B", amount=2_000_000.0) + _rows("S", amount=500_000.0)
            + _rows("S", amount=50_000.0) + _rows("M", amount=10_000.0))
    s = ta.summarize("2026-12-03", "002025", rows)
    assert (s["large_net"], s["medium_net"], s["small_net"]) == (2_000_000.0, -500_000.0, -50_000.0)
    assert s["net_amount"] == 1_450_000.0
    assert s["amount"] == 2_560_000.0
    assert s["vpin"] is None and s["entropy_bits"] is None
    assert math.isclose(s["large_net"] + s["medium_net"] + s["small_net"], s["net_amount"])


def test_merge_history_keeps_existing_rows_and_never_overwrites():
    old = pd.DataFrame([dict(ta.summarize("2026-12-02", "002025", _rows("B")), n_ticks=99)])
    fresh = [ta.summarize("2026-12-02", "002025", _rows("S")), ta.summarize("2026-12-03", "002025", _rows("S"))]
    merged = ta.merge_history(old, fresh)
    assert list(merged["date"]) == ["2026-12-02", "2026-12-03"]
    assert merged.loc[0, "n_ticks"] == 99


def test_collect_records_wrong_day_as_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(ta, "fetch_ticks", lambda s, code, page_pause=0.1: ("2026-12-02", _rows("B")))
    monkeypatch.setattr(ta.time, "sleep", lambda _: None)
    result = ta.collect(["002025"], "2026-12-03", tmp_path)
    assert result["collected"] == 0
    assert "2026-12-02" in result["missing"]["002025"]


def test_auction_ticks_count_in_amount_but_not_in_net():
    rows = _rows("BB", amount=2_000_000.0) + _rows("S", amount=3_000_000.0)
    rows[0]["time"] = "09:25:00"
    rows[2]["time"] = "15:00:02"
    s = ta.summarize("2026-12-03", "002025", rows)
    assert s["amount"] == 7_000_000.0
    assert s["neutral_amount"] == 5_000_000.0
    assert s["net_amount"] == s["large_net"] == 2_000_000.0
