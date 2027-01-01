from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from research.data.intraday_5m_gate import (
    evaluate_0940_candidate,
    parse_sina_k5,
    parse_tencent_m5,
    run_0940_snapshot,
    summarize_day_5m_bars,
)

CN = ZoneInfo("Asia/Shanghai")


def test_parse_sina_k5_and_summarize_causal_checkpoints():
    raw = (
        '/* jsonp */ var kline=([{"day":"2026-12-30 09:35:00","open":"9.80","high":"10.05",'
        '"low":"9.72","close":"10.02","volume":"1000000","amount":"9920000"},'
        '{"day":"2026-12-30 09:40:00","open":"10.02","high":"10.18",'
        '"low":"9.95","close":"10.15","volume":"1200000","amount":"12120000"},'
        '{"day":"2026-12-30 09:45:00","open":"10.15","high":"10.22",'
        '"low":"10.08","close":"10.20","volume":"800000","amount":"8120000"},'
        '{"day":"2026-12-30 09:50:00","open":"10.21","high":"10.30",'
        '"low":"10.18","close":"10.28","volume":"900000","amount":"9225000"}]);'
    )
    bars = parse_sina_k5(raw, trade_date="2026-12-30")
    assert len(bars) == 4
    summary = summarize_day_5m_bars(bars)
    assert summary is not None
    assert summary["open"] == pytest.approx(9.80)
    assert summary["low1"] == pytest.approx(9.72)
    assert summary["low2"] == pytest.approx(9.95)
    assert summary["rising_low"] is True
    assert summary["vw1"] == pytest.approx(9.92)
    assert summary["vw2"] == pytest.approx((9_920_000 + 12_120_000) / 2_200_000, abs=1e-4)
    # Execution proxy uses ONLY the 09:50 bar's OPEN (10.21), never its close (10.28)
    assert summary["fill_0945"] == pytest.approx(10.21)


def test_parse_tencent_m5_distinguishes_star_shares_from_mainboard_lots():
    payload = {
        "data": {
            "sz002212": {"m5": [["202612300935", "10.00", "10.10", "10.15", "9.95", "5000", {}, "12"]]},
            "sh688017": {"m5": [["202612300935", "50.00", "50.50", "51.00", "49.80", "5000", {}, "8"]]},
        }
    }
    mb = parse_tencent_m5(payload, "sz002212", trade_date="2026-12-30")
    star = parse_tencent_m5(payload, "sh688017", trade_date="2026-12-30")
    assert mb[0]["volume"] == pytest.approx(500_000.0)  # 5000 lots * 100
    assert star[0]["volume"] == pytest.approx(5_000.0)  # STAR market already in shares


def test_evaluate_0940_candidate_pullback_strict5_and_s_ignition():
    m5_pass = {
        "open": 9.80,
        "low1": 9.72,
        "low2": 9.95,
        "c1": 10.02,
        "c2": 10.15,
        "vw1": 9.92,
        "vw2": 10.0182,
        "amt1": 9_920_000.0,
        "amt2": 22_040_000.0,
        "rising_low": True,
        "fill_0945": 10.21,
        "source": "sina",
    }
    young_item = {"code": "002212", "name": "天融信", "track": "pullback_young", "group_label": "路线二·回调早修 #1"}
    ev = evaluate_0940_candidate(young_item, m5_pass, prev_close=10.00, regime_blocked=False)
    assert ev["status_0940"] == "watch_0940"
    assert "strict5" in ev["label_0940"]

    # G1 block must override watch_0940 -> blocked_0940
    ev_blk = evaluate_0940_candidate(young_item, m5_pass, prev_close=10.00, regime_blocked=True)
    assert ev_blk["status_0940"] == "blocked_0940"

    # First-board S candidate with high 10-minute turnover share (22% >= 18%)
    m5_s = {
        "open": 10.15,
        "low1": 10.12,
        "low2": 10.22,
        "c1": 10.24,
        "c2": 10.45,
        "vw1": 10.18,
        "vw2": 10.30,
        "amt1": 25_000_000.0,
        "amt2": 66_000_000.0,
        "rising_low": True,
        "fill_0945": 10.48,
        "source": "sina",
    }
    s_item = {"code": "000881", "name": "中广核技", "track": "first_board_s", "group_label": "首板候选·S5 #1"}
    ev_s = evaluate_0940_candidate(s_item, m5_s, prev_close=10.00, prev_amount=300_000_000.0)
    assert ev_s["status_0940"] == "watch_0940"
    assert "放量点火" in ev_s["label_0940"]


def test_run_0940_snapshot_writes_ledger_and_1505_m5_archive(tmp_path: Path):
    prev_dir = tmp_path / "published"
    out_dir = tmp_path / "out"
    prev_dir.mkdir()
    (prev_dir / "daily_review_latest.json").write_text(
        '{"asof":"2026-12-29","market_regime":{"phase":"修复","block_entry":false},'
        '"pullback_watch":{"leaderlab_young":{"picks":[{"code":"002212","name":"天融信","amount_yi":5.0}]}},'
        '"rules":[{"key":"S5","picks":[{"code":"000881","name":"中广核技","amount":200000000}]}]}',
        encoding="utf-8",
    )

    fake_bars = [
        {"date": "2026-12-30", "time": "09:35", "open": 9.80, "high": 10.05, "low": 9.72, "close": 10.02, "volume": 1e6, "amount": 9.92e6, "source": "sina"},
        {"date": "2026-12-30", "time": "09:40", "open": 10.02, "high": 10.18, "low": 9.95, "close": 10.15, "volume": 1.2e6, "amount": 12.12e6, "source": "sina"},
        {"date": "2026-12-30", "time": "09:50", "open": 10.21, "high": 10.30, "low": 10.18, "close": 10.28, "volume": 9e5, "amount": 9.22e6, "source": "sina"},
        {"date": "2026-12-30", "time": "15:00", "open": 10.45, "high": 10.50, "low": 10.40, "close": 10.48, "volume": 8e5, "amount": 8.36e6, "source": "sina"},
    ]

    def fake_quotes(_codes):
        return {
            "sz002212": {"price": 10.48, "prev_close": 10.00, "open": 9.80, "pct": 4.80, "time": "20261230150500"},
            "sz000881": {"price": 10.48, "prev_close": 10.00, "open": 9.80, "pct": 4.80, "time": "20261230150500"},
        }

    res = run_0940_snapshot(
        prev_dir,
        out_dir,
        now=datetime(2026, 12, 30, 15, 10, tzinfo=CN),
        quote_fetcher=fake_quotes,
        bar_fetcher=lambda _c, _d: fake_bars,
    )
    assert res is not None
    assert res["schema"] == "intraday_5m_gate.v1"
    assert res["archived_stocks"] == 2
    assert (out_dir / "intraday_5m_latest.json").is_file()
    assert (out_dir / "intraday_5m_ledger.csv").is_file()
    assert (out_dir / "m5_archive" / "m5_2026-12-30.csv").is_file()
