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
    assert (out_dir / "paper_delivery_ledger.csv").is_file()
    assert (out_dir / "paper_account_nav.csv").is_file()
    assert (out_dir / "paper_wujiang_ledger.csv").is_file()
    assert (out_dir / "paper_wujiang_delivery_ledger.csv").is_file()
    assert (out_dir / "paper_wujiang_nav.csv").is_file()
    loaded = json.loads((out_dir / "paper_account_latest.json").read_text(encoding="utf-8"))
    assert loaded["summary"]["n_trades"] == 32
    assert loaded["summary"]["n_open_positions"] == 2
    assert len(loaded["delivery_ledger"]) == 68
    assert loaded["overfitting_audit"]["psr_dsr"]["k_trials"] == 33
    assert loaded["price_verification"]["max_daily_vs_5m_open_diff_yuan"] == 0.0
    closed_codes = [t["code"] for t in loaded["closed_trades"]]
    assert "002724" in closed_codes  # Mechanically recovered Dec-17 LHB signal
    assert "002268" in closed_codes  # 50% partial lock settled + 50% core riding MA10
    assert "002439" in closed_codes  # Mechanically captured via C2 institutional handover penetration
    assert "002045" in closed_codes  # Mechanically captured via C3 ice-point first-yin exemption
    assert "002474" not in closed_codes  # Retail red-light trap objectively vetoed
    assert loaded["accounts"]["wujiang_v1"]["summary"]["n_trades"] == 11
    assert len(loaded["caitian_real_comparison"]) >= 12
    assert all(float(t["sell_slip_bps"]) > 0.0 for t in loaded["closed_trades"])
    assert all(
        t.get("entry_time") and t.get("exit_time") and t.get("exit_trigger_type")
        and len(str(t.get("entry_reason") or "")) > 50
        and len(str(t.get("exit_reason") or "")) > 50
        for t in loaded["closed_trades"]
    )
    assert loaded["summary"]["avg_buy_slip_bps"] > 20.0
    assert loaded["summary"]["avg_sell_slip_bps"] > 30.0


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


def test_stoikov_micro_price_wobi5_mingxi_ofi_and_toxic_book_veto():
    # Heavy bid wall pushes Stoikov micro-price toward ask_1 and WOBI_5 strongly positive
    bm = pa.compute_micro_price_and_wobi5(
        bids=[[10.00, 900], [9.99, 600], [9.98, 400]],
        asks=[[10.02, 100], [10.03, 100], [10.04, 100]],
    )
    assert bm["mid_px"] == pytest.approx(10.01)
    assert bm["micro_px"] == pytest.approx(10.018)
    assert bm["wobi5"] > 0.70

    # Parse getMingxiV2 3-second tick string
    ticks = pa.parse_mingxi_ticks(
        "1/09:30:03/10.02/0.02/500/501000/B|2/09:30:06/10.00/0.00/100/100000/S|3/09:25:00/10.00/0.00/800/800000/M"
    )
    assert ticks["n_ticks"] == 3
    assert ticks["active_buy_ratio"] == pytest.approx(501000 / 601000, abs=1e-3)
    assert ticks["tick_ofi"] > 0.65

    # Extreme toxic ask-wall dump (WOBI_5 <= -0.60 and active_buy_ratio < 0.32 on flat/low open) is vetoed
    toxic = pa.simulate_buy_execution(
        track="LHB-R3_B3",
        open_px=9.85,
        pre_px=10.00,
        up_px=11.00,
        desired_yuan=180_000.0,
        bids=[[9.84, 50], [9.83, 40]],
        asks=[[9.85, 800], [9.86, 900], [9.87, 700]],
        active_buy_ratio=0.18,
    )
    assert toxic["filled"] is False
    assert toxic.get("toxicity_veto") is True
    assert "WOBI_5" in toxic["reason"]


