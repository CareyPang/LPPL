import json

import numpy as np
import pandas as pd

from research.data import daily_review as dr
from research.data import style_picks_guard as guard
from research.eval import limit_v2
from research.eval import short_term_types as t
from tests.test_short_term_styles import _bars, _frame

FLAT = [10.0] * 150

INDUSTRY = pd.DataFrame(
    {"code": ["000001", "000002"], "start": ["1991-01-01"] * 2, "ind": ["480101"] * 2}
)
MODEL = {
    k: {
        "coef": [0.0] * len(t.MODEL_COLS),
        "intercept": 0.0,
        "dev": {},
        "test": {},
        "test_years": {},
    }
    for k in ("all", "open")
}
MODEL["all"]["coef"][t.MODEL_COLS.index("oneword")] = 2.0
TOP5 = {"dev": {}, "test": {"hit": 0.1}, "test_years": {}}
MODEL["all"]["top5"] = TOP5
MODEL["first"] = {"coef": [0.0] * len(t.FIRST_COLS), "intercept": 0.0, "top5": TOP5}
MODEL["first"]["coef"][t.FIRST_COLS.index("touch")] = 2.0
RESULT = {
    "range": ["2014-11-03", "2026-12-14"], "sessions": 1, "cost": 0.003, "hold": 3, "segments": [],
    "types": [], "combos": {"tested": 0, "stable": []}, "regime": {"rule": "r", "rows": []},
    "limit_model": MODEL,
}  # fmt: skip


def _order(frame):
    return {d: i for i, d in enumerate(frame.date)}


def test_features_use_only_data_up_to_the_signal_day():
    closes = FLAT + [11.0, 12.1, 12.0, 11.9, 12.4]
    full = _frame(closes)
    cut = full.iloc[:-2]
    a = t.stock_features(full, _order(full), 60).set_index("date")
    b = t.stock_features(cut, _order(cut), 60).set_index("date")
    day = cut.date.iloc[-1]
    past = ["lim", "streak", "pstreak", "lastlim", "vr", "d5", "r20", "openret", "lowret", "amt"]
    for column in past:
        assert a.loc[day, column] == b.loc[day, column], column
    assert a.loc[full.date.iloc[151], "streak"] == 2
    assert a.loc[full.date.iloc[151], "nlim"] == 0
    assert np.isnan(b.loc[day, "nlim"]) and np.isnan(b.loc[day, "x2"])


V2_RESULT = {k: {"dev": {}, "test": {"hit": 0.1}, "train_to": "2025-12-30"} for k in "LS"}


def _stump(window, pool, column):
    """一棵只按一列分叉的树：该列大于 0.5 的分数高。"""
    rows, _ = limit_v2.extend(window)
    cols = list(limit_v2.X(rows, pool).columns)
    tree = {"f": [cols.index(column), 0, 0], "t": [0.5, 0, 0], "m": [0, 0, 0], "l": [1, 0, 0],
            "r": [2, 0, 0], "leaf": [0, 1, 1], "v": [0.0, -1.0, 1.0]}  # fmt: skip
    return {"cols": cols, "mu": [0.0] * len(cols), "sd": [1.0] * len(cols), "base": 0.0, "trees": [tree]}


def _choose(bars, industry, asof):
    window = dr.window_features(bars, industry, asof)
    model = {"L": _stump(window, "L", "oneword"), "S": _stump(window, "S", "touch")}
    cand, state = dr.candidate_rows(window, {"asof": window.date.min(), "codes": {}}, asof)
    assert state["asof"] == asof
    return window[window.date == asof].copy(), dr.choose(
        window[window.date == asof], MODEL, cand, model
    )


def _two_stocks():
    one = _bars(FLAT + [11.0, 12.1], "000001", opens=FLAT + [10.0, 12.1], name="一字")
    two = _bars(FLAT + [10.0, 11.0], "000002", opens=FLAT + [10.0, 10.2], name="换手")
    return pd.concat([one, two], ignore_index=True)


