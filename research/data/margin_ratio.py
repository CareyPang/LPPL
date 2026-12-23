"""两融市场平均维持担保比例：只作背景读数，没有做过历史检验。

来源：东方财富数据中心“两融账户信息”（转自中证数据的每日统计），比行情晚一个交易日公布。
公布值不等于“担保物总价值 ÷ 两融余额”，具体统计口径没有找到官方文件。
"""
from __future__ import annotations

import statistics

import requests

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
SOURCE = "东方财富数据中心·两融账户信息（转自中证数据）"
LEVELS = (240, 230)
RECENT = 20
MIN_ROWS = 250
NOTE = (
    "全市场融资融券账户的平均维持担保比例，比行情晚一个交易日公布。数值越低，说明融资账户离追加担保物越近。"
    "只作背景读数，没有回测：低位不等于止跌，也没有任何官方文件把某个数值定为入市条件。"
)


def fetch(session=None) -> list[dict]:
    """全部历史，按日期升序；每行 date、ratio（%）、balance_yi（两融余额，亿元）。"""
    client = session or requests
    rows, page, pages = [], 1, 1
    while page <= pages:
        params = {
            "reportName": "RPTA_WEB_MARGIN_DAILYTRADE",
            "columns": "STATISTICS_DATE,AVG_GUARANTEE_RATIO,MARGIN_BALANCE",
            "pageNumber": page,
            "pageSize": 500,
            "sortColumns": "STATISTICS_DATE",
            "sortTypes": "-1",
        }
        response = client.get(URL, params=params, timeout=20)
        response.raise_for_status()
        result = response.json().get("result") or {}
        data = result.get("data") or []
        if not data:  # 某一页空着返回时整次作废，不拿半截历史算位置
            raise RuntimeError(f"担保比例第 {page} 页没有数据")
        pages, total = int(result.get("pages") or 0), int(result.get("count") or 0)
        for item in data:
            rows.append(
                {
                    "date": str(item["STATISTICS_DATE"])[:10],
                    "ratio": item.get("AVG_GUARANTEE_RATIO"),
                    "balance_yi": item.get("MARGIN_BALANCE"),
                }
            )
        page += 1
    if len(rows) != total:
        raise RuntimeError(f"担保比例应有 {total} 行，只取到 {len(rows)} 行")
    return sorted(rows, key=lambda r: r["date"])


def block(rows: list[dict], asof: str) -> dict:
    """只用 asof 及以前的行；有效读数不足 MIN_ROWS 时报错，不拿残缺历史算位置。"""
    valid = [r for r in rows if r["date"] <= asof and isinstance(r.get("ratio"), (int, float)) and r["ratio"] > 0]
    if len(valid) < MIN_ROWS:
        raise RuntimeError(f"担保比例有效读数只有 {len(valid)} 行")
    values = [r["ratio"] for r in valid]
    latest, low = valid[-1], min(valid, key=lambda r: r["ratio"])
    recent = [
        {
            "date": r["date"],
            "ratio": round(r["ratio"], 1),
            "balance_yi": None if r.get("balance_yi") is None else round(r["balance_yi"]),
        }
        for r in valid[-RECENT:][::-1]
    ]
    return {
        "asof": latest["date"],
        "since": valid[0]["date"],
        "n": len(valid),
        "source": SOURCE,
        "evidence": "descriptive",
        "tested": False,
        "note": NOTE,
        "ratio": round(latest["ratio"], 1),
        "balance_yi": recent[0]["balance_yi"],
        "rank_pct": round(sum(v <= latest["ratio"] for v in values) / len(values) * 100),
        "median": round(statistics.median(values), 1),
        "low": {"date": low["date"], "ratio": round(low["ratio"], 1)},
        "below": [{"level": k, "pct": round(sum(v < k for v in values) / len(values) * 100, 1)} for k in LEVELS],
        "recent": recent,
    }