def test_adaptive_60_40_underwater_split_and_asymmetric_t2_intraday_anti_nuke():
    # 1. Underwater A-tier LHB splits 60% @ 09:31 + 40% @ 09:42 VWAP reclaim,
    #    while underwater S-tier Caitian dual-seat fills 100% @ 09:31 (no 3-min rocket miss!)
    base = {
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
                "track": "LHB-R3_B3",
                "code": "002439",
                "name": "启明星辰",
                "tier": "S",
                "signal_asof": "2027-01-04",
                "ref_close": 20.00,
                "lim_t0": False,
                "open_min_pct": -5.5,
                "open_max_pct": 3.5,
                "atr14_pct": 0.05,
                "reason": "彩田双马甲",
            },
            {
                "track": "LHB-R3_B3",
                "code": "000066",
                "name": "中国长城",
                "tier": "A",
                "signal_asof": "2027-01-04",
                "ref_close": 15.00,
                "lim_t0": False,
                "open_min_pct": -5.5,
                "open_max_pct": 3.5,
                "atr14_pct": 0.05,
                "reason": "单席净买",
            },
        ],
        "closed_trades": [],
        "skipped_recent": [],
        "nav_series": [],
    }
    q_0931 = {
        "sz002439": {
            "open": 19.60, "prev_close": 20.00, "high": 20.10, "low": 19.55, "price": 19.80,
            "amount_yuan": 1.2e8, "volume_lots": 60000, "outer_lots": 40000, "inner_lots": 20000,
            "limit_up": 22.00, "time": "20270105093110",
            "asks": [[19.65, 2000]], "bids": [[19.64, 2500]],
        },
        "sz000066": {
            "open": 14.70, "prev_close": 15.00, "high": 14.80, "low": 14.60, "price": 14.72,
            "amount_yuan": 8.0e7, "volume_lots": 54400, "outer_lots": 28000, "inner_lots": 26400,
            "limit_up": 16.50, "time": "20270105093110",
            "asks": [[14.72, 2000]], "bids": [[14.71, 1800]],
        },
    }
    s_open, ch = pa.execute_morning_auction(base, q_0931, "2027-01-05", "2027-01-05T09:31:15+08:00")
    assert ch is True
    assert len(s_open["open_positions"]) == 2
    assert len(s_open["pending_tranches"]) == 1
    assert s_open["pending_tranches"][0]["code"] == "000066"  # Only A-tier underwater splits 60/40!
    pos_s = next(p for p in s_open["open_positions"] if p["code"] == "002439")
    pos_a = next(p for p in s_open["open_positions"] if p["code"] == "000066")
    assert pos_s["target_weight_pct"] > 22.0  # Full 100% S-tier filled at 09:31
    assert 10.0 <= pos_a["target_weight_pct"] <= 13.5  # 60% of 20% A-tier (~12%)

    # At 09:42, 000066 fails to reclaim cumulative VWAP (price 14.50 < VWAP 14.70) -> cancels remaining 40%!
    q_0942_weak = {
        "sz000066": {
            "open": 14.70, "prev_close": 15.00, "price": 14.50,
            "amount_yuan": 1.47e8, "volume_lots": 100000,  # VWAP = 14.70
            "time": "20270105094210",
            "asks": [[14.51, 800]], "bids": [[14.50, 500]],
        }
    }
    s_tr2, ch_tr2 = pa.execute_pending_tranches(s_open, q_0942_weak, "2027-01-05", "2027-01-05T09:42:15+08:00")
    assert ch_tr2 is True
    assert len(s_tr2["pending_tranches"]) == 0
    assert s_tr2["order_events"][-1]["status"] == "TRANCHE2_SKIPPED_WEAK_VWAP"

    # End of Day T+1 (2027-01-05): 002439 seals +10% limit-up (t1_sealed=True!), 000066 closes weak at 14.55 (t1_sealed=False)
    q_eod1 = {
        "sz002439": {"open": 19.60, "prev_close": 20.00, "high": 22.00, "low": 19.55, "price": 22.00, "time": "20270105150600"},
        "sz000066": {"open": 14.70, "prev_close": 15.00, "high": 14.80, "low": 14.40, "price": 14.55, "time": "20270105150600"},
    }
    s_eod1, _ = pa.mark_and_settle_close(s_tr2, q_eod1, "2027-01-05", is_after_close=True, recorded_at="2027-01-05T15:06:00+08:00")

    # Day T+2 (2027-01-06) 10:15 Intraday Patrol:
    # BOTH dip -3.8% vs prev_close and sit below cumulative VWAP,
    # -> 002439 HAS t1_sealed profit cushion: MUST NOT BE SHAKEN OUT!
    # -> 000066 HAS NO profit cushion & is down > -3.5% vs cost: MUST FIRE INTRADAY_ANTI_NUKE!
    q_1015_t2 = {
        "sz002439": {
            "open": 21.80, "prev_close": 22.00, "high": 21.90, "low": 21.10, "price": 21.15,  # -3.86% today, < VWAP 21.55
            "amount_yuan": 2.155e8, "volume_lots": 100000, "limit_down": 19.80, "time": "20270106101500",
            "bids": [[21.14, 1500]], "asks": [[21.15, 900]],
        },
        "sz000066": {
            "open": 14.30, "prev_close": 14.55, "high": 14.35, "low": 13.95, "price": 13.98,  # -3.92% today, -5.0% vs cost, < VWAP 14.20
            "amount_yuan": 1.42e8, "volume_lots": 100000, "limit_down": 13.10, "time": "20270106101500",
            "bids": [[13.97, 2000], [13.96, 3000]], "asks": [[13.98, 1200]],
        },
    }
    s_patrol, ch_p = pa.mark_and_settle_close(
        s_eod1,
        q_1015_t2,
        "2027-01-06",
        is_after_close=False,
        is_intraday_patrol=True,
        recorded_at="2027-01-06T10:15:05+08:00",
    )
    assert ch_p is True
    assert [p["code"] for p in s_patrol["open_positions"]] == ["002439"]  # Winner protected!
    assert len(s_patrol["closed_trades"]) == 1
    assert s_patrol["closed_trades"][0]["code"] == "000066"
    assert "T+2接力失败破VWAP反核截亏" in s_patrol["closed_trades"][0]["exit_reason"]
    assert s_patrol["order_events"][-1]["phase"] == "INTRADAY_ANTI_NUKE"


