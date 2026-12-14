"""港股背景数据：估值、股息率与美债收益率之差、南向资金、AH 溢价（docs/hk_context_data.md）。

只存档和算“当时能看到的”读数，不产生信号，不进页面。

用法：
  python -m research.data.hk_context fetch   # 取数 -> data/research/hk_context/*.csv
  python -m research.data.hk_context build   # 读 csv -> data/research/hk_context/panel.csv，并打印最新读数
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path("data/research/hk_context")
MIN_HISTORY = 120  # 月度序列算分位至少要 120 个月（10 年）
MIN_DAYS = 250


def fetch_valuation(code: str) -> pd.DataFrame:
    """乐咕乐股转载的恒生指数公司月末数：市盈率、股息率（%）。0 是早年没有数，记为空。"""
    import akshare as ak

    lg = sys.modules[ak.stock_hk_gxl_lg.__module__]
    page = "https://legulegu.com/stockdata/market/hk/dv/hsi"
    rows = lg.http.get(
        "https://legulegu.com/api/stockdata/hs",
        params={"token": lg.get_token_lg(), "indexCode": code},
        **lg.get_cookie_csrf(url=page),
    ).json()
    frame = pd.DataFrame(rows)
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    frame = frame.rename(columns={"dvRatio": "dividend_yield"}).set_index("date")[["pe", "dividend_yield", "close"]]
    return frame.replace(0, np.nan).sort_index()


def fetch_southbound() -> pd.DataFrame:
    """东方财富：港股通（沪 + 深）每日成交净买额，亿元。"""
    import akshare as ak

    frame = ak.stock_hsgt_hist_em(symbol="南向资金")
    frame = frame.rename(columns={"日期": "date", "当日成交净买额": "net_buy", "买入成交额": "buy", "卖出成交额": "sell"})
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    return frame.set_index("date")[["net_buy", "buy", "sell"]].sort_index()


def fetch_us10y() -> pd.DataFrame:
    """东方财富：美国 10 年期国债收益率（%），日度。"""
    import akshare as ak

    frame = ak.bond_zh_us_yield_em(start_date="19901219")
    frame = frame.rename(columns={"日期": "date", "美国国债收益率10年": "us10y"})
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    return frame.set_index("date")[["us10y"]].dropna().sort_index()


def fetch_ah_premium() -> pd.DataFrame:
    """东方财富：恒生 AH 股溢价指数（HSAHP）日收盘。"""
    import requests

    params = dict(secid="100.HSAHP", fields1="f1,f2,f3", fields2="f51,f53", klt=101, fqt=0,
                  beg="19900101", end="20500101", lmt=100000)
    body = requests.get("https://push2his.eastmoney.com/api/qt/stock/kline/get", params=params, timeout=30,
                        headers={"User-Agent": "Mozilla/5.0"}).json()
    rows = [line.split(",") for line in (body.get("data") or {}).get("klines") or []]
    frame = pd.DataFrame(rows, columns=["date", "ah_premium"]).set_index("date")
    return frame.astype(float).sort_index()


SOURCES = {
    "valuation_HSI": lambda: fetch_valuation("HSI"),
    "valuation_HSCEI": lambda: fetch_valuation("HSCEI"),
    "southbound": fetch_southbound,
    "us10y": fetch_us10y,
    "ah_premium": fetch_ah_premium,
}


def past_percentile(values: pd.Series, min_periods: int) -> pd.Series:
    """每个时点的值在“它自己及以前全部值”里的分位（0–1）。不用之后的数。"""
    return values.expanding(min_periods=min_periods).rank(pct=True)


def available_from(month_end: pd.DatetimeIndex, days: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """月末数从月末之后的第一个交易日起才算看得到；找不到（还没到）的返回 NaT。"""
    pos = days.searchsorted(month_end, side="right")
    return pd.DatetimeIndex([days[i] if i < len(days) else pd.NaT for i in pos])


def monthly_to_daily(monthly: pd.DataFrame, days: pd.DatetimeIndex) -> pd.DataFrame:
    """把月末数按“看得到的那天”铺到交易日上，之前的日子沿用上一个月的数。"""
    stamped = monthly.copy()
    stamped.index = available_from(pd.DatetimeIndex(monthly.index), days)
    stamped = stamped[stamped.index.notna()]
    stamped = stamped[~stamped.index.duplicated(keep="last")]  # 面板开始前的多个月只留最新一个
    return stamped.reindex(days).ffill()


def next_day(daily: pd.Series, days: pd.DatetimeIndex) -> pd.Series:
    """日度数从下一个工作日起看得到；休市期间沿用最后一个已收盘交易日的数。"""
    return daily.reindex(days, method="ffill").shift(1)


def panel(valuation: pd.DataFrame, us10y: pd.Series, southbound: pd.DataFrame, ah: pd.Series | None,
          days: pd.DatetimeIndex) -> pd.DataFrame:
    """工作日面板：每个数都是那天开盘前能看到的。日度序列只用到它自己的前一个交易日。"""
    monthly = valuation[["pe", "dividend_yield"]].copy()
    monthly.index = pd.DatetimeIndex(monthly.index) + pd.offsets.MonthEnd(0)  # 来源把闰年 2 月写成 28 日
    monthly["earnings_yield"] = 100 / monthly["pe"]
    month_us = us10y.reindex(us10y.index.union(monthly.index)).ffill().reindex(monthly.index)
    monthly["dy_minus_us10y"] = monthly["dividend_yield"] - month_us
    for col in ("pe", "dividend_yield", "dy_minus_us10y"):
        monthly[f"{col}_pct"] = past_percentile(monthly[col], MIN_HISTORY)
    out = monthly_to_daily(monthly, days)
    net20 = southbound["net_buy"].rolling(20, min_periods=15).sum()  # 20 个港股通交易日
    out["southbound_20d"] = next_day(net20, days)
    out["southbound_20d_pct"] = next_day(past_percentile(net20, MIN_DAYS), days)
    if ah is not None and len(ah):
        out["ah_premium"] = next_day(ah, days)
        out["ah_premium_pct"] = next_day(past_percentile(ah, MIN_DAYS), days)
    return out


def load(name: str) -> pd.DataFrame | None:
    path = DATA / f"{name}.csv"
    return pd.read_csv(path, index_col="date", parse_dates=True) if path.exists() else None


def build() -> pd.DataFrame:
    south, us, ah = load("southbound"), load("us10y"), load("ah_premium")
    last = max(frame.index[-1] for frame in (south, us, ah) if frame is not None)
    days = pd.bdate_range("1973-01-01", last + pd.offsets.BDay(1))  # 最后一个收盘日的数，下一个工作日开盘前可用
    parts = []
    for code in ("HSI", "HSCEI"):
        frame = panel(load(f"valuation_{code}"), us["us10y"], south, None if ah is None else ah["ah_premium"], days)
        frame.insert(0, "index", code)
        parts.append(frame.dropna(subset=["pe"]))
    out = pd.concat(parts)
    out.index.name = "date"
    out.round(4).to_csv(DATA / "panel.csv")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "build"])
    a = ap.parse_args()
    if a.cmd == "fetch":
        DATA.mkdir(parents=True, exist_ok=True)
        for name, get in SOURCES.items():
            try:
                frame = get()
            except Exception as err:  # 一个来源失败不挡其他来源；失败的不覆盖旧文件
                print(f"FAIL {name}: {err!r}"[:200])
                continue
            if not len(frame):
                print(f"FAIL {name}: empty")
                continue
            frame.to_csv(DATA / f"{name}.csv")
            print(name, frame.index[0], frame.index[-1], len(frame))
    else:
        out = build()
        pd.set_option("display.width", 250)
        print(out.groupby("index").tail(1).T.to_string())


if __name__ == "__main__":
    main()
