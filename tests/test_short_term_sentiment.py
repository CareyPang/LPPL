import numpy as np
import pandas as pd

from research.eval import short_term_sentiment as m


def _frame(closes, code="sz.000001", opens=None, highs=None, amount=1.0, start="2015-01-05"):
    closes = np.array(closes, dtype=float)
    dates = pd.bdate_range(start, periods=len(closes)).strftime("%Y-%m-%d")
    pre = np.r_[closes[0], closes[:-1]]
    opens = pre if opens is None else np.array(opens, dtype=float)
    highs = np.maximum(opens, closes) if highs is None else np.array(highs, dtype=float)
    return pd.DataFrame(
        {
            "date": dates,
            "code": code,
            "open": opens,
            "high": highs,
            "low": np.minimum(opens, closes),
            "close": closes,
            "preclose": pre,
            "volume": 1,
            "amount": amount,
            "tradestatus": 1,
            "isST": 0,
        }
    )


def test_limit_rules_follow_the_board_and_date():
    assert m.limit_pct("sz.300502", "2020-08-21") == 0.10
    assert m.limit_pct("sz.300502", "2020-08-24") == 0.20
    assert m.limit_pct("sh.688001", "2019-08-01") == 0.20
    assert m.limit_prices(10.05, 0.10) == (11.06, 9.05)


def test_streak_break_and_next_day_returns():
    closes = [10.0] * 70 + [11.0, 12.1, 12.0, 12.6, 12.0, 12.0, 12.0, 12.0, 12.0, 12.0]
    frame = _frame(closes)
    frame.loc[72, "high"] = 13.31
    rows = m.stock_rows(frame).set_index("date")
    d = frame.date

    assert list(rows.loc[d[70] : d[72], "streak"]) == [1, 2, 0]
    assert bool(rows.loc[d[72], "broke"]) and not rows.loc[d[72], "limit"]
    assert bool(rows.loc[d[72], "prev_limit"]) and rows.loc[d[72], "prev_streak"] == 2
    # D=70：D+1 开盘 11.0（= D 收盘，不是涨停价），D+2 收盘 12.0
    assert bool(rows.loc[d[70], "buyable"])
    assert abs(rows.loc[d[70], "r1"] - (12.0 / 11.0 - 1)) < 1e-9
    assert abs(rows.loc[d[70], "r3"] - (12.0 / 11.0 - 1)) < 1e-9


def test_open_at_limit_next_day_is_not_buyable_and_first_60_rows_are_not_eligible():
    closes = [10.0] * 70 + [11.0, 12.1] + [12.1] * 10
    frame = _frame(closes)
    frame.loc[71, "open"] = 12.1
    rows = m.stock_rows(frame).set_index("date")

    assert not rows.loc[frame.date[70], "buyable"]
    assert not rows.loc[frame.date[59], "eligible"] and rows.loc[frame.date[60], "eligible"]


def test_industry_is_taken_as_of_the_signal_date():
    rows = pd.DataFrame({"date": ["2015-01-05", "2021-08-02"], "code": ["sz.000001"] * 2})
    hist = pd.DataFrame(
        {
            "code": ["000001", "000001"],
            "start": ["1991-04-03", "2021-07-30"],
            "ind": ["440101", "480301"],
        }
    )
    out = m.attach_industry(rows, hist)

    assert list(out.l2) == ["4401", "4803"] and list(out.code) == ["sz.000001"] * 2


def _role_day(n_flat=6):
    base = dict(
        date="2020-01-02",
        l2="2701",
        eligible=True,
        buyable=True,
        r1=0.0,
        r3=0.0,
        r5=0.0,
        stuck1=False,
        amount=1.0,
    )
    stocks = [
        dict(base, code="a", limit=True, streak=3, ret=0.10, r1=0.05),
        dict(base, code="b", limit=True, streak=1, ret=0.10, r1=0.02, amount=5.0),
        dict(base, code="c", limit=True, streak=1, ret=0.10, r1=0.01),
        dict(base, code="d", limit=False, streak=0, ret=0.06, r1=0.03, amount=9.0),
    ]
    stocks += [
        dict(base, code=f"f{i}", limit=False, streak=0, ret=0.0, r1=-0.01) for i in range(n_flat)
    ]
    return pd.DataFrame(stocks)


def test_roles_leader_core_follower_against_same_industry_control():
    roles = m.role_rows(_role_day()).set_index("code")

    assert dict(roles.role) == {"a": "leader", "d": "core", "b": "follower", "c": "follower"}
    assert abs(roles.loc["a", "x1"] - 0.06) < 1e-12


def test_roles_need_five_controls_and_three_limit_ups():
    assert m.role_rows(_role_day(n_flat=4)).empty
    day = _role_day()
    day.loc[day.code == "c", ["limit", "streak", "ret"]] = [False, 0, 0.0]
    assert m.role_rows(day).empty