def test_top_pick_is_one_stock_and_open_board_variant_skips_one_word():
    bars = _two_stocks()
    asof = bars.date.max()
    rows, chosen = _choose(bars, INDUSTRY, asof)
    assert list(chosen["Z1"].six) == ["000001"]
    assert list(chosen["Z2"].six) == ["000002"]
    assert len(chosen["E"]) == 0 and len(chosen["F"]) == 0
    assert list(chosen["L5"].six) == ["000001", "000002"] and len(chosen["S5"]) == 0
    assert list(chosen["L5"]["style"]) == ["一字连板", "换手首板"]
    blank = dr.choose(rows, MODEL)
    assert len(blank["L5"]) == 0 and len(blank["S5"]) == 0 and len(blank["Z1"]) == 1


def test_window_uses_the_industry_in_effect_on_each_day():
    bars = _two_stocks()
    days = sorted(bars.date.unique())
    moved = pd.concat(
        [INDUSTRY, pd.DataFrame({"code": ["000002"], "start": [days[-1]], "ind": ["270101"]})]
    )
    window = dr.window_features(bars, moved, days[-1])
    two = window[window.six == "000002"].set_index("date").l2
    assert two[days[-2]] == "4801" and two[days[-1]] == "2701"
    assert set(dr.window_features(bars[bars.date < days[-1]], moved, days[-2]).l2) == {"4801"}


def test_candidates_are_skipped_when_the_history_state_does_not_connect():
    bars = _two_stocks()
    asof = bars.date.max()
    window = dr.window_features(bars, INDUSTRY, asof)
    for state in (None, {"asof": "2099-01-01", "codes": {}}, {"asof": "1990-01-01", "codes": {}}):
        assert dr.candidate_rows(window, state, asof)[0] is None


def test_first_board_candidates_exclude_sealed_stocks_and_rank_by_score():
    extra = [
        _bars(FLAT + [10.0, 10.5], "000003", name="炸板"),
        _bars(FLAT + [10.0, 10.5], "000004", name="普通"),
    ]
    extra[0].loc[extra[0].index[-1], "high"] = 11.0
    bars = pd.concat([_two_stocks(), *extra], ignore_index=True)
    industry = pd.DataFrame(
        {"code": [f"00000{i}" for i in range(1, 5)], "start": ["1991-01-01"] * 4, "ind": ["480101"] * 4}
    )
    asof = bars.date.max()
    _, chosen = _choose(bars, industry, asof)
    assert list(chosen["S5"].six) == ["000003", "000004"]
    assert list(chosen["S5"]["style"]) == ["炸板", "大涨未触板"]
    assert chosen["S5"].p.iloc[0] > chosen["S5"].p.iloc[1]
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen, bars, asof)
    days = dr.history(ledger, asof)
    assert [d["date"] for d in days] == [asof]
    assert [(x["rule"], x["code"]) for x in days[0]["picks"]] == [
        ("L5", "000001"), ("L5", "000002"), ("S5", "000003"), ("S5", "000004"),
    ]  # fmt: skip
    assert all(x["next_limit"] is None for x in days[0]["picks"])
    assert {x["version"] for x in days[0]["picks"]} == {limit_v2.VERSION}
    assert [x["style"] for x in days[0]["picks"]] == ["一字连板", "换手首板", "炸板", "大涨未触板"]
    assert set(ledger[ledger.rule == "Z1"].version) == {t.VERSION}
    last = bars[bars.date == asof]
    nxt = last.assign(date="2099-01-01", prev_close=last.close, open=last.close, low=last.close)
    nxt = nxt.assign(high=last.close * 1.1, close=last.close)
    filled = dr.update_ledger(ledger, {}, pd.concat([bars, nxt], ignore_index=True), "2099-01-01")
    picked = filled[filled.rule.isin(["L5", "S5"])]
    assert set(picked.next_limit) == {0.0} and set(picked.miss) == {"触板未封住"}
    assert filled[filled.rule == "Z1"].miss.isna().all()


def test_cache_window_covers_universe_and_market_return():
    from research.data import style_picks

    assert style_picks.BACKFILL > dr.MIN_DAYS + 20
    bars = _two_stocks()
    days = sorted(bars.date.unique())[-(dr.MIN_DAYS + 22) :]
    rows = dr.features(bars[bars.date.isin(days)], INDUSTRY, days[-1])
    assert set(rows.six) == {"000001", "000002"} and np.isfinite(rows.m20.iloc[0])


