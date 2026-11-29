"""主题 ETF 成交额：腾讯收盘行情的当日成交额（亿元），逐日累积保存。只作描述，不含申赎。"""
from __future__ import annotations

import json
from pathlib import Path

UNIVERSE_PATH = Path(__file__).resolve().parents[2] / "data" / "nt_etf" / "theme_universe.json"
KEEP = 60
AVG_DAYS = 5


def load_universe() -> list[dict]:
    return json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))


def update(asof: str, previous: dict | None, fetch, universe: list[dict] | None = None,
           broad_total_yi: float | None = None) -> dict:
    """fetch(universe) -> ({代码: 亿元}, error)。只收行情日为 asof 的成交额；没取到的不记为零。

    同一交易日重跑时，没取到的代码沿用已发布的当日值。"""
    universe = universe if universe is not None else load_universe()
    by_day = {r["date"]: dict(r["amounts"]) for r in (previous or {}).get("rows") or []}
    amounts, error = fetch(universe)
    today = dict(by_day.get(asof) or {})
    today.update({c: v for c, v in amounts.items() if v is not None})
    if today:
        by_day[asof] = today
    days = sorted(by_day)[-KEEP:]
    rows = [{"date": d, "amounts": by_day[d]} for d in days]
    last = days[-1] if days else None
    latest = []
    for item in universe:
        code = item["code"]
        series = [by_day[d].get(code) for d in days]
        value = series[-1] if series else None
        prior = [v for v in series[:-1] if v is not None]
        prev_value = series[-2] if len(series) > 1 else None
        recent = series[-1 - AVG_DAYS:-1] if len(series) > AVG_DAYS else []
        avg = sum(recent) / AVG_DAYS if len(recent) == AVG_DAYS and all(v is not None for v in recent) else None
        latest.append({**item, "amount_yi": value,
                       "chg_pct": value / prev_value - 1 if value is not None and prev_value else None,
                       "vs_avg5": value / avg if value is not None and avg else None,
                       "n_days": len(prior) + (value is not None)})
    complete = last is not None and all(r["amount_yi"] is not None for r in latest)
    total = sum(r["amount_yi"] for r in latest) if complete else None
    for r in latest:
        r["share"] = r["amount_yi"] / total if total else None
    return {"schema": "nt_theme_v1", "asof": last, "error": error, "avg_days": AVG_DAYS,
            "total_yi": total, "broad_total_yi": broad_total_yi if last == asof else None,
            "latest": latest, "rows": rows}
