from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from research.data import paper_account as pa


def test_classify_regime_budget_four_states():
    halted = pa.classify_regime_budget(regime_blocked=True, breadth=0.25)
    assert halted["state"] == "halted"
    assert halted["max_exposure"] == 0.0
    assert halted["mult"] == 0.0

    bomb_halt = pa.classify_regime_budget(regime_blocked=False, bomb_rate=0.42, breadth=0.55)
    assert bomb_halt["state"] == "halted"
    assert bomb_halt["max_exposure"] == 0.0

    climax = pa.classify_regime_budget(regime_blocked=False, breadth=0.85, amount_yuan=1.3e12)
    assert climax["state"] == "climax_cap"
    assert climax["max_exposure"] == pytest.approx(0.40)
    assert climax["mult"] == pytest.approx(0.80)

    cautious = pa.classify_regime_budget(regime_blocked=False, breadth=0.50, amount_yuan=7.2e11)
    assert cautious["state"] == "cautious_cap"
    assert cautious["max_exposure"] == pytest.approx(0.50)
    assert cautious["mult"] == pytest.approx(0.75)

    normal = pa.classify_regime_budget(regime_blocked=False, breadth=0.58, amount_yuan=1.15e12)
    assert normal["state"] == "normal_active"
    assert normal["max_exposure"] == pytest.approx(0.80)
    assert normal["mult"] == pytest.approx(1.00)


def test_compute_position_plan_atr_inverse_and_drawdown_breaker():
    rb = {"state": "normal_active", "label": "常态活跃档", "max_exposure": 0.80, "mult": 1.0}
    plan_std = pa.compute_position_plan(
        equity=1_000_000.0,
        cash=1_000_000.0,
        current_invested=0.0,
        current_dd_pct=0.0,
        n_open_positions=0,
        tier="S",
        ref_price=15.0,
        atr14_pct=0.045,
        regime_budget=rb,
    )
    assert plan_std["allowed"] is True
    assert plan_std["est_qty"] % 100 == 0
    assert 23.5 <= plan_std["target_weight_pct"] <= 25.1

    # High ATR (10%) compresses notional below 16%
    plan_vol = pa.compute_position_plan(
        equity=1_000_000.0,
        cash=1_000_000.0,
        current_invested=0.0,
        current_dd_pct=0.0,
        n_open_positions=0,
        tier="S",
        ref_price=15.0,
        atr14_pct=0.10,
        regime_budget=rb,
    )
    assert plan_vol["allowed"] is True
    assert plan_vol["target_weight_pct"] < 16.0

    # Drawdown <= -8% halves new position
    plan_dd = pa.compute_position_plan(
        equity=910_000.0,
        cash=910_000.0,
        current_invested=0.0,
        current_dd_pct=-9.0,
        n_open_positions=0,
        tier="S",
        ref_price=15.0,
        atr14_pct=0.045,
        regime_budget=rb,
    )
    assert plan_dd["dd_mult"] == pytest.approx(0.50)
    assert plan_dd["target_weight_pct"] <= 12.6


