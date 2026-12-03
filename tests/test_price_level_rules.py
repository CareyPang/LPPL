import numpy as np
import pytest

from research.eval import price_level_rules as plr


def _flat(n, price=10.0):
    return np.full(n, price), np.full(n, price), np.full(n, price), np.ones(n, dtype=bool)


def test_trade_holds_twenty_days_when_nothing_triggers():
    open_, high, close, sellable = _flat(30)
    close[20] = 11.0
    assert plr.trade_return(1, 9.0, 12.0, open_, high, close, sellable) == (pytest.approx(0.1), False)


def test_stop_sells_next_open_and_skips_limit_down_opens():
    open_, high, close, sellable = _flat(30)
    close[3] = 8.9
    open_[4], open_[5] = 8.0, 7.5
    sellable[4] = False
    assert plr.trade_return(1, 9.0, None, open_, high, close, sellable) == (pytest.approx(-0.25), True)


def test_target_sells_half_but_not_on_the_buy_day():
    open_, high, close, sellable = _flat(30)
    high[1] = 12.5
    high[4], open_[6], high[6] = 11.0, 12.4, 12.6
    close[20] = 10.0
    ret, stopped = plr.trade_return(1, 9.0, 12.0, open_, high, close, sellable)
    assert ret == pytest.approx((0.5 * 12.4 + 0.5 * 10.0) / 10.0 - 1) and not stopped
    high[6], open_[6], high[7] = 10.0, 10.0, 12.1
    assert plr.trade_return(1, 9.0, 12.0, open_, high, close, sellable)[0] == pytest.approx(0.1)


def _path(legs):
    """legs: 每段反弹 (低点, 高点)；段间跌回下一低点。返回收盘 = 最高 = 最低的价格序列。"""
    prices = [100.0]
    for low, peak in legs:
        prices += [low, peak, peak * 0.85]
    return np.array(prices)


def test_rebound_needs_five_finished_segments_and_fires_once_at_the_median():
    legs = [(50, 60), (40, 50), (30, 42), (20, 26), (10, 14)]
    close = np.concatenate([_path(legs), [5.0, 5.5, 6.0, 6.6, 7.5]])
    deep = np.ones(len(close), dtype=bool)
    deep[0] = False
    hits = plr.rebound_triggers(close, close, close, deep)
    done = [0.2, 0.25, 0.4, 0.3, 0.4]
    assert float(np.median(done)) == pytest.approx(0.3)
    assert list(np.flatnonzero(hits)) == [len(close) - 2]
    assert not plr.rebound_triggers(close[:-6], close[:-6], close[:-6], deep[:-6]).any()


def test_rebound_does_not_start_before_a_deep_drawdown():
    close = np.array([10.0, 9.0, 10.5, 12.0, 9.0, 10.5])
    assert not plr.rebound_triggers(close, close, close, np.zeros(6, dtype=bool)).any()


def test_choose_prefers_default_unless_clearly_beaten():
    def row(n, k, mean):
        return {"n_param": n, "k_param": k, "main": {"excess_mean": mean}}

    assert plr.choose([row(20, 1.0, 0.010), row(10, 0.5, 0.0115)])["n_param"] == 20
    assert plr.choose([row(20, 1.0, 0.010), row(10, 0.5, 0.0125)])["n_param"] == 10
