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


def test_reason_cards_state_facts_and_leave_missing_parts_empty():
    from research.data import pick_cards

    bars = _two_stocks()
    asof = bars.date.max()
    window = dr.window_features(bars, INDUSTRY, asof)
    model = {"L": _stump(window, "L", "oneword"), "S": _stump(window, "S", "touch")}
    cand, _ = dr.candidate_rows(window, {"asof": window.date.min(), "codes": {}}, asof)
    rows = window[window.date == asof].copy()
    chosen = dr.choose(rows, MODEL, cand, model)
    ledger = dr.update_ledger(pd.DataFrame(columns=dr.LEDGER_COLS), chosen, bars, asof)
    market = {
        "asof": asof,
        "limit_pools": {
            "date": asof.replace("-", ""),
            "zt_rows": [
                {"code": "000001", "streak": 2, "first_seal": "09:25:00", "seal_fund": 5e7, "reason": "甲+乙"},
                {"code": "000002", "streak": 1, "first_seal": "10:00:00", "seal_fund": None, "reason": "甲"},
            ],
        },
        "themes": {"tags": [{"tag": "甲", "codes": ["000001", "000002"]}, {"tag": "乙", "codes": ["000001"]}]},
        "dragon_tiger": {"date": "2000-01-01", "top_buy": [{"code": "000001", "net": 1.0}]},
    }  # fmt: skip
    named = {"000001": {"kinds": ["并购重组"], "news": [{"id": "9", "time": f"{asof} 10:00", "title": "标题"}]}}
    payload = dr.build(rows, chosen, ledger, RESULT, asof, market, None, V2_RESULT, cand, model, named)
    json.dumps(payload, allow_nan=False)
    picks = {p["code"]: p["card"] for p in next(r for r in payload["rules"] if r["key"] == "L5")["picks"]}
    one, two = picks["000001"], picks["000002"]
    assert [(x["tag"], x["role"]) for x in one["theme"]["tags"]] == [("甲", "最先封板"), ("乙", "题材内唯一涨停")]
    assert two["theme"]["tags"][0]["role"] == "跟随"
    assert one["news"][0]["url"].endswith("/9") and two["news"] == [] and one["news_kinds"] == ["并购重组"]
    assert one["money"]["seal_fund"] == 5e7 and two["money"]["seal_fund"] is None
    assert one["money"]["dragon_tiger"] is None and "dragon_tiger" in one["missing"]  # 日期对不上的龙虎榜不用
    assert one["model"]["rank"] == 1 and one["model"]["drivers"][0]["key"] == "seal"
    assert two["model"]["drivers"] == []
    assert one["next_limit_price"] == pick_cards.limit_price(float(chosen["L5"].close.iloc[0]))
    assert pick_cards.limit_price(2.18) == 2.40 and pick_cards.limit_price(9.55) == 10.51
    assert payload["plan"]["backtested"] is False and payload["plan"]["frozen_for"] == asof
    assert payload["rules"][0]["picks"][0]["card"] is None  # 只有两份候选名单有理由卡
    bare = dr.build(rows, chosen, ledger, RESULT, asof, None, None, V2_RESULT, cand, model, None)
    card = next(r for r in bare["rules"] if r["key"] == "L5")["picks"][0]["card"]
    assert card["theme"] is None and card["news"] is None and card["money"]["seal_fund"] is None
    assert {"market", "news", "notice"} <= set(card["missing"])


def test_broken_board_draft_takes_highest_prior_streak_and_excludes_sealed_stocks():
    from research.eval import broken_board

    rows = pd.DataFrame(
        {
            "date": ["d"] * 5, "six": list("abcde"), "pstreak": [3, 2, 2, 1, 4], "amt": [1.0, 5.0, 9.0, 9.0, 1.0],
            "lim": [False, False, False, False, True], "isdn": [False] * 5, "pct": [0.1, 0.1, 0.1, 0.1, 0.1],
        }
    )  # fmt: skip
    assert list(broken_board.top(rows, 2).six) == ["a", "c"]
    assert dr.version("R") == broken_board.VERSION and "不是任何人的原始规则" in dr.RULES["R"]["signal"]
