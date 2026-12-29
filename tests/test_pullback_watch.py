import pandas as pd

from research.data import pullback_watch as pw


def _make_market(n_days: int = 35, retreat_last: bool = False) -> pd.DataFrame:
    dates = pd.bdate_range("2026-10-01", periods=n_days).strftime("%Y-%m-%d").tolist()
    rows = []
    # 构造 40 只股票：000001 为强势龙头（近 10 日高成交额 + 强涨幅，随后峰后回调 8% 缩量守住 MA20）
    for i in range(40):
        code = f"{i + 1:06d}"
        name = f"股{i + 1:02d}"
        px = 10.0
        for d_i, d in enumerate(dates):
            prev = px
            if i == 0:
                if d_i < 25:
                    ret = 0.002
                    amt = 2e8
                elif d_i < 31:
                    ret = 0.055  # 6 天加速拉升成为涨幅+成交额双龙头
                    amt = 2.5e9
                elif d_i == 31:
                    ret = 0.03  # 峰值日
                    amt = 3.0e9
                else:
                    ret = -0.028  # 峰后连调 3 天，累计回撤 ~8%，缩量且仍在 MA20 之上
                    amt = 1.6e9
            else:
                if retreat_last and d_i == n_days - 1:
                    ret = -0.04 if i % 4 else -0.10  # 退潮日：绝大部分下跌且多家跌停
                else:
                    ret = 0.005 if (i + d_i) % 2 == 0 else -0.003
                amt = 1e8 + i * 5e6
            close = round(prev * (1.0 + ret), 2)
            opn = round(prev * (1.0 + ret * 0.3), 2)
            high = round(max(opn, close) * 1.01, 2)
            low = round(min(opn, close) * 0.99, 2)
            rows.append(
                {
                    "date": d,
                    "code": code,
                    "name": name,
                    "prev_close": prev,
                    "open": opn,
                    "high": high,
                    "low": low,
                    "close": close,
                    "volume": amt / max(close, 0.01),
                    "amount": amt,
                }
            )
            px = close
    return pd.DataFrame(rows)


def test_market_regime_snapshot_blocks_retreat_and_allows_normal():
    normal_bars = _make_market(35, retreat_last=False)
    asof = normal_bars["date"].max()
    reg_ok = pw.market_regime_snapshot(normal_bars, asof)
    assert reg_ok["block_entry"] is False
    assert reg_ok["phase"] in ("修复", "发酵", "高潮")
    assert reg_ok["breadth"] >= 0.30

    retreat_bars = _make_market(35, retreat_last=True)
    reg_blk = pw.market_regime_snapshot(retreat_bars, asof)
    assert reg_blk["block_entry"] is True
    assert reg_blk["phase"] == "退潮"
    assert "上涨占比" in reg_blk["reason"]


def test_screen_leaderlab_young_selects_pullback_leader_with_atr_stop():
    bars = _make_market(35, retreat_last=False)
    asof = bars["date"].max()
    res = pw.screen_leaderlab_young(bars, asof, max_picks=3)
    assert res["asof"] == asof
    assert res["regime"]["block_entry"] is False
    codes = [p["code"] for p in res["picks"]]
    assert "000001" in codes
    p0 = next(p for p in res["picks"] if p["code"] == "000001")
    assert 5.0 <= p0["drawdown_pct"] < 15.0
    assert 1 <= p0["days_from_peak"] <= 8
    assert p0["vol_vs_peak"] <= 1.0
    assert p0["atr10"] is not None and p0["stop_ref_atr"] < p0["close"]
    assert p0["close"] >= p0["ma20"] - 1e-6


def test_screen_leaderlab_young_strictly_pit_no_future_leak():
    bars = _make_market(35, retreat_last=False)
    days = sorted(bars["date"].unique())
    asof = days[-2]
    cut = pw.screen_leaderlab_young(bars[bars["date"] <= asof], asof)
    full = pw.screen_leaderlab_young(bars, asof)
    assert cut["picks"] == full["picks"]
    assert cut["regime"] == full["regime"]
