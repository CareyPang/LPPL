"""宽基 ETF 每分钟成交额存档：腾讯行情只给最近 5 个交易日的分钟数据，更早的只能靠每天存下来。

存的是全部宽基 ETF 合计的每分钟成交额（亿元），最多保留 KEEP 个交易日；只作描述统计，不产生任何信号。
"""

from __future__ import annotations

from collections.abc import Callable

import requests

from .sources import UA

URL = "https://web.ifzq.gtimg.cn/appstock/app/day/query"
KEEP = 61  # 最新一天加上它之前的 60 天
ROUNDING_YUAN = 1000.0  # 源头累计额偶尔倒退几元，按 0 计；更大的倒退视为坏数据
MINUTES = [f"{h:02d}{m:02d}" for h, m in [(9, m) for m in range(30, 60)] + [(10, m) for m in range(60)]
           + [(11, m) for m in range(31)] + [(13, m) for m in range(60)] + [(14, m) for m in range(60)] + [(15, 0)]]
NOTE = "09:30 那一分钟含开盘集合竞价，15:00 那一分钟含收盘集合竞价；15:00 之后的盘后成交不计。"


def parse(payload: dict, symbol: str) -> dict[str, list[float]]:
    """腾讯 5 日分钟 → {日期: 每分钟成交额（元），按 MINUTES 排列}。累计额相减；缺分钟或累计额明显倒退的日子整天丢弃。"""
    out: dict[str, list[float]] = {}
    for day in payload["data"][symbol]["data"]:
        date = str(day["date"])
        cum: dict[str, float] = {}
        for row in day["data"]:
            parts = row.split()
            if len(parts) >= 4:
                cum[parts[0]] = float(parts[3])
        if any(minute not in cum for minute in MINUTES):
            continue
        values, previous = [], 0.0
        for minute in MINUTES:
            values.append(cum[minute] - previous)
            previous = cum[minute]
        if min(values) < -ROUNDING_YUAN:
            continue
        values = [max(value, 0.0) for value in values]
        out[f"{date[:4]}-{date[4:6]}-{date[6:]}"] = values
    return out


def _fetch(symbol: str) -> dict:
    response = requests.get(URL, params={"code": symbol}, headers=UA, timeout=20)
    response.raise_for_status()
    return response.json()


def update(universe: list[dict], asof: str, previous: dict | None, fetch: Callable[[str], dict] = _fetch) -> dict:
    """合并上一份存档和最近 5 日。某天只要有一只 ETF 取不到完整分钟数据，这一天就不存，留给下次再取。"""
    days: dict[str, list[float]] = dict((previous or {}).get("days") or {})
    per_etf, errors = [], []
    for item in universe:
        symbol = item["exchange"].lower() + item["code"]
        try:
            per_etf.append(parse(fetch(symbol), symbol))
        except Exception as exc:
            errors.append(f"{item['code']}: {type(exc).__name__}: {exc}")
    if not errors and per_etf:
        for date in sorted(set.intersection(*(set(one) for one in per_etf))):
            if date <= asof:
                days[date] = [round(sum(one[date][i] for one in per_etf) / 1e8, 4) for i in range(len(MINUTES))]
    kept = dict(sorted(days.items())[-KEEP:])
    return {
        "schema": "etf_minute_v1",
        "asof": max(kept) if kept else None,
        "unit": "亿元",
        "n_etfs": len(universe),
        "minutes": MINUTES,
        "days": kept,
        "source": "腾讯行情分钟数据（不复权）",
        "note": NOTE,
        "error": "; ".join(errors) if errors else None,
    }
