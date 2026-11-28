import numpy as np
import pandas as pd

from research.eval import limit_up_rebound as m


def _frame(closes, opens=None, code="sz.000001"):
    closes = np.array(closes, dtype=float)
    dates = pd.bdate_range("2015-01-05", periods=len(closes)).strftime("%Y-%m-%d")
    pre = np.r_[closes[0], closes[:-1]]
    return pd.DataFrame(
        {
            "date": dates, "code": code, "open": pre if opens is None else opens,
            "close": closes, "preclose": pre, "volume": 1, "tradestatus": 1, "isST": 0,
        }
    )


def test_limit_rules_follow_the_board_and_date():
    assert m.limit_pct("sz.300502", "2020-08-21") == 0.10
    assert m.limit_pct("sz.300502", "2020-08-24") == 0.20
    assert m.limit_pct("sh.688001", "2019-08-01") == 0.20
    assert m.limit_price(10.05, 0.10) == 11.06


def test_first_limit_up_after_a_halving_is_one_event_bought_at_next_open():
    closes = [100.0] * 260 + [40.0] * 70 + [44.0] + [44.0] * 5 + [48.4] + [50.0] * 30
    rows = m.stock_rows(_frame(closes))
    events = rows[rows.event]

    assert list(events.date) == [_frame(closes).date[330]]
    assert bool(events.buyable.iloc[0]) and abs(events.r20.iloc[0] - (50 / 44 - 1)) < 1e-9
    assert not rows[rows.date == _frame(closes).date[336]].shape[0]


def test_one_word_open_next_day_is_not_buyable():
    closes = [100.0] * 260 + [40.0] * 70 + [44.0, 48.4] + [50.0] * 30
    frame = _frame(closes)
    frame.loc[331, "open"] = 48.4
    rows = m.stock_rows(frame)

    assert not bool(rows[rows.event].buyable.iloc[0])