def test_v4_morning_relay_thermometer_auction_trajectory_seal_decay_and_theme_leadlag():
    # 1. 09:21 -> 09:25 auction trajectory detects fake limit-up cancel vs genuine late bid surge
    fake_trj = pa.analyze_auction_trajectory(
        [{"hm": "09:21", "pct": 8.6, "bid_depth_yuan": 4.5e7}],
        final_open_pct=2.4,
        final_bid_depth=8.0e6,
    )
    assert fake_trj["fake_wall_cancel"] is True
    assert fake_trj["tag"] == "FAKE_LIMIT_CANCEL_WARN"

    surge_trj = pa.analyze_auction_trajectory(
        [{"hm": "09:21", "pct": 1.4, "bid_depth_yuan": 1.2e7}],
        final_open_pct=3.1,
        final_bid_depth=2.5e7,
    )
    assert surge_trj["late_bid_surge"] is True
    assert surge_trj["tag"] == "AUCTION_BID_SURGE"

    # 2. 09:25 Morning Relay Thermometer throttles non-counter-trend A-tier by 50%,
    #    while preserving 100% full budget on counter-trend A-tier (>= +1.5%)!
    state = {
        "schema": pa.SCHEMA,
        "asof": "2027-01-04",
        "staged_asof": "2027-01-04",
        "init_capital": 1_000_000.0,
        "cash": 1_000_000.0,
        "hs300_base_px": 4000.0,
        "regime_budget": {"state": "normal_active", "label": "常态活跃档", "max_exposure": 0.80, "mult": 1.0},
        "prev_relay_pool_codes": ["600001", "600002", "600003", "600004"],
        "theme_leader_map": {"网络安全": {"code": "002212", "name": "天融信", "streak": 5}},
        "open_positions": [],
        "staged_orders": [
            {
                "track": "LHB-R3_B3",
                "code": "002788",
                "name": "鹭燕医药",
                "tier": "A",
                "theme": "网络安全",
                "signal_asof": "2027-01-04",
                "ref_close": 20.00,
                "lim_t0": False,
                "open_min_pct": -5.5,
                "open_max_pct": 3.5,
                "atr14_pct": 0.045,
                "reason": "单席",
            },
            {
                "track": "LHB-R3_B3",
                "code": "600127",
                "name": "金健米业",
                "tier": "A",
                "theme": "消费",
                "signal_asof": "2027-01-04",
                "ref_close": 10.00,
                "lim_t0": True,
                "open_min_pct": -1.5,
                "open_max_pct": 6.5,
                "atr14_pct": 0.045,
                "reason": "冰点逆势卡位",
            },
        ],
        "closed_trades": [],
        "skipped_recent": [],
        "nav_series": [],
    }
    q_freeze = {
        # Yesterday's limit-up pool opens in nuclear freeze (mean = -2.75%, nuke >= 15%)
        "sh600001": {"open": 9.55, "prev_close": 10.00, "price": 9.55, "time": "20270105093105"},
        "sh600002": {"open": 9.60, "prev_close": 10.00, "price": 9.60, "time": "20270105093105"},
        "sh600003": {"open": 9.85, "prev_close": 10.00, "price": 9.85, "time": "20270105093105"},
        "sh600004": {"open": 9.90, "prev_close": 10.00, "price": 9.90, "time": "20270105093105"},
        # 002788 opens +0.5% (< +1.5% non-counter-trend) -> throttled 50% (~10% weight)!
        "sz002788": {
            "open": 20.10, "prev_close": 20.00, "high": 20.20, "low": 20.05, "price": 20.12,
            "amount_yuan": 9.0e7, "limit_up": 22.00, "time": "20270105093105",
            "asks": [[20.12, 3000]], "bids": [[20.11, 2800]],
        },
        # 600127 opens +4.0% (>= +1.5% counter-trend strong!) -> full 100% A-tier (~20% weight)!
        "sh600127": {
            "open": 10.40, "prev_close": 10.00, "high": 10.60, "low": 10.38, "price": 10.45,
            "amount_yuan": 9.5e7, "limit_up": 11.00, "time": "20270105093105",
            "asks": [[10.42, 4000]], "bids": [[10.41, 4200]],
        },
    }
    s_am, ch = pa.execute_morning_auction(state, q_freeze, "2027-01-05", "2027-01-05T09:31:10+08:00")
    assert ch is True
    assert s_am["morning_relay_thermometer"]["is_relay_freeze"] is True
    p_weak = next(p for p in s_am["open_positions"] if p["code"] == "002788")
    p_strong = next(p for p in s_am["open_positions"] if p["code"] == "600127")
    assert 9.0 <= p_weak["target_weight_pct"] <= 11.0
    assert 18.5 <= p_strong["target_weight_pct"] <= 20.5

    # End of T+1: 600127 seals +10%, 002788 closes flat at 20.00 (no profit cushion)
    q_eod1 = {
        "sz002788": {"open": 20.10, "prev_close": 20.00, "high": 20.30, "low": 19.90, "price": 20.00, "time": "20270105150600"},
        "sh600127": {"open": 10.40, "prev_close": 10.00, "high": 11.00, "low": 10.38, "price": 11.00, "time": "20270105150600"},
    }
    s_eod1, _ = pa.mark_and_settle_close(s_am, q_eod1, "2027-01-05", is_after_close=True, recorded_at="2027-01-05T15:06:00+08:00")

    # 3. T+2 09:50: 600127 is sealed at 12.10 with 6,000w peak seal; at 10:30 seal decays to 800w (<25% retention & <1.2% turnover) -> SEAL_DECAY_ALERT!
    #    Meanwhile sector dragon 002212 天融信 plunges -5.5% below VWAP, tightening 002788's T+2 anti-nuke line to -2.5% -> 002788 (-2.8% vs cost) exits!
    q_0950 = {
        "sh600127": {
            "open": 12.10, "prev_close": 11.00, "high": 12.10, "low": 12.00, "price": 12.10,
            "amount_yuan": 4.0e8, "limit_down": 9.90, "time": "20270106095000",
            "asks": [], "bids": [[12.10, 50000]],  # ~6,050w seal
        },
        "sz002788": {
            "open": 19.90, "prev_close": 20.00, "high": 19.95, "low": 19.80, "price": 19.85,
            "amount_yuan": 1.0e8, "volume_lots": 50200, "limit_down": 18.00, "time": "20270106095000",
            "asks": [[19.86, 500]], "bids": [[19.85, 600]],
        },
    }
    s_p1, _ = pa.mark_and_settle_close(
        s_eod1, q_0950, "2027-01-06", is_after_close=False, is_intraday_patrol=True, recorded_at="2027-01-06T09:50:05+08:00"
    )
    q_1030 = {
        "sh600127": {
            "open": 12.10, "prev_close": 11.00, "high": 12.10, "low": 12.00, "price": 12.10,
            "amount_yuan": 9.0e8, "limit_down": 9.90, "time": "20270106103000",
            "asks": [], "bids": [[12.10, 6000]],  # Decayed to 726w (12% retention, 0.81% seal/turnover)
        },
        "sz002212": {
            "open": 10.20, "prev_close": 10.00, "high": 10.30, "low": 9.40, "price": 9.45,  # -5.5% below VWAP 9.85!
            "amount_yuan": 9.85e8, "volume_lots": 1000000, "time": "20270106103000",
        },
        "sz002788": {
            "open": 19.90, "prev_close": 20.00, "high": 19.95, "low": 19.50, "price": 19.52,  # -2.98% vs cost 20.12 (tightened -2.5% fires!)
            "amount_yuan": 1.98e8, "volume_lots": 100000, "limit_down": 18.00, "time": "20270106103000",
            "asks": [[19.53, 800]], "bids": [[19.52, 2000]],
        },
    }
    s_p2, ch_p2 = pa.mark_and_settle_close(
        s_p1, q_1030, "2027-01-06", is_after_close=False, is_intraday_patrol=True, recorded_at="2027-01-06T10:30:05+08:00"
    )
    assert ch_p2 is True
    assert any(e["status"] == "SEAL_DECAY_ALERT" for e in s_p2["order_events"])
    assert len(s_p2["closed_trades"]) == 1
    assert s_p2["closed_trades"][0]["code"] == "002788"
    assert "同题材高标天融信跳水先行联动" in s_p2["closed_trades"][0]["exit_reason"]