def test_bootstrap_difference_and_verdict_need_the_same_sign_in_every_segment():
    days = pd.bdate_range("2015-01-05", "2026-11-27").strftime("%Y-%m-%d")
    rng = np.random.default_rng(0)
    a = pd.Series(0.01 + rng.normal(0, 0.01, len(days)), index=days)[::2]
    b = pd.Series(rng.normal(0, 0.01, len(days)), index=days)[1::2]
    test = m.boot_mean_diff(a, b, m.LEVEL)
    out = m.verdict(test, {"high": a, "low": b}, {"high": 200, "low": 200}, ["high"], diff=True)
    assert test["ci"][0] > 0 and out["distinguishable"]

    flipped = a.copy()
    flipped[flipped.index >= "2022-01-01"] -= 0.03
    out = m.verdict(
        m.boot_mean_diff(flipped, b, m.LEVEL),
        {"high": flipped, "low": b},
        {"high": 200, "low": 200},
        ["high"],
        diff=True,
    )
    assert not out["distinguishable"]

    assert m.tradable_side(a)["net_positive"] and not m.tradable_side(b)["net_positive"]


def test_leader_broke_day_and_sentiment_readings():
    flat = [10.0] * 62
    lead = flat + [11.0, 12.1, 13.31, 14.64, 16.1, 16.0] + [16.0] * 8  # 5 连板后断板
    keep = flat + [10.0] * 4 + [11.0, 12.1] + [12.1] * 8  # 断板日仍涨停
    frames = [
        m.stock_rows(_frame(lead, "sz.000001", start="2015-01-05")),
        m.stock_rows(_frame(keep, "sz.000002", start="2015-01-05")),
    ]
    frames += [
        m.stock_rows(_frame(flat + [10.0] * 14, f"sz.0000{i}", start="2015-01-05"))
        for i in range(10, 16)
    ]
    sent, _ = m.daily_tables(pd.concat(frames, ignore_index=True))
    d = _frame(lead).date

    assert sent.loc[d[67], "prev_max_streak"] == 5 and bool(sent.loc[d[67], "leader_broke"])
    assert not sent.loc[d[66], "leader_broke"] and not sent.loc[d[66], "height_day"]
    assert sent.loc[d[67], "promote_rate"] == 0.5
    assert sent.loc[d[66], "n_limit"] == 2 and sent.loc[d[66], "break_rate"] == 0


def test_suspension_breaks_yesterday_and_next_day_alignment():
    closes = [10.0] * 70 + [11.0] * 14
    stopped = _frame(closes, "sz.000001")
    stopped.loc[71, "tradestatus"] = 0  # 涨停次日停牌一天
    full = _frame([10.0] * 84, "sz.000002")
    rows = pd.concat([m.stock_rows(stopped), m.stock_rows(full)], ignore_index=True)
    out = m.align_calendar(rows)
    d = full.date
    a = out[out.code == "sz.000001"].set_index("date")
    b = out[out.code == "sz.000002"].set_index("date")

    assert bool(rows[(rows.code == "sz.000001") & (rows.date == d[72])].prev_limit.iloc[0])
    assert not a.loc[d[72], "prev_limit"] and a.loc[d[72], "prev_streak"] == 0
    assert not a.loc[d[70], "buyable"] and bool(a.loc[d[72], "buyable"])
    assert bool(b.loc[d[70], "buyable"])


def test_suspended_leader_still_sets_the_height_and_counts_as_broken():
    flat = [10.0] * 62
    lead = flat + [11.0, 12.1, 13.31, 14.64, 16.1] + [16.1] * 9
    stopped = _frame(lead, "sz.000001")
    stopped.loc[67, "tradestatus"] = 0  # 5 连板后停牌
    frames = [m.stock_rows(stopped)]
    frames += [m.stock_rows(_frame(flat + [10.0] * 14, f"sz.0000{i}")) for i in range(10, 16)]
    sent, _ = m.daily_tables(m.align_calendar(pd.concat(frames, ignore_index=True)))
    d = _frame(lead).date

    assert sent.loc[d[67], "prev_max_streak"] == 5 and bool(sent.loc[d[67], "leader_broke"])
    assert sent.loc[d[68], "prev_max_streak"] == 0 and not sent.loc[d[68], "leader_broke"]


def test_sentiment_ranks_use_readings_before_the_signal_window():
    rows = pd.concat(
        [
            m.stock_rows(_frame([10.0] * 400, f"sz.0000{i}", start="2013-10-08"))
            for i in range(10, 13)
        ],
        ignore_index=True,
    )
    sent, _ = m.daily_tables(rows)

    assert sent.index.min() >= m.START
    assert (sent.n_limit_state != "na").any()


def test_last_signal_day_keeps_buys_whose_next_session_is_after_the_window():
    frame = _frame([10.0] * 100, start="2026-08-03")
    rows = m.align_calendar(m.stock_rows(frame))

    assert rows.date.max() == m.END
    assert bool(rows.set_index("date").loc[m.END, "buyable"])
