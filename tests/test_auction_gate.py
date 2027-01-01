from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from research.data import auction_gate as ag

CN = ZoneInfo("Asia/Shanghai")


def test_parse_tencent_and_evaluate_parity() -> None:
    raw = (
        'v_sz002045="51~国光电器~002045~10.36~11.48~10.70~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~20261231093948~-1.12~-9.76~10.73~10.33";\n'
        'v_sz003029="51~吉大正元~003029~31.42~28.56~31.40~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0~20261231093948~2.86~10.01~31.42~29.78";\n'
    )
    quotes = ag.parse_tencent_quotes(raw)
    assert quotes["sz002045"]["open"] == 10.70
    assert quotes["sz003029"]["prev_close"] == 28.56

    pb = {"code": "002045", "name": "国光电器", "rule": "pullback_young", "group_key": "young", "group_label": "早修 #1", "rank": 1}
    ev_pb = ag.evaluate_item(pb, quotes["sz002045"], signal_asof="2026-12-30", regime_blocked=False)
    assert ev_pb["status"] == "reject"
    assert ev_pb["open_pct"] == -6.79

    # -2.44% low-open on pullback_young must NOT emit green 'pass' at 09:25 (falsified on daily OHLCV; awaits 09:40 5m confirmation)
    ev_pb_dip = ag.evaluate_item(
        pb,
        {"open": 11.20, "prev_close": 11.48, "price": 11.55, "pct": 0.61, "time": "20261231092600"},
        signal_asof="2026-12-30",
        regime_blocked=False,
    )
    assert ev_pb_dip["status"] == "watch"
    assert "09:40" in ev_pb_dip["label"]

    r7 = {"code": "003029", "name": "吉大正元", "rule": "accel", "group_key": "l_r7", "group_label": "L-R7 #1", "rank": 1}
    ev_r7 = ag.evaluate_item(r7, quotes["sz003029"], signal_asof="2026-12-30", regime_blocked=False, accel_mode="win")
    assert ev_r7["status"] == "oneword"

    # Same-day quote strictly blocked as waiting
    old_q = {**quotes["sz003029"], "time": "20261230150000"}
    ev_old = ag.evaluate_item(r7, old_q, signal_asof="2026-12-30", regime_blocked=False)
    assert ev_old["status"] == "waiting"


