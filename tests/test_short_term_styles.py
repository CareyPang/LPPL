import numpy as np
import pandas as pd

from research.eval import short_term_styles as m


def _frame(closes, code="sz.000001", opens=None, highs=None, lows=None, amount=2e9):
    closes = np.array(closes, dtype=float)
    dates = pd.bdate_range("2015-01-05", periods=len(closes)).strftime("%Y-%m-%d")
    pre = np.r_[closes[0], closes[:-1]]
    opens = pre.copy() if opens is None else np.array(opens, dtype=float)
    highs = np.maximum(opens, closes) if highs is None else np.array(highs, dtype=float)
    lows = np.minimum(opens, closes) if lows is None else np.array(lows, dtype=float)
    return pd.DataFrame(
        {
            "date": dates,
            "code": code,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "preclose": pre,
            "volume": 1,
            "amount": amount,
            "tradestatus": 1,
            "isST": 0,
        }
    )


def _signals(frame):
    return m.signals_from_frames([frame]).set_index("date")


FLAT = [10.0] * 70


def test_board_relay_buys_at_limit_price_and_skips_one_word_boards():
    # 第 70 天首板，第 71 天触板后炸板（收 11.5），第 72 天收 12.0
    frame = _frame(FLAT + [11.0, 11.5, 12.0])
    frame.loc[71, "high"] = 12.1
    s = _signals(frame)
    day = frame.date[71]
    assert bool(s.sig_a[day])
    assert not s.limit[day]
    assert np.isclose(s.a_ret[day], 12.0 / 12.1 - 1, atol=1e-6)
    assert not bool(s.sig_a[frame.date[70]])

    one_word = _frame(FLAT + [11.0, 12.1, 12.0], opens=FLAT + [10.0, 12.1, 12.1])
    assert not bool(_signals(one_word).sig_a[one_word.date[71]])


def test_break_gamble_and_rebound_confirmation():
    # 两连板 → 断板收阴 → 次日重新涨停并收复
    closes = FLAT + [11.0, 12.1, 11.5, 12.65, 12.8, 12.9]
    frame = _frame(closes)
    s = _signals(frame)
    broke, back = frame.date[72], frame.date[73]
    assert bool(s.sig_c[broke]) and not bool(s.sig_d[broke])
    assert bool(s.sig_d[back]) and not bool(s.sig_c[back])
    # C：次日开盘 11.5 买入，再下一日收盘 12.8 卖出
    assert np.isclose(s.r1[broke], 12.8 / 11.5 - 1, atol=1e-6)

    # 断板当天跌停的不算；反包没有收复最后一个连板日收盘价的不算
    down = _frame(FLAT + [11.0, 12.1, 10.89, 11.98, 12.0, 12.0])
    sd = _signals(down)
    assert not bool(sd.sig_c[down.date[72]])
    assert not bool(sd.sig_d[down.date[73]])


def test_break_after_single_board_is_not_a_signal():
    frame = _frame(FLAT + [11.0, 10.8, 11.88, 11.9, 11.9])
    s = _signals(frame)
    assert not s.sig_c.any() and not s.sig_d.any()


def test_suspension_breaks_the_chain():
    frame = _frame(FLAT + [11.0, 12.1, 11.5, 12.0, 12.0])
    other = _frame(FLAT + [10.0] * 6, code="sz.000002")
    gap = frame.drop(index=71).reset_index(drop=True)
    gap.loc[71, "preclose"] = 11.0
    rows = m.signals_from_frames([gap, other])
    assert not rows[rows.code == "sz.000001"].sig_c.any()


def test_pullback_needs_runup_limit_day_and_first_touch_of_ma10():
    rise = [10.0, 11.0, 12.1, 13.0, 14.0, 15.0]
    drift = [14.9, 14.8, 14.7, 14.6, 14.5, 14.0, 13.9]
    closes = FLAT + rise + drift
    frame = _frame(closes)
    s = _signals(frame)
    hits = s.index[s.shape_b]
    assert len(hits) == 1
    i = list(frame.date).index(hits[0])
    ma10 = np.mean(closes[i - 9 : i + 1])
    assert frame.low[i] <= ma10
    assert all(frame.low[j] > np.mean(closes[j - 9 : j + 1]) for j in range(76, i))

    small = _signals(_frame(closes, amount=5e8))
    assert not small.shape_b.any()
    no_limit = _signals(_frame(FLAT + [10.0, 10.9, 11.8, 12.8, 13.9, 15.0] + drift))
    assert not no_limit.shape_b.any()