def test_ledger_appends_once_fills_blanks_and_guard_rejects_rewrites(tmp_path):
    bars = _two_stocks()
    asof = bars.date.max()
    _, chosen = _choose(bars, INDUSTRY, asof)
    empty = pd.DataFrame(columns=dr.LEDGER_COLS)
    first = dr.update_ledger(empty, chosen, bars, asof)
    assert len(first) == 4 and first.next_limit.isna().all() and first.status.isna().all()
    assert len(dr.update_ledger(first, chosen, bars, asof)) == 4

    nxt = pd.bdate_range(asof, periods=3)[1:].strftime("%Y-%m-%d")
    more = []
    for code, opens, closes in (
        ("000001", [13.31, 13.0], [13.31, 13.0]),
        ("000002", [11.2, 11.5], [11.5, 11.6]),
    ):
        last = bars[bars.code == code].iloc[-1]
        prev = last.close
        for d, o, c in zip(nxt, opens, closes, strict=True):
            more.append(
                {
                    **last.to_dict(),
                    "date": d,
                    "prev_close": prev,
                    "open": o,
                    "high": max(o, c),
                    "low": min(o, c),
                    "close": c,
                }
            )
            prev = c
    later = pd.concat([bars, pd.DataFrame(more)], ignore_index=True)
    none = {k: v.iloc[0:0] for k, v in chosen.items()}
    filled = dr.update_ledger(first, none, later, nxt[-1])
    assert filled[filled.rule == "L5"].set_index("code").next_limit.to_dict() == {
        "000001": 1, "000002": 0,
    }  # fmt: skip
    filled = filled[filled.rule.str[0] == "Z"].set_index("rule")
    first = first[first.rule.str[0] == "Z"]
    assert filled.loc["Z1", "status"] == "开盘涨停买不到" and filled.loc["Z1", "next_limit"] == 1
    assert filled.loc["Z2", "status"] == "已买入" and filled.loc["Z2", "next_limit"] == 0
    assert filled.loc["Z2", "entry_price"] == 11.2 and filled.loc["Z2", "r1"] == round(
        11.6 / 11.2 - 1, 5
    )
    stats = dr.forward(filled.reset_index(), "Z1")
    assert (stats["judged"], stats["hits"], stats["unbuyable"]) == (1, 1, 1)

    # 发布后重新读入再写出，文字必须一样，否则发布前的检查会拒绝
    def reread(f, path):
        f.to_csv(path, index=False)
        back = pd.read_csv(path, dtype=str).reindex(columns=dr.LEDGER_COLS)
        for column in ("entry_price", "r1", "r3", "r5", "score", "next_limit"):
            back[column] = pd.to_numeric(back[column], errors="coerce")
        dr.update_ledger(back, none, later, nxt[-1]).to_csv(path, index=False)
        return pd.read_csv(path, dtype=str, keep_default_na=False)

    published = filled.reset_index()[dr.LEDGER_COLS]
    published.to_csv(tmp_path / "a.csv", index=False)
    before = pd.read_csv(tmp_path / "a.csv", dtype=str, keep_default_na=False)
    assert guard.lost(before, reread(published, tmp_path / "b.csv")) == []

    def as_text(f):
        f = f.reset_index()
        return f.astype(object).where(f.notna(), "").astype(str)

    old, new = as_text(first.set_index("rule")), as_text(filled)
    assert guard.lost(old, new) == []
    changed = new.copy()
    changed.loc[changed.rule == "Z1", "score"] = "0.1"
    assert guard.lost(old, changed)
    assert guard.lost(old, new[new.rule != "Z2"])


