"""CFTC 持仓报告（COT，传统版·仅期货）：五个品种的非商业 / 商业净持仓与 COT 指数。只作描述，不作信号。"""
from __future__ import annotations

from datetime import date, timedelta

URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
MARKETS = (
    {"key": "gold", "label": "黄金", "code": "088691", "contract": "COMEX 黄金"},
    {"key": "nasdaq", "label": "纳指", "code": "209742", "contract": "CME 纳指迷你"},
    {"key": "spx", "label": "标普 500", "code": "13874A", "contract": "CME 标普 500 迷你"},
    {"key": "ust10", "label": "美债 10 年", "code": "043602", "contract": "CBOT 10 年期美债"},
    {"key": "usd", "label": "美元指数", "code": "098662", "contract": "ICE 美元指数"},
)
WINDOWS = (26, 52, 156)
KEEP = 160
NOTE = "CFTC 统计每周二收盘持仓，通常周五美东 15:30 发布；非商业 = 大型投机者，商业 = 套保方。COT 指数 = 本周净持仓在近 N 周最低到最高之间的位置（0–100），只作描述，不作买卖信号。"
FIELDS = ("report_date_as_yyyy_mm_dd", "noncomm_positions_long_all", "noncomm_positions_short_all",
          "comm_positions_long_all", "comm_positions_short_all", "open_interest_all")


def _int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def parse_rows(rows: list[dict]) -> list[dict]:
    out = {}
    for row in rows:
        day = str(row.get("report_date_as_yyyy_mm_dd") or "")[:10]
        nl, ns, cl, cs = (_int(row.get(f)) for f in FIELDS[1:5])
        if len(day) != 10 or None in (nl, ns, cl, cs):
            continue
        out[day] = {"d": day, "spec_net": nl - ns, "comm_net": cl - cs, "oi": _int(row.get("open_interest_all"))}
    return [out[d] for d in sorted(out)][-KEEP:]


def cot_index(values: list[int], window: int) -> float | None:
    if len(values) < window:
        return None
    recent = values[-window:]
    lo, hi = min(recent), max(recent)
    return None if hi == lo else round((recent[-1] - lo) / (hi - lo) * 100, 1)


def summarize(market: dict, series: list[dict]) -> dict:
    latest = series[-1] if series else None
    prev = series[-2] if len(series) > 1 else None
    weekly = prev is not None and (date.fromisoformat(latest["d"]) - date.fromisoformat(prev["d"])).days <= 8
    spec = [r["spec_net"] for r in series]
    comm = [r["comm_net"] for r in series]
    return {**market, "asof": latest["d"] if latest else None,
            "spec_net": latest["spec_net"] if latest else None,
            "spec_chg": latest["spec_net"] - prev["spec_net"] if weekly else None,
            "comm_net": latest["comm_net"] if latest else None,
            "oi": latest["oi"] if latest else None,
            "spec_index": {str(w): cot_index(spec, w) for w in WINDOWS},
            "comm_index": {str(w): cot_index(comm, w) for w in WINDOWS},
            "n_weeks": len(series), "series": series}


def fetch(session, asof: str, timeout: float = 30) -> dict:
    start = (date.fromisoformat(asof) - timedelta(weeks=KEEP + 4)).isoformat()
    markets = []
    for market in MARKETS:
        params = {"$select": ",".join(FIELDS),
                  "$where": f"cftc_contract_market_code='{market['code']}' AND report_date_as_yyyy_mm_dd >= '{start}T00:00:00.000'",
                  "$order": "report_date_as_yyyy_mm_dd", "$limit": "1000"}
        response = session.get(URL, params=params, timeout=timeout)
        response.raise_for_status()
        series = parse_rows(response.json())
        if not series:
            raise ValueError(f"CFTC 无数据：{market['code']}")
        markets.append(summarize(market, series))
    return {"asof": max(m["asof"] for m in markets), "windows": list(WINDOWS), "markets": markets,
            "evidence": "descriptive", "note": NOTE}