def test_full_lifecycle_stage_auction_t1_lock_and_close_exit(tmp_path: Path):
    base = {
        "schema": pa.SCHEMA,
        "asof": "2027-01-04",
        "init_capital": 1_000_000.0,
        "cash": 1_000_000.0,
        "hs300_base_px": 4000.0,
        "open_positions": [],
        "staged_orders": [],
        "watch_queue": [],
        "closed_trades": [],
        "skipped_recent": [],
        "nav_series": [
            {
                "date": "2027-01-04",
                "mode": "live_forward",
                "equity": 1_000_000.0,
                "cash": 1_000_000.0,
                "pos_val": 0.0,
                "exposure_pct": 0.0,
                "n_pos": 0,
                "nav": 1.0,
                "dd_pct": 0.0,
                "hs300_nav": 1.0,
            }
        ],
    }
    dr = {
        "asof": "2027-01-04",
        "market_regime": {"phase": "修复", "block_entry": False, "breadth": 0.62, "bomb_rate": 0.18},
        "market": {"amount": 1.2e12},
        "l_r7": {
            "lr9_picks": [
                {
                    "code": "002268",
                    "name": "电科网安",
                    "close": 18.00,
                    "streak": 2,
                    "utility_score": 0.032,
                    "utility_high": True,
                    "amplitude_pct": 7.2,
                    "reason": "网络安全+密码",
                },
                {
                    "code": "600111",
                    "name": "北方稀土",
                    "close": 20.00,
                    "streak": 2,
                    "utility_score": 0.025,
                    "utility_high": False,
                    "amplitude_pct": 6.5,
                    "reason": "稀土永磁",
                },
            ]
        },
        "rules": [
            {
                "key": "S5",
                "picks": [
                    {"code": "002474", "name": "榕基软件", "score": 0.15, "vetoed": False},
                    {"code": "603080", "name": "新疆火炬", "score": 0.14, "vetoed": False},
                ],
            }
        ],
    }
    lhb = {
        "asof": "2027-01-04",
        "strategy": {
            "picks": [],
            "escape_red": [{"code": "002474", "reason": "拉萨散户接盘"}],
            "caution_orange": [],
        },
    }
    staged = pa.stage_from_published(base, dr, lhb, {})
    assert len(staged["staged_orders"]) == 2
    watch_codes = [w["code"] for w in staged["watch_queue"]]
    assert "603080" in watch_codes
    assert "002474" not in watch_codes  # Cross-vetoed by LHB red escape!

    # Day T+1 (2027-01-05) 09:26 morning auction:
    # 002268 opens +3.0% (18.54, inside [+2%, +6.5%)) -> FILLED!
    # 600111 opens +10.0% one-word limit-up (22.00) -> SKIPPED (no fake fill)!
    q_am = {
        "sz002268": {"open": 18.54, "prev_close": 18.00, "high": 18.80, "price": 18.70, "time": "20270105092600"},
        "sh600111": {"open": 22.00, "prev_close": 20.00, "high": 22.00, "price": 22.00, "time": "20270105092600"},
        "sh000300": {"open": 4010.0, "prev_close": 4000.0, "high": 4020.0, "price": 4015.0, "time": "20270105092600"},
    }
    after_am, ch_am = pa.execute_morning_auction(staged, q_am, "2027-01-05", "2027-01-05T09:26:05+08:00")
    assert ch_am is True
    assert len(after_am["open_positions"]) == 1
    assert after_am["open_positions"][0]["code"] == "002268"
    assert len(after_am["skipped_recent"]) == 1
    assert "一字" in after_am["skipped_recent"][0]["skip_reason"]

    # Day T+1 (2027-01-05) 15:06 close: 002268 closes +4% (not sealed), but T+1 lock MUST prevent same-day sale!
    q_close1 = {
        "sz002268": {"open": 18.54, "prev_close": 18.00, "high": 19.20, "price": 18.72, "time": "20270105150600"},
        "sh000300": {"open": 4010.0, "prev_close": 4000.0, "high": 4040.0, "price": 4030.0, "time": "20270105150600"},
    }
    after_c1, ch_c1 = pa.mark_and_settle_close(
        after_am, q_close1, "2027-01-05", is_after_close=True, recorded_at="2027-01-05T15:06:00+08:00"
    )
    assert ch_c1 is True
    assert len(after_c1["open_positions"]) == 1  # Still held due to A-share T+1 lock!
    assert len(after_c1["closed_trades"]) == 0

    # Day T+2 (2027-01-06) 15:06 close: 002268 closes at 19.80 (+5.77%, not sealed) -> X2 exits at close!
    q_close2 = {
        "sz002268": {"open": 18.90, "prev_close": 18.72, "high": 20.10, "price": 19.80, "time": "20270106150600"},
        "sh000300": {"open": 4030.0, "prev_close": 4030.0, "high": 4050.0, "price": 4040.0, "time": "20270106150600"},
    }
    after_c2, ch_c2 = pa.mark_and_settle_close(
        after_c1, q_close2, "2027-01-06", is_after_close=True, recorded_at="2027-01-06T15:06:00+08:00"
    )
    assert ch_c2 is True
    assert len(after_c2["open_positions"]) == 0
    assert len(after_c2["closed_trades"]) == 1
    tr = after_c2["closed_trades"][0]
    assert tr["mode"] == "live_forward"
    assert tr["pnl_yuan"] > 0
    assert after_c2["summary"]["equity"] > 1_000_000.0

    # Verify bootstrap via run_paper_account
    prev_dir = tmp_path / "prev"
    out_dir = tmp_path / "out"
    prev_dir.mkdir()
    seed_file = Path(__file__).resolve().parents[1] / "data" / "market" / "paper_account_seed.json"
    res = pa.run_paper_account(
        prev_dir,
        out_dir,
        seed_path=seed_file,
        now=datetime.fromisoformat("2027-01-01T12:00:00+08:00"),
    )
    assert res is not None
    assert (out_dir / "paper_account_latest.json").is_file()
    assert (out_dir / "paper_account_ledger.csv").is_file()
    assert (out_dir / "paper_account_nav.csv").is_file()
    loaded = json.loads((out_dir / "paper_account_latest.json").read_text(encoding="utf-8"))
    assert loaded["summary"]["n_trades"] == 26
    assert loaded["summary"]["avg_buy_slip_bps"] > 20.0
    assert loaded["summary"]["avg_sell_slip_bps"] > 20.0