def test_payload_rejects_other_dates_and_never_emits_nan():
    bars = _two_stocks()
    asof = bars.date.max()
    rows, chosen = _choose(bars, INDUSTRY, asof)
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen, bars, asof)
    market = {
        "asof": asof,
        "limit_pools": {
            "date": asof.replace("-", ""), "zt": 2, "zb": 0, "dt": 0,
            "zt_rows": [
                {"code": "000001", "name": "一字", "streak": 2, "amount": 1e8, "seal_fund": 5e7, "reason": "甲+乙"},
                {"code": "000002", "name": "换手", "streak": 1, "amount": 3e8, "seal_fund": None, "reason": "甲"},
            ],
        },
        "themes": {"tags": [{"tag": "甲", "codes": ["000001", "000002"]}, {"tag": "乙", "codes": ["000001"]}]},
        "board_flow": {"concept": [{"name": "X", "main_net": 2e9, "pct_chg": 1.0}, {"name": "Y", "main_net": None}]},
    }  # fmt: skip
    payload = dr.build(rows, chosen, ledger, RESULT, asof, market, None, V2_RESULT)
    json.dumps(payload, allow_nan=False)
    theme = payload["market"]["themes"]
    assert [x["tag"] for x in theme] == ["甲"]
    assert theme[0]["highest"]["code"] == "000001" and theme[0]["largest"]["code"] == "000002"
    assert payload["market"]["margin"] is None and payload["market"]["up"] is None
    assert payload["market"]["flow"]["concept"]["in"] == [{"name": "X", "net": 2e9, "pct": 1.0}]
    assert payload["rules"][0]["picks"][0]["reason"] == "甲+乙"
    stale = dr.build(rows, chosen, ledger, RESULT, asof, {**market, "asof": "2000-01-01"})
    assert stale["market"] is None and stale["rules"][0]["picks"][0]["reason"] is None
    assert stale["registered"] is None
    assert [c["key"] for c in payload["candidates"]] == ["L5", "S5"]
    assert payload["candidates"][1]["test"] == {"hit": 0.1} and payload["history"][0]["date"] == asof
    assert payload["limit_version"] == limit_v2.VERSION and stale["candidates"] is None
    l5 = next(r for r in payload["rules"] if r["key"] == "L5")
    assert l5["picks"][0]["style"] == "一字连板" and l5["forward"]["picked"] == 2


def test_l_r7_threshold_empty_day_risk_flags_and_x2_exit():
    bars = _two_stocks()
    asof = bars.date.max()
    window = dr.window_features(bars, INDUSTRY, asof)
    cand, _ = dr.candidate_rows(window, {"asof": window.date.min(), "codes": {}}, asof)
    v2_model = {"L": _stump(window, "L", "oneword"), "S": _stump(window, "S", "touch")}
    # 高门槛 0.99 强制空仓
    lbh_empty = {"version": limit_v2.LBH_VERSION, "threshold": 0.99, "max_picks": 3, "L_bh": v2_model["L"]}
    chosen_empty = dr.choose(window[window.date == asof], MODEL, cand, v2_model, lbh_empty)
    assert len(chosen_empty["L3"]) == 0
    # 正常门槛 0.265 选中符合阈值标的并产出 l_r7 块与风险标记
    lbh_ok = {"version": limit_v2.LBH_VERSION, "threshold": 0.265, "max_picks": 3, "L_bh": v2_model["L"]}
    chosen_ok = dr.choose(window[window.date == asof], MODEL, cand, v2_model, lbh_ok)
    assert len(chosen_ok["L3"]) >= 1
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen_ok, bars, asof)
    abnormal = {"asof": asof, "items": [{"code": "000001", "near": True, "triggered": False, "remaining_pp": 4.2}]}
    payload = dr.build(
        window[window.date == asof], chosen_ok, ledger, RESULT, asof, None, None, V2_RESULT, lbh_ok, abnormal, bars
    )
    assert payload["l_r7"] is not None and payload["l_r7"]["empty_day"] is False
    p0 = payload["l_r7"]["picks"][0]
    assert p0["abnormal_near"] is True and any("异动红线" in f for f in p0["risk_flags"])
    assert any("一字无量" in f for f in p0["risk_flags"])


