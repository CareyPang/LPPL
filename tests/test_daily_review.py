import json

import numpy as np
import pandas as pd

from research.data import daily_review as dr
from research.data import style_picks_guard as guard
from research.eval import short_term_types as t
from tests.test_short_term_styles import _bars, _frame

FLAT = [10.0] * 130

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
    assert a.loc[full.date.iloc[131], "streak"] == 2
    assert a.loc[full.date.iloc[131], "nlim"] == 0
    assert np.isnan(b.loc[day, "nlim"]) and np.isnan(b.loc[day, "x2"])


def _two_stocks():
    one = _bars(FLAT + [11.0, 12.1], "000001", opens=FLAT + [10.0, 12.1], name="一字")
    two = _bars(FLAT + [10.0, 11.0], "000002", opens=FLAT + [10.0, 10.2], name="换手")
    return pd.concat([one, two], ignore_index=True)


def test_top_pick_is_one_stock_and_open_board_variant_skips_one_word():
    bars = _two_stocks()
    asof = bars.date.max()
    rows = dr.features(bars, INDUSTRY, asof)
    chosen = dr.choose(rows, MODEL)
    assert list(chosen["Z1"].six) == ["000001"]
    assert list(chosen["Z2"].six) == ["000002"]
    assert len(chosen["E"]) == 0 and len(chosen["F"]) == 0


def test_new_cache_of_120_sessions_still_yields_picks_and_market_return():
    bars = _two_stocks()
    days = sorted(bars.date.unique())[-120:]
    rows = dr.features(bars[bars.date.isin(days)], INDUSTRY, days[-1])
    assert set(rows.six) == {"000001", "000002"}
    assert np.isfinite(rows.m20.iloc[0])
    short = _bars(FLAT[:70] + [10.0, 11.0], "000002", name="次新")
    both = pd.concat(
        [
            _two_stocks()[lambda b: b.code == "000001"],
            short.assign(date=lambda b: sorted(bars.date.unique())[-len(b) :]),
        ]
    )
    assert set(dr.features(both, INDUSTRY, days[-1]).six) == {"000001"}


def test_ledger_appends_once_fills_blanks_and_guard_rejects_rewrites(tmp_path):
    bars = _two_stocks()
    asof = bars.date.max()
    chosen = dr.choose(dr.features(bars, INDUSTRY, asof), MODEL)
    empty = pd.DataFrame(columns=dr.LEDGER_COLS)
    first = dr.update_ledger(empty, chosen, bars, asof)
    assert len(first) == 2 and first.next_limit.isna().all() and first.status.isna().all()
    assert len(dr.update_ledger(first, chosen, bars, asof)) == 2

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
    filled = dr.update_ledger(first, none, later, nxt[-1]).set_index("rule")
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
    rows = dr.features(bars, INDUSTRY, asof)
    chosen = dr.choose(rows, MODEL)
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
    payload = dr.build(rows, chosen, ledger, RESULT, asof, market)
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