def test_capacity_rank_keeps_top_three_per_industry():
    rows = pd.DataFrame(
        {
            "date": "2020-01-02",
            "code": list("abcde"),
            "l2": ["x"] * 4 + ["y"],
            "eligible": True,
            "amt20": [5e9, 4e9, 3e9, 2e9, 2e9],
            "shape_b": True,
        }
    )
    out = m.add_capacity(rows)
    assert list(out.sig_b) == [True, True, True, False, True]
    assert out.sig_b_loose.all()


def test_judge_requires_positive_excess_in_every_segment():
    days = pd.bdate_range("2015-01-05", "2026-11-27").strftime("%Y-%m-%d")
    rng = np.random.default_rng(0)
    good = pd.Series(0.01 + rng.normal(0, 0.01, len(days)), index=days)
    assert m.judge(good, good)["verdict"] == "可以参与"
    thin = good - 0.008
    assert m.judge(good, thin)["verdict"] == "有超额但扣成本后不赚钱"
    flipped = good.copy()
    flipped[flipped.index >= "2022-01-01"] -= 0.03
    assert m.judge(flipped, flipped)["verdict"] == "没有可分辨的超额"
    assert m.judge(good.iloc[:100], good.iloc[:100])["verdict"] == "没有可分辨的超额"


def _bars(closes, code="000001", opens=None, name="甲"):
    f = _frame(closes, opens=opens)
    return pd.DataFrame(
        {
            "date": f.date,
            "market": "sz",
            "code": code,
            "name": name,
            "prev_close": f.preclose,
            "open": f.open,
            "high": f.high,
            "low": f.low,
            "close": f.close,
            "volume": 1,
            "amount": 2e9,
        }
    )


def test_daily_ledger_appends_once_and_only_fills_blanks():
    from research.data import style_picks as sp

    closes = FLAT + [11.0, 12.1, 11.5, 12.0, 12.6, 12.6, 12.6, 12.6, 12.6]
    bars = _bars(closes)
    industry = pd.DataFrame(
        {"code": ["000001"], "start": ["1991-01-01"], "ind": ["480101"], "l2": ["银行"]}
    )
    day = bars.date[72]
    upto = bars[bars.date <= day]
    picks = sp.select(upto, industry, day)
    assert bool(picks.sig_c.iloc[0]) and picks.stock_name.iloc[0] == "甲"
    empty = pd.DataFrame(columns=sp.LEDGER_COLS)
    first = sp.update_ledger(empty, picks, upto, day)
    assert list(first.rule) == ["C"] and pd.isna(first.status[0])
    again = sp.update_ledger(first, picks, upto, day)
    assert len(again) == 1

    later = bars[bars.date <= bars.date[74]]
    filled = sp.update_ledger(
        again, sp.select(later, industry, bars.date[74]), later, bars.date[74]
    )
    row = filled[filled.rule == "C"].iloc[0]
    assert row.status == "已买入" and row.entry_price == 11.5
    assert np.isclose(row.r1, 12.6 / 11.5 - 1, atol=1e-4)
    assert pd.isna(row.r3)
    # 已写入的买入价和结果不会被后来的数据改写
    changed = bars.copy()
    changed.loc[73, "open"] = 11.0
    kept = sp.update_ledger(
        filled, sp.select(changed, industry, changed.date.max()), changed, changed.date.max()
    )
    row = kept[kept.rule == "C"].iloc[0]
    assert row.entry_price == 11.5 and np.isclose(row.r1, 12.6 / 11.5 - 1, atol=1e-4)
    assert np.isfinite(row.r3)
    stats = sp.ledger_stats(kept, "C")
    assert stats["late"] == 0 and kept.recorded[0] == day
    assert sp.update_ledger(empty, picks, upto, day, "2099-01-01").recorded[0] == "2099-01-01"
    assert stats["picked"] == 1 and stats["completed"] == 1 and stats["win_rate_net"] == 1.0


def test_open_at_limit_is_recorded_as_unbuyable():
    from research.data import style_picks as sp

    closes = FLAT + [11.0, 12.1, 11.5, 12.65, 12.65]
    bars = _bars(closes, opens=FLAT + [10.0, 11.0, 12.1, 12.65, 12.65])
    out = sp.outcomes(bars, "000001", bars.date[72], "C")
    assert out == {"status": "开盘涨停买不到", "entry_date": bars.date[73]}