def test_orderbook_sweep_protection_limit_participation_cap_and_limit_down_lock():
    # 1. L1 5-level ask sweep walks levels up to protection limit
    asks = [[10.40, 20], [10.42, 30], [10.45, 50], [10.65, 100]]
    sw = pa.sweep_order_book("buy", asks, desired_shares=8000, limit_px=10.50)
    assert sw["swept_shares"] == 8000
    assert sw["levels_used"] == 3
    # (2000*10.40 + 3000*10.42 + 3000*10.45) / 8000 = 10.42625
    assert sw["vwap"] == pytest.approx(10.4263, abs=1e-3)

    # 2. 09:31 continuous open jumping above protection limit -> MISSED (no hindsight fake fill!)
    miss_res = pa.simulate_buy_execution(
        track="L-R9_Clean",
        open_px=10.40,
        pre_px=10.00,
        up_px=11.00,
        desired_yuan=200_000.0,
        m1_0931={"open": 10.75, "high": 11.00, "low": 10.72, "close": 11.00, "amount_yuan": 1.5e7},
    )
    assert miss_res["filled"] is False
    assert "保护限价" in miss_res["reason"]

    # 3. Dead call auction (<150w) is vetoed; healthy auction (200w) + 250w m1 enforces 10% participation cap
    dead_auc = pa.simulate_buy_execution(
        track="LHB-R3_B3",
        open_px=10.00,
        pre_px=10.00,
        up_px=11.00,
        desired_yuan=500_000.0,
        auction_amount_yuan=800_000.0,
    )
    assert dead_auc["filled"] is False
    assert "流动性过薄" in dead_auc["reason"]

    part_res = pa.simulate_buy_execution(
        track="LHB-R3_B3",
        open_px=10.00,
        pre_px=10.00,
        up_px=11.00,
        desired_yuan=500_000.0,
        auction_amount_yuan=2_000_000.0,
        m1_0931={"open": 10.01, "high": 10.18, "low": 9.98, "close": 10.12, "amount_yuan": 2_500_000.0},
    )
    assert part_res["filled"] is True
    assert part_res["partial"] is True
    assert part_res["exec_budget"] <= 330_000.0

    # 4. Tail/close sealed at limit-down with zero bid book MUST block sale (no fake exit at sealed limit-down!)
    dn_lock = pa.simulate_sell_execution(
        ref_px=9.00,
        pre_px=10.00,
        dn_px=9.00,
        qty=10000,
        high_px=9.60,
        low_px=9.00,
        bids=[],
    )
    assert dn_lock["filled"] is False
    assert dn_lock["locked_limit_down"] is True


