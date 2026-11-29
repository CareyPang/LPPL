import pytest

from research.data import nt_theme

U = [{"code": "512880", "exchange": "SH", "name": "证券", "theme": "证券"},
     {"code": "512800", "exchange": "SH", "name": "银行", "theme": "银行"}]


def run(asof, prev, amounts, error=None, broad=None):
    return nt_theme.update(asof, prev, lambda _: (amounts, error), universe=U, broad_total_yi=broad)


def test_first_day_records_amounts_and_shares_without_history_ratios():
    out = run("2026-11-27", None, {"512880": 30.0, "512800": 10.0}, broad=1300.0)
    assert out["asof"] == "2026-11-27" and out["total_yi"] == 40.0 and out["broad_total_yi"] == 1300.0
    first = out["latest"][0]
    assert first["share"] == pytest.approx(0.75)
    assert first["chg_pct"] is None and first["vs_avg5"] is None


def test_missing_code_is_not_zero_and_blocks_total():
    out = run("2026-11-27", None, {"512880": 30.0}, error="timeout")
    assert out["latest"][1]["amount_yi"] is None
    assert out["total_yi"] is None and out["latest"][0]["share"] is None
    assert out["error"] == "timeout"


def test_ratios_use_previous_day_and_previous_five_days():
    prev = None
    for i, v in enumerate([10, 10, 10, 10, 10, 20]):
        prev = run(f"2026-11-{20 + i}", prev, {"512880": float(v), "512800": 5.0})
    r = prev["latest"][0]
    assert r["chg_pct"] == pytest.approx(1.0)
    assert r["vs_avg5"] == pytest.approx(2.0)
    assert len(prev["rows"]) == 6


def test_same_day_rerun_keeps_published_value_and_failed_day_keeps_old_asof():
    prev = run("2026-11-27", None, {"512880": 30.0, "512800": 10.0})
    again = run("2026-11-27", prev, {"512880": 31.0})
    assert again["latest"][0]["amount_yi"] == 31.0 and again["latest"][1]["amount_yi"] == 10.0
    failed = run("2026-11-30", again, {}, error="down", broad=1200.0)
    assert failed["asof"] == "2026-11-27" and failed["broad_total_yi"] is None
    assert len(failed["rows"]) == 1


def test_keeps_only_the_last_sixty_days():
    prev = {"rows": [{"date": f"2026-{m:02d}-{d:02d}", "amounts": {"512880": 1.0}} for m in (8, 9, 10) for d in range(1, 29)]}
    out = run("2026-11-27", prev, {"512880": 2.0, "512800": 1.0})
    assert len(out["rows"]) == nt_theme.KEEP and out["rows"][-1]["date"] == "2026-11-27"


def test_universe_file_has_one_etf_per_theme():
    items = nt_theme.load_universe()
    assert len({i["theme"] for i in items}) == len(items) >= 10
    assert all(i["exchange"] in {"SH", "SZ"} and len(i["code"]) == 6 for i in items)