def test_honest_rf2_sharpe_worker_do_edge_merge_and_consecutive_70pct_seal_shadow():
    seed_file = Path(__file__).resolve().parents[1] / "data" / "market" / "paper_account_seed.json"
    seed_doc = json.loads(seed_file.read_text(encoding="utf-8"))
    summ = pa.recompute_summary(seed_doc)
    # Realistic monthly excess Sharpe (rf=2.0%, ddof=1) eliminates 75.5% idle-day & T+1 limit-up autocorrelation distortion (1.48 vs raw 2.48)
    assert summ["sharpe_method"] == "monthly_excess_rf2_ddof1"
    assert summ["risk_free_rate_pct"] == pytest.approx(2.0)
    assert summ["sharpe"] < summ["lo2002_sharpe"] < summ["raw_sharpe_rf0"]
    assert 1.25 <= summ["sharpe"] <= 1.55
    assert summ["annual_vol_pct"] > summ["naive_daily_vol_pct"] and 10.5 <= summ["annual_vol_pct"] <= 21.0
    assert summ["five_year_trade_sharpe"] == pytest.approx(1.03)
    assert summ["zero_cash_days_pct"] > 64.0
    assert summ["top3_pnl_share_pct"] > 65.0

    # Cloudflare DO /paper-edge merge replaces delayed morning quote with exact 09:30:10 5-level book & logs auction factors
    base = {
        "schema": pa.SCHEMA,
        "asof": "2027-01-04",
        "staged_asof": "2027-01-04",
        "init_capital": 1_000_000.0,
        "cash": 1_000_000.0,
        "open_positions": [
            {
                "trade_id": "PA-0099",
                "track": "L-R9_Clean",
                "code": "600127",
                "name": "金健米业",
                "tier": "S",
                "theme": "网络安全",
                "entry_date": "2027-01-04",
                "entry_open": 10.00,
                "entry_fill": 10.02,
                "qty": 10000,
                "buy_fee": 25.0,
                "target_weight_pct": 10.0,
                "last_px": 11.00,
            }
        ],
        "staged_orders": [{"code": "002268", "name": "电科网安", "track": "L-R9_Clean", "tier": "S"}],
        "theme_leader_map": {"网络安全": {"code": "002212", "name": "天融信", "streak": 5}},
        "closed_trades": [],
        "nav_series": [],
    }
    edge_doc = {
        "schema": "paper_edge.v1",
        "ready": True,
        "trade_date": "2027-01-05",
        "stages_completed": ["09:19:50", "09:20:02", "09:22:02", "09:24:02", "09:25:05", "09:30:10"],
        "updated_at": "2027-01-05T01:30:10Z",
        "auction_frames": {
            "002268": [
                {"stage": "09:20:02", "px": 18.20, "pct": 1.11, "bid1_lots": 1000, "bid_depth_yuan": 1.2e7, "wobi5": 0.25},
                {"stage": "09:24:02", "px": 18.36, "pct": 2.00, "bid1_lots": 1500, "bid_depth_yuan": 1.6e7, "wobi5": 0.35},
                {"stage": "09:25:05", "px": 18.54, "pct": 3.00, "bid1_lots": 2600, "bid_depth_yuan": 2.8e7, "wobi5": 0.55},
            ]
        },
        "auction_metrics": {
            "002268": {
                "n_frames": 3,
                "early_peak_pct": 1.11,
                "final_open_pct": 3.00,
                "trial_cancel_ratio_0920": 0.0,
                "late_90s_bid_slope_pct": 75.0,
                "late_90s_px_slope_pct": 1.0,
                "final_bid_depth_yuan": 2.8e7,
                "signal": "LATE_90S_BID_SURGE",
            }
        },
        "quotes_093010": {
            "002268": {
                "price": 18.56,
                "prev_close": 18.00,
                "open": 18.54,
                "high": 18.60,
                "low": 18.52,
                "book": {
                    "asks": [[18.56, 900], [18.57, 1200]],
                    "bids": [[18.55, 1100]],
                    "amount_yuan": 3.6e7,
                    "volume_lots": 19400,
                    "limit_up": 19.80,
                    "limit_down": 16.20,
                },
            }
        },
    }
    delayed_quotes = {
        "sz002268": {"price": 19.50, "prev_close": 18.00, "open": 18.54, "high": 19.60, "low": 18.50}
    }
    merged_state, merged_quotes, fac_rows, m_ch = pa.merge_worker_edge_snapshot(
        base, edge_doc, delayed_quotes, "2027-01-05", []
    )
    assert m_ch is True
    assert merged_quotes["sz002268"]["price"] == pytest.approx(18.56)
    assert merged_quotes["sz002268"]["edge_093010"] is True
    assert len(fac_rows) == 1
    assert fac_rows[0]["signal"] == "LATE_90S_BID_SURGE"
    assert merged_state["edge_sync"]["auction_factor_samples"] == 1
    assert merged_state["edge_sync"]["auction_factor_gate_active"] is False

    # Consecutive two >70% seal drops + seal/turnover < 1.5% fires SHADOW_PREEMPTIVE_LOCK & attaches sector_leader_tape
    st_cur = merged_state
    for hm, lots in [("09:50:00", 250000), ("09:55:00", 50000), ("10:00:00", 8000)]:
        q_step = {
            "sh600127": {
                "open": 12.10, "prev_close": 11.00, "high": 12.10, "low": 12.00, "price": 12.10,
                "amount_yuan": 1.0e9, "limit_down": 9.90, "time": "20270105" + hm.replace(":", ""),
                "asks": [], "bids": [[12.10, lots]],
            },
            "sz002212": {
                "open": 10.20, "prev_close": 10.00, "high": 11.00, "low": 9.60, "price": 9.65,
                "amount_yuan": 9.9e8, "volume_lots": 1000000, "limit_up": 11.00,
                "asks": [[9.66, 900]], "bids": [[9.65, 300]],
            },
        }
        st_cur, _ = pa.mark_and_settle_close(
            st_cur,
            q_step,
            "2027-01-05",
            is_after_close=False,
            is_intraday_patrol=True,
            recorded_at=f"2027-01-05T{hm}+08:00",
        )
    seal_rows = st_cur.get("seal_decay_shadow_records") or []
    assert len(seal_rows) == 1
    assert seal_rows[0]["shadow_lock_px"] == pytest.approx(12.10)
    assert any(e["status"] == "SHADOW_PREEMPTIVE_LOCK" for e in st_cur["order_events"])
    # Position remains held (shadow logging only until 2027 L1 series backtest validation) and carries sector_leader_tape
    held_pos = st_cur["open_positions"][0]
    assert held_pos["seal_monitor"]["preemptive_shadow_signal"] is True
    assert held_pos["sector_leader_tape"]["blown_board"] is True


