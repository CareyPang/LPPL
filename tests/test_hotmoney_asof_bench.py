from __future__ import annotations

import math

import pandas as pd
import pytest

from research.eval.hotmoney_asof_bench import (
    classify_hotmoney_regime,
    evaluate_t0_post_lhb_selection,
    evaluate_t_minus_1_precapture,
    identify_hotmoney_clan,
    summarize_trade_returns,
)


def test_identify_hotmoney_clan_excludes_fake_caitian():
    assert identify_hotmoney_clan("华泰证券股份有限公司深圳彩田路证券营业部") == "caitian_core"
    assert identify_hotmoney_clan("中国中金财富证券有限公司湖南分公司") == "caitian_core"
    assert identify_hotmoney_clan("国泰海通证券股份有限公司杭州文一西路证券营业部") == "caitian_core"
    assert identify_hotmoney_clan("申万宏源证券有限公司深圳彩田路证券营业部") is None
    assert identify_hotmoney_clan("联储证券股份有限公司深圳彩田路证券营业部") is None
    assert identify_hotmoney_clan("中国银河证券股份有限公司大连黄河路证券营业部") == "chen_xiaoqun"
    assert identify_hotmoney_clan("国泰海通证券股份有限公司宜昌珍珠路证券营业部") == "xiaoxianpai"
    assert identify_hotmoney_clan("华泰证券股份有限公司天津东丽开发区二纬路证券营业部") == "jiaoyiyuan"
    assert identify_hotmoney_clan("东方财富证券股份有限公司拉萨团结路第一证券营业部") is None


def test_classify_hotmoney_regime_partitions_three_modes():
    assert classify_hotmoney_regime(2, True) == "consec_relay"
    assert classify_hotmoney_regime(1, False) == "consec_relay"
    assert classify_hotmoney_regime(0, True) == "first_board"
    assert classify_hotmoney_regime(None, True) == "first_board"
    assert classify_hotmoney_regime(0, False) == "water_dip"


def test_evaluate_t_minus_1_precapture_enforces_no_lookahead_and_computes_edge():
    trades = pd.DataFrame(
        [
            # Mode 1: consec_relay on 2026-12-08 (T-1 = 2026-12-07), caught by L5 at T-1
            {
                "date": "2026-12-08",
                "code": "sz.002212",
                "pstreak": 2,
                "lim": True,
                "open_t0": 10.30,
                "close_t0": 11.00,
                "lastlim": 1,
            },
            # Mode 1: consec_relay on 2026-12-08, NOT in T-1 L5 (only in T0 L5 — must NOT count!)
            {
                "date": "2026-12-08",
                "code": "000525",
                "pstreak": 1,
                "lim": True,
                "open_t0": 5.00,
                "close_t0": 5.50,
                "lastlim": 1,
            },
            # Mode 2: first_board on 2026-12-08, caught by S30 at T-1
            {
                "date": "2026-12-08",
                "code": "600990",
                "pstreak": 0,
                "lim": True,
                "open_t0": 15.00,
                "close_t0": 16.31,
                "lastlim": 25,
            },
            # Mode 3: water_dip on 2026-12-08 with lastlim=4 (<=10 memory dragon)
            {
                "date": "2026-12-08",
                "code": "003029",
                "pstreak": 0,
                "lim": False,
                "open_t0": 22.00,
                "close_t0": 21.89,
                "lastlim": 4,
            },
        ]
    )
    prev_cal = {"2026-12-08": "2026-12-07"}
    signals = {
        "L5": {
            ("2026-12-07", "002212"),
            ("2026-12-08", "000525"),  # same-day T0 signal must NOT be counted as T-1 pre-capture!
        },
        "S30": {("2026-12-07", "sh600990")},
    }
    res = evaluate_t_minus_1_precapture(trades, prev_cal, signals)
    assert res["n_total"] == 4
    relay = res["regimes"]["consec_relay"]
    assert relay["n"] == 2
    assert relay["signals"]["L5"]["n_hit"] == 1
    assert relay["signals"]["L5"]["hit_rate"] == pytest.approx(0.5)
    assert relay["signals"]["L5"]["t0_open_edge_mean"] == pytest.approx(11.00 / 10.30 - 1.0)

    fb = res["regimes"]["first_board"]
    assert fb["n"] == 1
    assert fb["signals"]["S30"]["hit_rate"] == pytest.approx(1.0)

    dip = res["regimes"]["water_dip"]
    assert dip["n"] == 1
    assert dip["memory_dragon_10d_share"] == pytest.approx(1.0)

    # Same-day or future date mapping in prev_trading_day must raise ValueError
    with pytest.raises(ValueError, match="Lookahead violation"):
        evaluate_t_minus_1_precapture(trades, {"2026-12-08": "2026-12-08"}, signals)


def test_evaluate_t0_post_lhb_selection_excludes_open_lim_and_computes_lifts():
    trades = pd.DataFrame(
        [
            {"code": "002268", "open_lim": False, "gross_ret": 0.2547},  # selected winner
            {"code": "003029", "open_lim": False, "gross_ret": 0.0813},  # selected winner
            {"code": "000525", "open_lim": False, "gross_ret": -0.0314},  # selected small loss
            {"code": "600261", "open_lim": False, "gross_ret": -0.1012},  # rejected blowup (r20>40%)
            {"code": "002724", "open_lim": False, "gross_ret": -0.0996},  # rejected blowup
            {"code": "002933", "open_lim": True, "gross_ret": 0.3310},  # T+1 unbuyable one-word board!
        ]
    )
    selected = [True, True, True, False, False, True]
    out = evaluate_t0_post_lhb_selection(trades, selected)

    assert out["n_raw"] == 6
    assert out["n_open_lim_excluded"] == 1
    assert out["n_buyable"] == 5

    std = out["cost_std"]
    assert std["selected"]["n"] == 3
    assert std["rejected"]["n"] == 2
    assert std["selected"]["pf"] > std["all_buyable"]["pf"] > 1.0
    assert std["rejected"]["pf"] == 0.0
    assert std["mean_lift"] > 0.05
    assert std["p05_tail_improvement"] > 0.05

    stress = out["cost_stress"]
    assert stress["selected"]["mean_net"] < std["selected"]["mean_net"]
    assert stress["selected"]["pf"] > 1.0


def test_summarize_trade_returns_edge_cases():
    empty = summarize_trade_returns([])
    assert empty["n"] == 0
    assert math.isnan(empty["pf"])

    all_win = summarize_trade_returns([0.05, 0.10], cost=0.0025)
    assert all_win["n"] == 2
    assert all_win["win_rate"] == 1.0
    assert math.isinf(all_win["pf"])

    with pytest.raises(ValueError, match="non-negative"):
        summarize_trade_returns([0.01], cost=-0.01)