def test_build_includes_market_regime_and_pullback_watch_with_dh_normalization():
    bars = _two_stocks()
    asof = bars.date.max()
    rows, chosen = _choose(bars, INDUSTRY, asof)
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen, bars, asof)
    dh_doc = {
        "date": "2026-12-25",
        "version": "dh-v1",
        "pool": 12,
        "D": [
            {
                "code": "sz.000908",
                "name": "石药景峰",
                "close": 4.72,
                "pct": -7.81,
                "cap": 42.4,
                "streak": 1,
                "gap_days": 3,
                "dscore": 9,
                "miss": ["c_small"],
                "limit_low": 4.6,
                "above20": True,
                "trend": True,
                "macd0": True,
                "flow1": 1.2e7,
            }
        ],
        "H": [
            {
                "code": "sz.002017",
                "name": "东信和平",
                "close": 21.0,
                "pct": 0.57,
                "cap": 127.0,
                "streak": 2,
                "gap_days": 1,
                "nl20": 4,
                "h_bt": True,
                "limit_low": 19.5,
                "above20": True,
                "trend": False,
                "macd0": True,
                "flow1": None,
            }
        ],
    }
    payload = dr.build(
        rows, chosen, ledger, RESULT, asof, None, None, V2_RESULT, bars=bars, dh_payload=dh_doc
    )
    json.dumps(payload, allow_nan=False)
    assert "market_regime" in payload and payload["market_regime"]["asof"] == asof
    pb = payload["pullback_watch"]
    assert pb["asof"] == asof
    assert "leaderlab_young" in pb and "mode_eval" in pb["leaderlab_young"]
    assert pb["dh"]["date"] == "2026-12-25"
    assert pb["dh"]["stale"] is (asof != "2026-12-25")
    assert pb["dh"]["D"][0]["code"] == "000908" and pb["dh"]["D"][0]["dscore"] == 9
    assert pb["dh"]["H"][0]["code"] == "002017" and pb["dh"]["H"][0]["nl20"] == 4


def test_l_r7_hard_veto_cross_checks_late_seal_abnormal_and_lhb_dump():
    one = _bars(FLAT + [11.0, 12.1], "000001", opens=FLAT + [10.0, 11.2], name="龙头甲")
    two = _bars(FLAT + [11.0, 12.1], "000002", opens=FLAT + [10.0, 11.2], name="跟风乙")
    three = _bars(FLAT + [11.0, 12.1], "000003", opens=FLAT + [10.0, 11.2], name="尾盘丙")
    bars = pd.concat([one, two, three], ignore_index=True)
    # 赋予充足成交额 (>= 5亿) 且同业 3 家共振，隔离单一否决因子
    bars["amount"] = 5.0e8
    bars["volume"] = 5.0e7
    asof = bars.date.max()
    ind = pd.DataFrame({"code": ["000001", "000002", "000003"], "start": ["1991-01-01"] * 3, "ind": ["480101"] * 3})
    window = dr.window_features(bars, ind, asof)
    cand, _ = dr.candidate_rows(window, {"asof": window.date.min(), "codes": {}}, asof)
    v2_model = {"L": _stump(window, "L", "streak"), "S": _stump(window, "S", "touch")}
    lbh_ok = {"version": limit_v2.LBH_VERSION, "threshold": 0.265, "max_picks": 3, "L_bh": v2_model["L"]}
    chosen = dr.choose(window[window.date == asof], MODEL, cand, v2_model, lbh_ok)
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen, bars, asof)

    market = {
        "asof": asof,
        "limit_pools": {
            "date": asof.replace("-", ""),
            "zt": 3,
            "zb": 0,
            "dt": 0,
            "zt_rows": [
                {"code": "000001", "name": "龙头甲", "streak": 2, "amount": 5e8, "first_seal": "09:35:10", "reason": "网安"},
                {"code": "000002", "name": "跟风乙", "streak": 2, "amount": 5e8, "first_seal": "10:12:00", "reason": "网安"},
                {"code": "000003", "name": "尾盘丙", "streak": 2, "amount": 5e8, "first_seal": "14:51:35", "reason": "网安"},
            ],
        },
    }
    lhb_doc = {
        "asof": asof,
        "strategy": {"caution_orange": [], "escape_red": []},
        "youzi": [{"alias": "彩田路", "chips": [{"side": "out", "code": "000002", "amount": 17190000}]}],
    }
    payload = dr.build(
        window[window.date == asof],
        chosen,
        ledger,
        RESULT,
        asof,
        market=market,
        v2_result=V2_RESULT,
        lbh_model=lbh_ok,
        bars=bars,
        lhb_payload=lhb_doc,
    )
    r7 = payload["l_r7"]
    assert [p["code"] for p in r7["clean_picks"]] == ["000001"]
    veto_by_code = {p["code"]: p["veto_reasons"] for p in r7["vetoed_picks"]}
    assert any("彩田路净卖1719万" in x for x in veto_by_code["000002"])
    assert any("14:30后尾盘偷袭板" in x for x in veto_by_code["000003"])
    assert "win_mode" in r7["dual_modes"] and "x2_mode" in r7["dual_modes"]