def test_run_paper_account_upgrades_stale_preforward_seed_while_preserving_forward_ledger(tmp_path: Path):
    seed_file = Path(__file__).resolve().parents[1] / "data" / "market" / "paper_account_seed.json"
    seed_doc = json.loads(seed_file.read_text(encoding="utf-8"))

    # Case 1: Pre-2027 stale V3 holdout file on stock-results (0 forward trades) upgrades cleanly to V4 seed
    prev_dir = tmp_path / "prev_v3"
    out_dir = tmp_path / "out_v4"
    prev_dir.mkdir()
    stale_v3 = json.loads(seed_file.read_text(encoding="utf-8"))
    stale_v3["microstructure_audit"] = {"generations": [{"ver": "V3"}]}
    stale_v3["summary"].pop("five_year_trade_sharpe", None)
    stale_v3["summary"]["pf"] = 2.95
    (prev_dir / "paper_account_latest.json").write_text(json.dumps(stale_v3), encoding="utf-8")

    res = pa.run_paper_account(
        prev_dir,
        out_dir,
        seed_path=seed_file,
        now=datetime.fromisoformat("2027-01-02T12:00:00+08:00"),
    )
    assert res is not None
    upgraded = json.loads((out_dir / "paper_account_latest.json").read_text(encoding="utf-8"))
    assert upgraded["summary"]["pf"] == pytest.approx(seed_doc["summary"]["pf"])
    assert upgraded["summary"]["five_year_trade_sharpe"] == pytest.approx(1.03)
    assert len(upgraded["microstructure_audit"]["generations"]) == len(seed_doc["microstructure_audit"]["generations"])

    # Case 2: Once 2027 live_forward trades exist, metadata upgrades NEVER overwrite forward trades or cash
    prev_fwd = tmp_path / "prev_fwd"
    out_fwd = tmp_path / "out_fwd"
    prev_fwd.mkdir()
    fwd_doc = json.loads(seed_file.read_text(encoding="utf-8"))
    fwd_doc["microstructure_audit"] = {"generations": [{"ver": "V3"}]}
    fwd_doc["summary"].pop("five_year_trade_sharpe", None)
    fwd_doc["cash"] = 1_310_000.0
    fwd_doc["closed_trades"].append({
        "trade_id": "PA-0999",
        "mode": "live_forward",
        "track": "L-R9_Clean",
        "code": "002268",
        "name": "电科网安",
        "tier": "S",
        "entry_date": "2027-01-05",
        "exit_date": "2027-01-06",
        "hold_days": 1,
        "entry_px": 18.54,
        "entry_fill": 18.58,
        "exit_px": 20.40,
        "exit_fill": 20.35,
        "qty": 10000,
        "weight_pct": 18.5,
        "pnl_yuan": 17500.0,
        "ret_pct": 9.4,
        "fees_yuan": 150.0,
        "buy_slip_bps": 21.5,
        "sell_slip_bps": 24.5,
        "exit_reason": "14:52尾盘撮合",
    })
    (prev_fwd / "paper_account_latest.json").write_text(json.dumps(fwd_doc), encoding="utf-8")
    pa.run_paper_account(
        prev_fwd,
        out_fwd,
        seed_path=seed_file,
        now=datetime.fromisoformat("2027-01-09T12:00:00+08:00"),
    )
    kept = json.loads((out_fwd / "paper_account_latest.json").read_text(encoding="utf-8"))
    assert kept["cash"] == pytest.approx(1_310_000.0)
    assert any(t.get("trade_id") == "PA-0999" for t in kept["closed_trades"])
    assert kept["summary"]["n_forward_trades"] == 1
    assert kept["summary"]["five_year_trade_sharpe"] == pytest.approx(1.03)