def test_two_phase_0926_lock_0931_match_0940_watch_and_1452_tail_exit():
    state = {
        "schema": pa.SCHEMA,
        "asof": "2027-01-04",
        "staged_asof": "2027-01-04",
        "init_capital": 1_000_000.0,
        "cash": 1_000_000.0,
        "hs300_base_px": 4000.0,
        "regime_budget": {"state": "normal_active", "label": "常态活跃档", "max_exposure": 0.80, "mult": 1.0},
        "open_positions": [],
        "staged_orders": [
            {
                "track": "L-R9_Clean",
                "code": "002268",
                "name": "电科网安",
                "tier": "S",
                "signal_asof": "2027-01-04",
                "ref_close": 18.00,
                "lim_t0": True,
                "open_min_pct": 2.0,
                "open_max_pct": 6.5,
                "atr14_pct": 0.055,
                "reason": "2板网安",
                "exit_rule": "X2",
            }
        ],
        "watch_queue": [
            {"code": "603080", "name": "新疆火炬", "source_track": "S5", "intraday_status": "待次日 09:40"}
        ],
        "closed_trades": [],
        "skipped_recent": [],
        "nav_series": [],
    }
    # Step 1: 09:26 pre-09:30 locks protection-limit ticket without premature continuous fill
    q_0926 = {
        "sz002268": {
            "open": 18.54, "prev_close": 18.00, "high": 18.54, "low": 18.54, "price": 18.54,
            "amount_yuan": 1.8e7, "limit_up": 19.80, "time": "20270105092610",
            "asks": [[18.54, 400], [18.55, 600]],
        }
    }
    s1, ch1 = pa.execute_morning_auction(
        state, q_0926, "2027-01-05", "2027-01-05T09:26:12+08:00", two_phase_pre0930=True
    )
    assert ch1 is True
    assert len(s1["open_positions"]) == 0
    assert s1["staged_orders"][0]["order_state"] == "SUBMITTED_WAIT_0930"

    # Step 2: 09:31 continuous open sweeps L1 ask book and fills position
    q_0931 = {
        "sz002268": {
            "open": 18.54, "prev_close": 18.00, "high": 18.68, "low": 18.50, "price": 18.60,
            "amount_yuan": 5.2e7, "limit_up": 19.80, "time": "20270105093105",
            "asks": [[18.58, 500], [18.60, 1200]],
        },
        "sh603080": {
            "open": 15.30, "prev_close": 15.00, "price": 15.62, "limit_up": 16.50, "time": "20270105094100",
            "asks": [[15.63, 300]],
        },
    }
    m1_map = {
        "002268": {
            "09:30": {"open": 18.54, "high": 18.54, "low": 18.54, "close": 18.54, "amount_yuan": 1.8e7},
            "09:31": {"open": 18.56, "high": 18.68, "low": 18.50, "close": 18.60, "amount_yuan": 3.4e7},
        }
    }
    s2, ch2 = pa.execute_morning_auction(
        s1, q_0931, "2027-01-05", "2027-01-05T09:31:08+08:00", m1_map=m1_map, two_phase_pre0930=False
    )
    assert ch2 is True
    assert len(s2["open_positions"]) == 1
    assert s2["open_positions"][0]["exec_source"].startswith("L1_book_")

    # Step 3: 09:42 updates watch_queue with 09:40 5m confirmation
    m5_doc = {"trade_date": "2027-01-05", "first_board_s": [{"code": "603080", "label_0940": "早盘点火达标"}]}
    s3, ch3 = pa.update_intraday_watch_queue(s2, q_0931, m5_doc, "2027-01-05")
    assert ch3 is True
    assert "早盘点火达标" in s3["watch_queue"][0]["intraday_status"]

    # Step 4: Mark close of buy day (T+1 lock)
    q_c1 = {"sz002268": {"open": 18.54, "prev_close": 18.00, "high": 19.20, "low": 18.50, "price": 19.00, "time": "20270105150600"}}
    s4, _ = pa.mark_and_settle_close(s3, q_c1, "2027-01-05", is_after_close=True, recorded_at="2027-01-05T15:06:00+08:00")
    assert len(s4["open_positions"]) == 1

    # Step 5: Next day 14:52 tail exit sweeps L1 bids, then 15:06 EOD settles NAV without duplicate exit
    q_1452 = {
        "sz002268": {
            "open": 19.20, "prev_close": 19.00, "high": 19.80, "low": 19.10, "price": 19.50,
            "limit_down": 17.10, "time": "20270106145200", "bids": [[19.49, 800], [19.48, 1200]],
        }
    }
    s5, ch5 = pa.mark_and_settle_close(
        s4, q_1452, "2027-01-06", is_after_close=False, is_tail_exit_window=True, recorded_at="2027-01-06T14:52:05+08:00"
    )
    assert ch5 is True
    assert len(s5["open_positions"]) == 0
    assert len(s5["closed_trades"]) == 1
    assert "14:52尾盘撮合" in s5["closed_trades"][0]["exit_reason"]

    s6, ch6 = pa.mark_and_settle_close(
        s5, q_1452, "2027-01-06", is_after_close=True, recorded_at="2027-01-06T15:06:05+08:00"
    )
    assert ch6 is True
    assert len(s6["closed_trades"]) == 1
    assert s6["nav_series"][-1]["date"] == "2027-01-06"
