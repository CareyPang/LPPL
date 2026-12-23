"""每日候选的理由卡和随名单冻结的买卖条件。

理由卡只整理信号日收盘后已有的事实；取不到的栏目写 None 并在 missing 里说明，不填 0。
买卖条件没有回测，只用于次日盘中逐条记录是否触发。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from research.eval import limit_v2

PLAN_VERSION = "plan_v1"
NEWS_DAYS = 3
DRIVERS = 4

# 特征组 → 白话；一组里的列一起换成当天同池中位数，看分数掉多少。
GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "streak": ("连板和涨停史", ("s2", "s3", "s4", "streak", "pstreak", "pst", "pst2", "top", "cont_rate")),
    "recent": ("近期涨停次数", ("cnt10", "lim20", "lim60", "lim250", "t10", "ll5", "ll10", "lastlim")),
    "seal": ("当天分时形态（开盘、振幅、上影线、是否触板）", ("oneword", "touch", "touch_ind", "openret", "lowret", "upshadow", "amp")),
    "day": ("当天涨幅和位置", ("ret", "ret7", "ret5", "pos", "ret1p", "ret2p")),
    "volume": ("成交额和量比", ("shrink", "lvr", "amt5r", "lamt", "amt_rank")),
    "industry": ("所属行业当天强度", ("lind", "s2lind", "ind_ret", "ind_ret3", "ind_lim_p", "ind_share", "ind_rank", "ind_touch")),
    "market": ("全市场涨停情绪", ("lnl", "zb", "yzt", "yzt3", "nl_chg", "nl5", "m20")),
    "trend": ("中期走势", ("r5", "r20", "d5", "d20", "d60", "dd20", "nh")),
    "price": ("股价高低", ("lpx",)),
}  # fmt: skip

PLAN: dict[str, Any] = {
    "version": PLAN_VERSION,
    "backtested": False,
    "note": "没有回测。条件随名单在信号日收盘后冻结，次日盘中只判断、不改写；"
    "攒够逐日记录后按条件统计，不是买入或卖出建议。",
    "t1": "当天买入的股票下一个交易日才能卖出。",
    "buy_day": "信号日的下一个交易日",
    "sell_day": "买入日的下一个交易日",
    "buy": [
        {"id": "skip_oneword", "kind": "skip", "text": "一字涨停开盘，买不到，不买"},
        {"id": "skip_gap_down", "kind": "skip", "text": "9:45 时低开 3% 以上且价格在均价线下方，不买",
         "at": "09:45", "gap_max": -0.03},
        {"id": "skip_break_prev", "kind": "skip", "text": "开盘 30 分钟内跌破昨收，且那一分钟成交量是此前每分钟平均的 2 倍以上，不买",
         "until": "10:00", "vol_mult": 2},
        {"id": "buy_sealed", "kind": "buy", "text": "触及涨停后连续 3 分钟不开板，按涨停价排队",
         "minutes": 3},
        {"id": "buy_late", "kind": "buy", "text": "14:50 仍封板才买", "at": "14:50"},
        {"id": "watch_strong", "kind": "watch", "text": "涨 5% 以上且一直在均价线上方，只提示接近，不提示买",
         "pct_min": 0.05},
    ],
    "sell": [
        {"id": "hold_sealed", "kind": "hold", "text": "一字开盘或开盘后 10 分钟内封板，封着就不卖",
         "minutes": 10},
        {"id": "sell_gap_down", "kind": "sell", "text": "低开 3% 以上，9:35 还没回到均价线上方，卖",
         "at": "09:35", "gap_max": -0.03},
        {"id": "sell_fade", "kind": "sell", "text": "9:40 以后，当天涨过 5% 但没封过板，跌破均价线，卖",
         "pct_min": 0.05, "from": "09:40"},
        {"id": "sell_open_board", "kind": "sell", "text": "封板后开板超过 3 分钟，卖", "minutes": 3},
        {"id": "sell_late", "kind": "sell", "text": "14:50 没封板，卖，不留第三天", "at": "14:50"},
    ],
}  # fmt: skip


def _f(value: Any, digits: int = 4) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v, digits) if np.isfinite(v) else None


def limit_price(close: float, pct: float = 0.1) -> float:
    """次日涨停价：昨收 ×(1+幅度)，四舍五入到分。"""
    return float(np.floor(close * (1 + pct) * 100 + 0.5 + 1e-9) / 100)


def drivers(pool_rows: pd.DataFrame, picks: pd.DataFrame, model: dict, pool: str) -> dict[str, list[dict]]:
    """每只候选：把一组特征换成当天同池中位数后分数下降最多的几组。不是因果，只说明排序依据。"""
    if picks.empty or pool_rows.empty:
        return {}
    x_all = limit_v2.X(pool_rows, pool)
    x = x_all.loc[picks.index]
    base = limit_v2.predict(model, x)
    median = x_all.median()
    drops: dict[str, np.ndarray] = {}
    for key, (_, cols) in GROUPS.items():
        cols_in = [c for c in cols if c in x.columns]
        if not cols_in:
            continue
        swapped = x.copy()
        swapped[cols_in] = median[cols_in].to_numpy()
        drops[key] = base - limit_v2.predict(model, swapped)
    out = {}
    for i, six in enumerate(picks.six):
        ranked = sorted(((float(v[i]), k) for k, v in drops.items()), reverse=True)
        out[six] = [
            {"key": k, "label": GROUPS[k][0], "effect": round(d, 4)} for d, k in ranked[:DRIVERS] if d > 0.001
        ]
    return out


def context(market: dict[str, Any] | None, asof: str) -> dict[str, Any]:
    """按代码索引当天的涨停池、题材、龙虎榜；日期对不上的部分留空并记下原因。"""
    market = market or {}
    pools = market.get("limit_pools") or {}
    ok = market.get("asof") == asof and str(pools.get("date", "")) == asof.replace("-", "")
    missing = {}
    if not ok:
        missing["market"] = "当天盘后数据没有取到或日期对不上"
    sealed = {str(r.get("code")): r for r in (pools.get("zt_rows") or [])} if ok else {}
    broken = {str(r.get("code")): r for r in (pools.get("zb_rows") or [])} if ok else {}
    tags: dict[str, list[dict]] = {}
    for tag in ((market.get("themes") or {}).get("tags") or []) if ok else []:
        members = [sealed[c] for c in tag.get("codes") or [] if c in sealed]
        if not members:
            continue
        info = {
            "tag": tag.get("tag"),
            "sealed": len(members),
            "max_streak": max(int(m.get("streak") or 0) for m in members),
            "first": min(members, key=lambda m: str(m.get("first_seal") or "99"))["code"],
            "highest": max(members, key=lambda m: int(m.get("streak") or 0))["code"],
        }
        for m in members:
            tags.setdefault(str(m["code"]), []).append(info)
    tiger = market.get("dragon_tiger") or {}
    tiger_ok = ok and str(tiger.get("date", "")) == asof
    if ok and not tiger_ok:
        missing["dragon_tiger"] = "龙虎榜当天数据没有取到"
    tiger_rows = {
        str(r.get("code")): r for r in [*(tiger.get("top_buy") or []), *(tiger.get("top_sell") or [])]
    } if tiger_ok else {}  # fmt: skip
    return {
        "ok": ok,
        "sealed": sealed,
        "broken": broken,
        "tags": tags,
        "tiger": tiger_rows,
        "tiger_complete": False,  # 发布的龙虎榜只有净买前 20 和净卖前 10，不在其中不等于没上榜
        "generated_at": market.get("generated_at") if ok else None,
        "missing": missing,
    }


def stock_news(named: dict[str, dict] | None, code: str) -> list[dict] | None:
    if named is None:
        return None
    return [
        {**n, "url": f"https://www.cls.cn/detail/{n['id']}"}
        for n in named.get(code, {}).get("news", [])[-5:]
    ]


def news_window(asof: str) -> tuple[datetime, datetime]:
    """信号日前 NEWS_DAYS 个自然日 0 点到信号日 24 点（北京时间）。"""
    from research.data.event_forecast import CN

    day = datetime.strptime(asof, "%Y-%m-%d").replace(tzinfo=CN)
    return day - timedelta(days=NEWS_DAYS - 1), day + timedelta(days=1)


def risks(r: Any, pool: str, style: str | None, tags: list[dict], weak: bool) -> list[str]:
    out = []
    if pool == "L" and bool(r.oneword):
        out.append("当天一字涨停：次日若继续一字开盘就买不到")
    if int(r.streak) >= 4:
        out.append(f"已经 {int(r.streak)} 连板，位置高，断板当天常见大幅回落")
    if _f(getattr(r, "r20", None)) is not None and float(r.r20) >= 0.6:
        out.append(f"近 20 个交易日已涨 {float(r.r20) * 100:.0f}%")
    if pool == "S" and bool(r.touch):
        out.append("当天摸过涨停没封住，上方有套牢盘")
    if pool == "S" and int(r.pstreak) >= 1:
        out.append("前一天涨停、当天断板")
    if pool == "L" and not tags:
        out.append("涨停池里没有和它同题材的其他涨停股，可能是独立行情")
    if _f(getattr(r, "zb", None)) is not None and float(r.zb) >= 0.4:
        out.append(f"当天全市场炸板率 {float(r.zb) * 100:.0f}%，封板不稳")
    if weak:
        out.append("大盘近 20 日处于弱势区间")
    return out


def card(
    r: Any,
    pool: str,
    rank: int,
    pool_n: int,
    ctx: dict[str, Any],
    why: list[dict],
    peers: dict[str, Any] | None,
    named: dict[str, dict] | None,
    weak: bool,
) -> dict[str, Any]:
    code = r.six
    z = ctx["sealed"].get(code) or ctx["broken"].get(code)
    tags = ctx["tags"].get(code, [])
    tiger = ctx["tiger"].get(code)
    style = getattr(r, "style", None) or None
    missing = dict(ctx["missing"])
    if named is None:
        missing["news"] = "财联社电报没有取到"
    missing["notice"] = "减持、监管函等公告没有检查"
    theme = None
    if ctx["ok"]:
        theme = {
            "reason": (z or {}).get("reason"),
            "industry": (z or {}).get("industry"),
            "first_seal": (z or {}).get("first_seal"),
            "last_seal": (z or {}).get("last_seal"),
            "tags": [
                {
                    "tag": t["tag"],
                    "sealed": t["sealed"],
                    "max_streak": t["max_streak"],
                    "role": "题材内唯一涨停" if t["sealed"] < 2 else "最先封板" if t["first"] == code
                    else "连板最高" if t["highest"] == code else "跟随",
                }
                for t in sorted(tags, key=lambda t: -t["sealed"])[:4]
            ],
        }  # fmt: skip
    return {
        "theme": theme,
        "news": stock_news(named, code),
        "news_kinds": named.get(code, {}).get("kinds", []) if named is not None else None,
        "money": {
            "amount": _f(r.amt, 0),
            "amount_rank": int(r.amt_rank) if _f(getattr(r, "amt_rank", None)) is not None else None,
            "volume_ratio": _f(r.vr, 2),
            "seal_fund": _f((z or {}).get("seal_fund"), 0),
            "break_times": (z or {}).get("break_times"),
            "turnover": _f((z or {}).get("turnover"), 2),
            "dragon_tiger": {k: tiger.get(k) for k in ("reason", "net", "buy", "sell")} if tiger else None,
            "dragon_tiger_note": "只收录净买入前 20 和净卖出前 10；没有列出不等于没上榜",
        },
        "shape": {
            "streak": int(r.streak),
            "prev_streak": int(r.pstreak),
            "oneword": bool(r.oneword),
            "touched": bool(r.touch),
            "limits_10d": _f(getattr(r, "limcnt10", None), 0),
            "limits_60d": _f(getattr(r, "lim60", None), 0),
            "from_ma60": _f(getattr(r, "d60", None)),
            "from_high20": _f(getattr(r, "dd20", None)),
            "new_high_120d": bool(r.nh120) if hasattr(r, "nh120") else None,
            "ret_20d": _f(getattr(r, "r20", None)),
        },
        "model": {
            "score": _f(r.p),
            "rank": rank,
            "pool_n": pool_n,
            "drivers": why,
            "note": "把这一组特征换成当天同类股票的中位数后分数下降的幅度；只说明排序依据，不是涨停原因",
        },
        "peers": {"style": style, **peers} if peers else None,
        "risks": risks(r, pool, style, tags, weak),
        "next_limit_price": limit_price(float(r.close)),
        "missing": missing,
        "sources": {
            "bars": "通达信盘后日线",
            "market": "东方财富涨停池、同花顺题材、龙虎榜（盘后）",
            "news": f"财联社电报，信号日及之前 {NEWS_DAYS - 1} 个自然日",
            "market_generated_at": ctx["generated_at"],
        },
    }


def peer_stats(v2_result: dict[str, Any] | None, pool: str, style: str | None) -> dict[str, Any] | None:
    if not v2_result or not style:
        return None
    out = {}
    for seg in ("dev", "test"):
        part = v2_result[pool][seg]
        s = (part.get("styles") or {}).get(style)
        out[seg] = {"range": part.get("range"), "picks": s and s.get("picks"), "hit": s and s.get("hit")}
    out["miss"] = v2_result[pool]["test"].get("miss")
    return out


def cards(
    chosen: pd.DataFrame,
    candidates: pd.DataFrame | None,
    model: dict | None,
    pool: str,
    market: dict[str, Any] | None,
    asof: str,
    v2_result: dict[str, Any] | None,
    named: dict[str, dict] | None,
    weak: bool,
) -> dict[str, dict]:
    if chosen.empty or candidates is None or model is None:
        return {}
    pool_rows = limit_v2.pool_of(candidates, pool)
    why = drivers(pool_rows, chosen, model, pool)
    ctx = context(market, asof)
    return {
        r.six: card(r, pool, i + 1, len(pool_rows), ctx, why.get(r.six, []),
                    peer_stats(v2_result, pool, getattr(r, "style", None)), named, weak)
        for i, r in enumerate(chosen.itertuples())
    }  # fmt: skip