def test_caitian_v2_split50_ma10_ride_and_wujiang_fast_knife_and_plain_chinese_seed():
    # 1. Verify seed JSON has zero banned words and zero opaque jargon (`u=0.` / `动态EB`)
    seed_file = Path(__file__).resolve().parents[1] / "data" / "market" / "paper_account_seed.json"
    raw_txt = seed_file.read_text(encoding="utf-8")
    for bad in ("建议买入", "值得买入", "必涨", "高胜率", "保本", "稳赚", "NaN", "undefined", "u=0.", "动态EB"):
        assert bad not in raw_txt, f"Forbidden token {bad} found in seed JSON"

    # 2. Caitian V2 C1 50% partial lock on first broken board above MA5 + remaining 50% exit below MA10
    st_c1 = {
        "schema": pa.SCHEMA,
        "asof": "2027-01-05",
        "init_capital": 1_000_000.0,
        "cash": 800_000.0,
        "open_positions": [
            {
                "trade_id": "FWD27-001",
                "mode": "live_forward",
                "code": "002268",
                "name": "电科网安",
                "track": "LHB-R3_B3",
                "tier": "S",
                "is_capacity_core": True,
                "partial_riding": False,
                "entry_date": "2027-01-04",
                "entry_open": 20.00,
                "entry_fill": 20.00,
                "qty": 10000,
                "cost_basis": 200_050.0,
                "buy_comm": 48.0,
                "buy_xfer": 2.0,
                "buy_fee": 50.0,
                "target_weight_pct": 20.0,
                "hold_days": 1,
                "t1_sealed": True,
                "recent_closes": [18.0, 19.0, 20.0, 22.0],
                "last_px": 22.00,
                "reason": "彩田双马甲合体纯买",
            }
        ],
        "closed_trades": [],
        "delivery_ledger": [],
        "nav_series": [],
    }
    # Day T+2 (2027-01-05) 14:52: breaks board at 22.60 (+3% today, >= MA5 20.32) -> sells 50% (5,000 shares), rides remaining 5,000!
    q_d2 = {
        "sz002268": {
            "open": 22.30, "prev_close": 22.00, "high": 23.10, "low": 22.10, "price": 22.60,
            "limit_down": 19.80, "time": "20270105145200", "bids": [[22.59, 2000], [22.58, 3000]],
        }
    }
    st_after_half, ch_h = pa.mark_and_settle_close(
        st_c1, q_d2, "2027-01-05", is_after_close=False, is_tail_exit_window=True, recorded_at="2027-01-05T14:52:05+08:00"
    )
    assert ch_h is True
    assert len(st_after_half["open_positions"]) == 1
    assert st_after_half["open_positions"][0]["qty"] == 5000
    assert st_after_half["open_positions"][0]["partial_riding"] is True
    assert len(st_after_half["closed_trades"]) == 1
    assert st_after_half["closed_trades"][0]["trade_id"] == "FWD27-001A"
    assert st_after_half["closed_trades"][0]["qty"] == 5000

    # Day T+3 (2027-01-06) 14:52: drops to 18.50 (< MA10) -> closes remaining 5,000 shares as FWD27-001B!
    q_d3 = {
        "sz002268": {
            "open": 20.00, "prev_close": 22.60, "high": 20.10, "low": 18.40, "price": 18.50,
            "limit_down": 20.34, "time": "20270106145200", "bids": [[18.49, 2000], [18.48, 3000]],
        }
    }
    q_d3["sz002268"]["limit_down"] = 18.00
    st_after_rem, ch_r = pa.mark_and_settle_close(
        st_after_half, q_d3, "2027-01-06", is_after_close=False, is_tail_exit_window=True, recorded_at="2027-01-06T14:52:05+08:00"
    )
    assert ch_r is True
    assert len(st_after_rem["open_positions"]) == 0
    assert len(st_after_rem["closed_trades"]) == 2
    assert st_after_rem["closed_trades"][1]["trade_id"] == "FWD27-001B"

    # 3. Wujiang 3-state node sizing + 09:35 morning fast-knife cut on unsealed T+1 failed probe
    node_empty = pa.classify_wujiang_node_live({"market_regime": {"breadth": 0.25, "bomb_rate": 0.45}})
    assert node_empty["single_w"] == 0.0
    node_heavy = pa.classify_wujiang_node_live({
        "market_regime": {"breadth": 0.60, "bomb_rate": 0.18},
        "market": {"max_streak": 5, "top_theme_lu": 6, "prev_lu_avg_pct": 2.4},
    })
    assert node_heavy["single_w"] == pytest.approx(0.28)

    wj_st = {
        "init_capital": 1_000_000.0,
        "cash": 920_000.0,
        "open_positions": [
            {
                "trade_id": "WJF27-001",
                "mode": "live_forward",
                "code": "300505",
                "name": "川金诺",
                "track": "WJ_20cm_Dragon",
                "tier": "A",
                "entry_date": "2027-01-04",
                "entry_open": 20.00,
                "entry_fill": 20.00,
                "qty": 4000,
                "cost_basis": 80_020.0,
                "buy_comm": 19.2,
                "buy_xfer": 0.8,
                "buy_fee": 20.0,
                "target_weight_pct": 8.0,
                "hold_days": 1,
                "t1_sealed": False,
                "last_px": 19.80,
                "entry_reason": "混沌试错8%探路",
            }
        ],
        "closed_trades": [],
        "delivery_ledger": [],
        "staged_orders": [],
        "skipped_recent": [],
        "nav_series": [],
    }
    q_wj_0936 = {
        "sz300505": {
            "open": 19.40, "prev_close": 19.80, "high": 19.55, "low": 19.10, "price": 19.15,
            "amount_yuan": 1.945e8, "volume_lots": 100000, "limit_down": 15.84, "time": "20270105093605",
            "bids": [[19.14, 1500], [19.13, 2000]],
        }
    }
    wj_cut, wj_ch = pa.step_wujiang_live_account(wj_st, q_wj_0936, "2027-01-05", 9 * 60 + 36, "2027-01-05T09:36:05+08:00")
    assert wj_ch is True
    assert len(wj_cut["open_positions"]) == 0
    assert len(wj_cut["closed_trades"]) == 1
    assert "早盘" in wj_cut["closed_trades"][0]["exit_trigger_type"]

    # 4. Seed embeds honest intraday T+0 falsification audit & non-empty open_positions entry_reason
    seed_doc = json.loads((Path(__file__).resolve().parents[1] / "data" / "market" / "paper_account_seed.json").read_text(encoding="utf-8"))
    ita = seed_doc.get("intraday_t_audit") or {}
    assert ita.get("status") == "failed"
    assert ita.get("enabled_in_auto") is False
    assert len(ita.get("variants") or []) == 5
    for pos in seed_doc.get("open_positions") or []:
        assert len(str(pos.get("entry_reason") or "")) > 30