def test_publish_guard_rejects_dropped_or_rewritten_rows():
    from research.data import style_picks_guard as guard

    cols = guard.KEY + guard.FROZEN
    old = pd.DataFrame(
        [
            [
                "2026-12-18",
                "C",
                "v",
                "000001",
                "甲",
                "次日开盘价",
                "",
                "",
                "",
                "",
                "",
                "",
                "2026-12-18",
            ]
        ],
        columns=cols,
    )
    filled = old.assign(entry_date="2026-12-21", entry_price="11.5", status="已买入", r1="0.01")
    extra = pd.concat([filled, filled.assign(code="000002")], ignore_index=True)
    assert guard.lost(old, extra) == []
    assert guard.lost(filled, extra.assign(r1="0.02"))[0].startswith("改写")
    assert guard.lost(extra, filled) == ["缺少 2026-12-18/C/v/000002"]


def test_streak_restarts_after_suspension_and_missed_sessions_are_listed():
    from research.data import style_picks as sp

    frame = _frame(FLAT + [11.0, 12.1, 13.31, 13.0])
    order = {d: i for i, d in enumerate(frame.date)}
    order[frame.date[72]] += 1  # 第二个涨停和第三个涨停之间停牌一天
    order[frame.date[73]] += 1
    out = m.stock_signals(frame, order)
    assert list(out.streak[70:73]) == [1, 2, 1]
    assert not out.sig_c[73]

    bars = pd.DataFrame({"date": ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]})
    ledger = pd.DataFrame({"signal_date": ["2026-12-15"]})
    assert sp.missed_sessions(ledger, bars, "2026-12-18") == ["2026-12-16", "2026-12-17"]
    assert sp.missed_sessions(ledger.iloc[:0], bars, "2026-12-18") == []


def test_context_groups_reasons_and_seats_and_rejects_other_dates() -> None:
    from research.data import style_picks as sp

    market = {
        "asof": "2026-12-18",
        "generated_at": "2026-12-18T08:09:00+00:00",
        "sources": {"hot_ths": {"fetched_at": "2026-12-18T08:05:00+00:00"}},
        "limit_pools": {
            "date": "20261218",
            "break_rate": 0.25,
            "zt_rows": [
                {
                    "code": "000001",
                    "name": "甲",
                    "reason": "核电+央企",
                    "industry": "电力",
                    "seal_fund": 2e7,
                    "amount": 1e8,
                    "first_seal": "09:31:00",
                    "break_times": 0,
                    "zt_days": 2,
                    "zt_ct": 2,
                },
                {
                    "code": "000002",
                    "name": "乙",
                    "reason": "央企",
                    "industry": "电力",
                    "seal_fund": 1e7,
                    "amount": 1e8,
                },
            ],
            "zb_rows": [{"code": "000003", "name": "丙", "industry": "电力", "break_times": 3}],
        },
        "hot": {"ths": [{"code": "000001", "rank": 4}, {"code": "600000", "rank": 9}]},
    }
    lhb = {
        "asof": "2026-12-18",
        "seats": [
            {"kind": "institution", "trades": [{"code": "000001", "side": "out", "amount": 3e6}]},
            {
                "kind": "dept",
                "alias": "某游资",
                "trades": [
                    {"code": "000001", "side": "in", "amount": 5e6},
                    {"code": "000001", "side": "in", "amount": 9e6, "list": "multi"},
                    {"code": "000009", "side": "in", "amount": 7e6, "list": "multi"},
                ],
            },
        ],
    }
    ctx = sp.context(market, lhb, "2026-12-18")
    a = ctx["stocks"]["000001"]
    assert a["themes"][0] == {"tag": "央企", "n": 2, "peers": ["乙"]}
    assert a["seal_ratio"] == 0.2 and a["industry_sealed"] == 2 and a["hot_ths"] == 4
    assert ctx["stocks"]["600000"] == {"hot_ths": 9, "hot_at": "2026-12-18 16:05"}
    assert ctx["stocks"]["000009"]["lhb"]["list"] == "multi"
    assert ctx["stocks"]["000009"]["lhb"]["buy"] == 7000000
    assert a["lhb"] == {
        "list": "single",
        "buy": 5000000,
        "sell": 3000000,
        "net": 2000000,
        "inst_net": -3000000,
        "named": [{"alias": "某游资", "side": "in", "amount": 5000000}],
    }
    assert ctx["stocks"]["000003"]["pool"] == "炸板" and ctx["stocks"]["000003"]["reason"] == []
    assert ctx["day"]["seal_ratio_median"] == 0.15 and ctx["day"]["themes"][0]["tag"] == "央企"
    stale = sp.context(market, lhb, "2026-12-21")
    assert stale == {"day": None, "stocks": {}}