def test_l_r7_early_brake_clean_seal_utility_and_lhb_positive_resonance():
    one = _bars(FLAT + [11.0, 12.1], "000001", opens=FLAT + [10.0, 11.4], name="共振真龙")
    two = _bars(FLAT + [11.0, 12.1], "000002", opens=FLAT + [10.0, 11.4], name="共振小弟")
    bars = pd.concat([one, two], ignore_index=True)
    bars["amount"] = 6.0e8
    bars["volume"] = 5.0e7
    asof = bars.date.max()
    ind = pd.DataFrame({"code": ["000001", "000002"], "start": ["1991-01-01"] * 2, "ind": ["480101"] * 2})
    window = dr.window_features(bars, ind, asof)
    cand, _ = dr.candidate_rows(window, {"asof": window.date.min(), "codes": {}}, asof)
    v2_model = {"L": _stump(window, "L", "streak"), "S": _stump(window, "S", "touch")}
    lbh_ok = {"version": limit_v2.LBH_VERSION, "threshold": 0.265, "max_picks": 3, "L_bh": v2_model["L"]}
    chosen = dr.choose(window[window.date == asof], MODEL, cand, v2_model, lbh_ok)
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen, bars, asof)

    # 涨停 30 家 / 炸板 25 家 -> 炸板率 45.5% >= 40%，触发打板退潮早刹预警（但未触发 G1 宽度硬停手）
    market = {
        "asof": asof,
        "limit_pools": {
            "date": asof.replace("-", ""),
            "zt": 30,
            "zb": 25,
            "dt": 3,
            "zt_rows": [
                {"code": "000001", "name": "共振真龙", "streak": 2, "amount": 6e8, "first_seal": "09:42:00", "reason": "网安"},
            ],
        },
    }
    lhb_doc = {
        "asof": asof,
        "strategy": {
            "picks": [{"code": "000001", "name": "共振真龙", "caitian_combo": True, "caitian_pick": True, "net": 95000000}],
            "caution_orange": [],
            "escape_red": [],
        },
        "youzi": [],
    }
    payload = dr.build(
        window[window.date == asof],
        chosen,
        ledger,
        RESULT,
        asof,
        market=market,
        v2_result=V2_RESULT,
        lbh_model=lbh_ok,
        bars=bars,
        lhb_payload=lhb_doc,
    )
    json.dumps(payload, allow_nan=False)
    assert payload["market_regime"]["early_brake"] is True
    assert payload["market_regime"]["bomb_rate"] == round(25 / 55, 4)
    r7 = payload["l_r7"]
    assert r7["early_brake"] is True
    assert r7["lr9_picks"] == []  # 炸板率 >= 40% 触发早刹时 L-R9 精选自动空仓停手
    p0 = next(p for p in r7["clean_picks"] if p["code"] == "000001")
    assert p0["lhb_resonance"] == "★ 龙头×彩田合体共振"
    assert p0["clean_seal"] is True
    assert p0["utility_score"] is not None
    assert any("龙头×彩田合体共振" in tag for tag in p0["conviction_tags"])
    assert any("低振幅干净板" in tag for tag in p0["conviction_tags"])

    # 当炸板率 < 40%（如涨停 45 家 / 炸板 10 家 = 18.2%）时，满足效用门槛与低振幅的标的进入 lr9_picks（最多 2 只）
    calm_market = {
        **market,
        "limit_pools": {**market["limit_pools"], "zt": 45, "zb": 10},
    }
    calm_payload = dr.build(
        window[window.date == asof],
        chosen,
        ledger,
        RESULT,
        asof,
        market=calm_market,
        v2_result=V2_RESULT,
        lbh_model=lbh_ok,
        bars=bars,
        lhb_payload=lhb_doc,
        utility_model={
            "p75_threshold": -1.0,
            "p82_threshold": -0.5,
            "model": payload["l_r7"] and json.loads((dr.V2_DIR / "model_utility.json").read_text(encoding="utf-8"))["model"],
        },
    )
    assert calm_payload["l_r7"]["early_brake"] is False
    assert len(calm_payload["l_r7"]["lr9_picks"]) >= 1
    assert calm_payload["l_r7"]["lr9_picks"][0]["lr9_clean_pass"] is True