def test_morning_0931_core_lhb_exit_wujiang_veto_and_vol_parity_and_portfolio_synergy():
    seed_doc = json.loads((Path(__file__).resolve().parents[1] / "data" / "market" / "paper_account_seed.json").read_text(encoding="utf-8"))
    assert seed_doc["accounts"]["caitian_v2"]["asof"] == "2026-12-31"
    assert seed_doc["accounts"]["caitian_v2"]["staged_asof"] == "2026-12-31"
    syn = seed_doc.get("portfolio_synergy") or {}
    assert syn.get("combined_return_2026_pct") == pytest.approx(22.21, abs=0.1)
    assert syn.get("combined_monthly_sharpe_2026") > 1.32

    # 1) On 2027-01-04 09:31 morning open (BEFORE 09:45 intraday patrol!), 002439 (which triggered 12-31 1.45B Caitian LHB dump)
    # MUST exit immediately at morning open, while 002268 (no Caitian sell alert, above MA10) MUST remain open!
    q_0104_open = {
        "sz002268": {
            "open": 33.20, "prev_close": 33.04, "high": 33.50, "low": 33.00, "price": 33.25,
            "amount_yuan": 1.2e8, "limit_down": 29.74, "time": "20270104093110",
            "bids": [[33.24, 800], [33.23, 1200]],
        },
        "sz002439": {
            "open": 22.10, "prev_close": 22.82, "high": 22.20, "low": 21.95, "price": 22.05,
            "amount_yuan": 8.5e7, "limit_down": 20.54, "time": "20270104093110",
            "bids": [[22.05, 900], [22.04, 1500]],
        },
    }
    after_open, ch_open = pa.mark_and_settle_close(
        seed_doc,
        q_0104_open,
        "2027-01-04",
        is_after_close=False,
        is_tail_exit_window=False,
        is_intraday_patrol=False,
        recorded_at="2027-01-04T09:31:10+08:00",
    )
    assert ch_open is True
    rem_codes = [p["code"] for p in after_open["open_positions"]]
    assert rem_codes == ["002268"]
    last_closed = after_open["closed_trades"][-1]
    assert last_closed["code"] == "002439"
    assert last_closed["mode"] == "live_forward"
    assert "龙虎榜" in last_closed["exit_reason"]

    # 2) stage_wujiang_from_published blocks vetoed / <3B illiquid candidates (605255) and halves 300 20cm weight (4.0% in chaos_probe)
    dr_mock = {
        "asof": "2027-01-04",
        "market_regime": {"breadth": 0.55, "bomb_rate": 0.22, "limit_down": 4},
        "market": {"sealed": 48, "limit_down": 4, "max_streak": 3},
        "rules": [
            {
                "key": "L3",
                "picks": [
                    {"code": "605255", "name": "天普股份", "close": 32.79, "streak": 3, "amount": 2.24e8, "amplitude_pct": 12.04, "vetoed": True, "reason": "超跌修复"},
                    {"code": "300502", "name": "新易盛", "close": 120.0, "streak": 2, "amount": 1.8e9, "amplitude_pct": 9.5, "vetoed": False, "reason": "光通信"},
                    {"code": "600176", "name": "中国巨石", "close": 14.0, "streak": 2, "amount": 1.2e9, "amplitude_pct": 6.2, "vetoed": False, "reason": "玻纤涨价"},
                ],
            }
        ],
    }
    wj_staged = pa.stage_wujiang_from_published(seed_doc["accounts"]["wujiang_v1"], dr_mock, {})
    st_by_code = {s["code"]: s for s in wj_staged["staged_orders"]}
    assert "605255" not in st_by_code
    assert st_by_code["300502"]["target_weight_pct"] == pytest.approx(14.0)
    assert st_by_code["600176"]["target_weight_pct"] == pytest.approx(28.0)

    dr_probe = {**dr_mock, "market": {"sealed": 20, "limit_down": 4, "max_streak": 2}}
    wj_probe = pa.stage_wujiang_from_published(seed_doc["accounts"]["wujiang_v1"], dr_probe, {})
    pr_by_code = {s["code"]: s for s in wj_probe["staged_orders"]}
    assert pr_by_code["300502"]["target_weight_pct"] == pytest.approx(4.0)
    assert pr_by_code["600176"]["target_weight_pct"] == pytest.approx(8.0)