def test_run_snapshot_records_0926_and_backfills_1506_immutably(tmp_path: Path) -> None:
    prev = tmp_path / "published"
    out = tmp_path / "out"
    prev.mkdir()
    (prev / "daily_review_latest.json").write_text(
        json.dumps(
            {
                "asof": "2026-12-30",
                "market_regime": {"phase": "发酵", "block_entry": False},
                "l_r7": {"picks": [{"code": "003029", "name": "吉大正元", "score": 0.42, "streak": 2}]},
                "rules": [],
                "pullback_watch": {
                    "leaderlab_young": {"picks": [{"code": "002045", "name": "国光电器"}]},
                    "dh": {"D": [], "H": []},
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (prev / "lhb_seats_latest.json").write_text(
        json.dumps(
            {
                "asof": "2026-12-30",
                "strategy": {
                    "picks": [{"code": "002439", "name": "启明星辰", "caitian_combo": True}],
                    "hold_green": [],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 1. At 09:26:00 record opening auction
    def morning_quotes(codes: list[str]) -> dict[str, dict]:
        assert set(codes) == {"003029", "002045", "002439"}
        return {
            "sz003029": {"open": 29.80, "prev_close": 28.56, "price": 29.80, "pct": 4.34, "time": "20261231092600"},
            "sz002045": {"open": 10.70, "prev_close": 11.48, "price": 10.70, "pct": -6.79, "time": "20261231092600"},
            "sz002439": {"open": 22.15, "prev_close": 21.30, "price": 22.15, "pct": 3.99, "time": "20261231092600"},
        }

    res_am = ag.run_snapshot(
        prev,
        out,
        now=datetime(2026, 12, 31, 9, 26, tzinfo=CN),
        quote_fetcher=morning_quotes,
        force=True,
    )
    assert res_am is not None
    assert res_am["schema"] == "auction_gate.v1"
    assert res_am["trade_date"] == "2026-12-31"
    by_code = {r["code"]: r for r in res_am["leaders"]}
    assert by_code["003029"]["status"] == "pass"
    assert by_code["003029"]["win_status"] == "pass"
    assert by_code["002045"]["status"] == "reject"
    assert res_am["lhb"][0]["status"] == "pass"

    # Copy outputs to prev to simulate 15:06 second run
    (prev / "auction_gate_latest.json").write_text((out / "auction_gate_latest.json").read_text(encoding="utf-8"), encoding="utf-8")
    (prev / "auction_gate_ledger.csv").write_text((out / "auction_gate_ledger.csv").read_text(encoding="utf-8"), encoding="utf-8")

    # 2. At 15:06 backfill close prices without duplicating rows or altering recorded open_pct
    def close_quotes(codes: list[str]) -> dict[str, dict]:
        return {
            "sz003029": {"open": 29.80, "prev_close": 28.56, "price": 31.42, "pct": 10.01, "time": "20261231150003"},
            "sz002045": {"open": 10.70, "prev_close": 11.48, "price": 10.33, "pct": -10.02, "time": "20261231150003"},
            "sz002439": {"open": 22.15, "prev_close": 21.30, "price": 22.00, "pct": 3.29, "time": "20261231150003"},
        }

    res_pm = ag.run_snapshot(
        prev,
        out,
        now=datetime(2026, 12, 31, 15, 6, tzinfo=CN),
        quote_fetcher=close_quotes,
        force=True,
    )
    assert res_pm is not None
    with (out / "auction_gate_ledger.csv").open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3  # no duplicates!
    r_3029 = next(r for r in rows if r["code"] == "003029")
    assert r_3029["open_pct"] == "4.34"
    assert r_3029["close_pct"] == "10.01"
    assert r_3029["sealed_up"] == "1"
    assert res_pm["forward_stats"]["leaders"]["judged"] == 1
    assert res_pm["forward_stats"]["leaders"]["sealed_up"] == 1
    assert res_pm["forward_stats"]["lhb"]["judged"] == 1


def test_g1_regime_override_blocks_passing_auction(tmp_path: Path) -> None:
    item = {"code": "002439", "name": "启明星辰", "rule": "lhb_pick", "group_key": "lhb_pick", "group_label": "精选", "rank": 1}
    q = {"open": 22.15, "prev_close": 21.30, "price": 22.15, "pct": 3.99, "time": "20261231092600"}
    ev = ag.evaluate_item(item, q, signal_asof="2026-12-30", regime_blocked=True)
    assert ev["status"] == "blocked"
    assert "退潮停手" in ev["label"]


def test_caitian_mode_decoupled_auction_windows() -> None:
    # 1) 彩田 M1/M3 非板吸筹 (如 12-28 启明星辰 +1.15% -> 次日开 -1.9% 通过，高开 +4.8% 判防透支)
    m13 = {"code": "002439", "name": "启明星辰", "rule": "lhb_pick", "group_key": "lhb_pick", "group_label": "★ 彩田合体", "caitian_mode": "caitian_m13", "rank": 1}
    ev_low_ok = ag.evaluate_item(m13, {"open": 17.26, "prev_close": 17.60, "price": 18.20, "pct": 3.41, "time": "20261229092600"}, signal_asof="2026-12-28", regime_blocked=False)
    assert ev_low_ok["status"] == "pass"
    assert "彩田低平开" in ev_low_ok["label"]

    ev_over = ag.evaluate_item(m13, {"open": 18.45, "prev_close": 17.60, "price": 18.00, "pct": 2.27, "time": "20261229092600"}, signal_asof="2026-12-28", regime_blocked=False)
    assert ev_over["status"] == "overheat"

    # 2) 彩田 M2 涨停主升 (如 12-28 天融信涨停 -> 次日开 -0.9% 通过，低开 -3.5% 淘汰)
    m2 = {"code": "002212", "name": "天融信", "rule": "lhb_pick", "group_key": "lhb_pick", "group_label": "★ 彩田单核", "caitian_mode": "caitian_m2", "rank": 1}
    ev_m2_ok = ag.evaluate_item(m2, {"open": 9.24, "prev_close": 9.32, "price": 10.25, "pct": 9.98, "time": "20261229092600"}, signal_asof="2026-12-28", regime_blocked=False)
    assert ev_m2_ok["status"] == "pass"
    assert "彩田主升" in ev_m2_ok["label"]

    ev_m2_rej = ag.evaluate_item(m2, {"open": 8.95, "prev_close": 9.32, "price": 8.80, "pct": -5.58, "time": "20261229092600"}, signal_asof="2026-12-28", regime_blocked=False)
    assert ev_m2_rej["status"] == "reject"

