"""每日复盘：题材和资金归纳、各类型当天选出的股票、次日涨停打分最高的一只，以及留存账本。

类型和打分模型来自 research.eval.short_term_types（探索，未登记检验）；连板候选和首板候选
用 research.eval.limit_v2（开发段定版，留存段只验一次）。这里只读当天已发布的盘后数据和
近期日线，不重新回测。账本只追加：已写入的记录不改，之后只回填空白结果。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from research.data import pick_cards, style_picks
from research.eval import broken_board, limit_v2
from research.eval import short_term_styles as styles
from research.eval import short_term_types as types
from research.eval.short_term_sentiment import attach_industry

SCHEMA = "daily_review_v1"
ROOT = Path(__file__).resolve().parents[2]
RESULT = ROOT / "reports" / "short_term_types" / "result.json"
V2_DIR = ROOT / "reports" / "limit_v2"
SCORES = "limit_v2_scores.csv"
LEDGER_COLS = [*style_picks.LEDGER_COLS, "score", "next_limit", "style", "miss"]
MIN_DAYS = types.MIN_DAYS
WEAK_M20 = -0.10
RULES = {
    "Z1": {
        "name": "次日涨停打分第一（含一字板）",
        "signal": "当天收盘涨停、涨跌幅限制 10% 的股票里，模型打分最高的一只",
    },
    "Z2": {
        "name": "次日涨停打分第一（不含一字板）",
        "signal": "同上，但去掉当天一字板的股票",
    },
    "L5": {
        "name": "连板候选（打分前 5）",
        "signal": "当天收盘涨停、涨跌幅限制 10% 的股票里，次日继续涨停打分最高的 5 只（v2）",
    },
    "S5": {
        "name": "首板候选（打分前 5）",
        "signal": "当天没有涨停也没有跌停、涨跌幅限制 10% 的股票里，次日涨停打分最高的 5 只（v2）",
    },
    "E": {
        "name": "涨停后缩量回踩 5 日线",
        "signal": "最近一次涨停在 2–5 个交易日前，收盘在 5 日线的 −3% 到 +1% 之间，"
        "成交额不到此前 20 日均额的 0.8 倍",
    },
    "F": {
        "name": "20 日跌超 30% 后放量长阳",
        "signal": "到昨天为止 20 日跌幅超过 30%，今天涨超 5% 但没有涨停",
    },
    "R": {
        "name": "断板反包（通用定义草稿）",
        "signal": "前一天收盘是 2 连板以上、今天没涨停也没跌停、涨跌幅限制 10% 的股票里，"
        "断板前连板数最高的 5 只（同板数取成交额大的）。这是最通用的日线定义，不是任何人的原始规则；"
        "开发段（2017–2024）每天前 5 只次日涨停 12.9%（全部未涨停股票 1.1%），"
        "但次日开盘买、第三天收盘卖扣成本后平均 −0.43%、胜率 41.5%（次日开盘就涨停的不计入），留存段没有检验",
    },
}
ENTRY = "次日开盘价"
SCORED = ("Z1", "Z2", "L5", "S5", "R")
CANDIDATES = (("L5", "L"), ("S5", "S"))
HISTORY_DAYS = 30
SEED_DAYS = 10


def version(key: str) -> str:
    if key == "R":
        return broken_board.VERSION
    return limit_v2.VERSION if key in dict(CANDIDATES) else types.VERSION


def window_features(bars: pd.DataFrame, industry: pd.DataFrame, asof: str) -> pd.DataFrame:
    """窗口内每天每只股票的类型特征，口径和回测一致；bars 须含此前至少 MIN_DAYS + 20 个交易日。"""
    frames = [f.sort_values("date") for f in style_picks._frames(bars)]
    order = {d: i for i, d in enumerate(sorted(bars.date.unique()))}
    parts = [types.stock_features(f, order, MIN_DAYS) for f in frames]
    rows = pd.concat([p for p in parts if len(p)], ignore_index=True)
    # 每一天用当天生效的行业，和回测一致；行业三日涨幅、昨日涨停只数要用到前几天
    rows = attach_industry(rows, industry.loc[industry["start"] <= asof])
    rows["six"] = rows.code.str[-6:]
    rows = types.day_features(rows)
    rows["stock_name"] = rows.six.map(bars[bars.date == asof].set_index("code")["name"])
    return rows


def features(bars: pd.DataFrame, industry: pd.DataFrame, asof: str) -> pd.DataFrame:
    rows = window_features(bars, industry, asof)
    return rows[rows.date == asof].copy()


def candidate_rows(
    window: pd.DataFrame, state: dict | None, asof: str
) -> tuple[pd.DataFrame | None, dict | None]:
    """asof 当天的 v2 特征和滚动后的涨停史状态；状态表接不上时返回 None，当天不出候选。"""
    if state is None or state["asof"] > asof or state["asof"] < window.date.min():
        return None, state
    rows, state = limit_v2.extend(window[window.date <= asof], state, asof)
    return rows[rows.date == asof], state


def score_table(candidates: pd.DataFrame, v2_model: dict[str, Any]) -> pd.DataFrame:
    """当天全部首板池股票（未涨停未跌停）的 v2 分数和名次；事件预测用它给消息点名的股票排序。"""
    scored = limit_v2.top(candidates, v2_model["S"], "S", n=len(candidates))
    return pd.DataFrame(
        {
            "date": scored.date.to_numpy(),
            "code": scored.six.to_numpy(),
            "name": scored.stock_name.to_numpy(),
            "score": scored.p.round(5).to_numpy(),
            "rank": np.arange(1, len(scored) + 1),
            "style": scored["style"].to_numpy(),
        }
    )


def choose(
    rows: pd.DataFrame,
    model: dict[str, Any],
    candidates: pd.DataFrame | None = None,
    v2_model: dict[str, Any] | None = None,
) -> dict[str, pd.DataFrame]:
    """各规则当天选出的行；Z1、Z2 各一只并带分数。candidates 为空时两份候选名单当天留空。"""
    out = {}
    for key, name in (("Z1", "all"), ("Z2", "open")):
        pool = types.limit_pool(rows, key == "Z1")
        out[key] = types.top_pick(pool, model[name]) if len(pool) else pool.assign(p=np.nan)
    for key, pool in CANDIDATES:
        out[key] = (
            rows.iloc[0:0].assign(p=np.nan, style="")
            if candidates is None or v2_model is None
            else limit_v2.top(candidates, v2_model[pool], pool)
        )
    out["E"] = rows[types.type_pullback5(rows)].sort_values("amt", ascending=False).assign(p=np.nan)
    out["F"] = rows[types.type_rebound(rows)].sort_values("amt", ascending=False).assign(p=np.nan)
    out["R"] = broken_board.top(rows).assign(p=np.nan)
    return out


def next_day(bars: pd.DataFrame, code: str, signal_date: str) -> tuple[bool, str | None] | None:
    """次日是否涨停，以及没涨停时是哪种情况；次日还没到返回 None。"""
    g = bars[bars.code == code].sort_values("date").reset_index(drop=True)
    days = sorted(bars.date.unique())
    if signal_date not in days or days.index(signal_date) + 1 >= len(days):
        return None
    after = g[g.date == days[days.index(signal_date) + 1]]
    if after.empty:
        return False, "次日停牌"
    r = after.iloc[0]
    up, _ = styles.limit_prices(r.prev_close, styles.limit_pct(f"x.{code}", r.date))
    if r.close >= up - styles.EPS:
        return True, None
    return False, limit_v2.miss(r.open / r.prev_close - 1, bool(r.high >= up - styles.EPS))


def next_limit(bars: pd.DataFrame, code: str, signal_date: str) -> bool | None:
    out = next_day(bars, code, signal_date)
    return None if out is None else out[0]


def update_ledger(
    ledger: pd.DataFrame,
    chosen: dict[str, pd.DataFrame],
    bars: pd.DataFrame,
    asof: str,
    recorded: str | None = None,
) -> pd.DataFrame:
    ledger = ledger.reindex(columns=LEDGER_COLS).astype(object)
    have = set(zip(ledger.signal_date, ledger.rule, ledger.version, ledger.code, strict=True))
    new = [
        {
            "signal_date": asof,
            "rule": key,
            "version": version(key),
            "code": r.six,
            "name": r.stock_name,
            "entry": ENTRY,
            "recorded": recorded or asof,
            "score": round(float(r.p), 4) if np.isfinite(r.p) else None,
            "style": getattr(r, "style", None) or None,
        }
        for key, picks in chosen.items()
        for r in picks.itertuples()
        if (asof, key, version(key), r.six) not in have
    ]
    if new:
        ledger = pd.concat(
            [ledger, pd.DataFrame(new, columns=LEDGER_COLS).astype(object)], ignore_index=True
        )
    first = bars.date.min()
    for idx in ledger.index:
        row = ledger.loc[idx]
        if row.signal_date < first:
            continue
        if pd.isna(row.next_limit) and row.rule in SCORED:
            hit = next_day(bars, row.code, row.signal_date)
            if hit is not None:
                ledger.at[idx, "next_limit"] = float(hit[0])  # 和重新读入后的写法一致
                if row.version == limit_v2.VERSION:
                    ledger.at[idx, "miss"] = hit[1]
        if pd.notna(row.r5) or row.status in ("次日停牌", "开盘涨停买不到"):
            continue
        for name, value in style_picks.outcomes(bars, row.code, row.signal_date, row.rule).items():
            if pd.isna(ledger.at[idx, name]):
                ledger.at[idx, name] = value
    return ledger.sort_values(["signal_date", "rule", "code"]).reset_index(drop=True)


def forward(ledger: pd.DataFrame, key: str) -> dict[str, Any]:
    rows = ledger[(ledger.rule == key) & (ledger.version == version(key))]
    hit = pd.to_numeric(rows.next_limit, errors="coerce").dropna()
    done = pd.to_numeric(rows.loc[rows.status == "已买入", "r1"], errors="coerce").dropna()
    return {
        "since": rows.signal_date.min() if len(rows) else None,
        "picked": int(len(rows)),
        "judged": int(len(hit)),
        "hits": int(hit.sum()),
        "unbuyable": int(rows.status.isin(["次日停牌", "开盘涨停买不到"]).sum()),
        "completed": int(len(done)),
        "mean_net": round(float((done - types.COST).mean()), 5) if len(done) else None,
    }


def _num(value: Any) -> float | None:
    return style_picks._num(value)


def market_view(market: dict[str, Any], asof: str) -> dict[str, Any] | None:
    """当天已发布的盘后数据里和复盘有关的事实；日期对不上就不用。"""
    pools = market.get("limit_pools") or {}
    if market.get("asof") != asof or str(pools.get("date", "")) != asof.replace("-", ""):
        return None
    sealed = pools.get("zt_rows") or []
    by_code = {str(r.get("code")): r for r in sealed}
    flow = market.get("board_flow") or {}
    concept = {str(r.get("name")): r for r in flow.get("concept") or []}

    def stock(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "code": str(r.get("code")),
            "name": r.get("name"),
            "streak": r.get("streak"),
            "amount": _num(r.get("amount")),
            "first_seal": r.get("first_seal"),
        }

    themes = []
    for tag in (market.get("themes") or {}).get("tags") or []:
        members = [by_code[c] for c in tag.get("codes") or [] if c in by_code]
        if len(members) < 2:
            continue
        top = max(members, key=lambda r: (r.get("streak") or 0, -(_num(r.get("amount")) or 0)))
        big = max(members, key=lambda r: _num(r.get("amount")) or 0)
        board = concept.get(str(tag.get("tag")))
        themes.append(
            {
                "tag": tag.get("tag"),
                "sealed": len(members),
                "max_streak": max((r.get("streak") or 0) for r in members),
                "amount": sum(_num(r.get("amount")) or 0 for r in members),
                "seal_fund": sum(_num(r.get("seal_fund")) or 0 for r in members),
                "highest": stock(top),
                "largest": stock(big),
                "names": [r.get("name") for r in members[:10]],
                "board_net": _num(board.get("main_net")) if board else None,
                "board_pct": _num(board.get("pct_chg")) if board else None,
            }
        )
    themes.sort(key=lambda t: (-t["sealed"], -t["amount"]))

    def boards(rows: list[dict[str, Any]], n: int) -> dict[str, Any]:
        clean = [
            {"name": r.get("name"), "net": _num(r.get("main_net")), "pct": _num(r.get("pct_chg"))}
            for r in rows
            if _num(r.get("main_net")) is not None
        ]
        clean.sort(key=lambda r: -r["net"])
        return {
            "in": [r for r in clean if r["net"] > 0][:n],
            "out": [r for r in clean[::-1] if r["net"] < 0][:n],
        }

    breadth = market.get("breadth") or {}
    sentiment = pools.get("sentiment") or {}
    margin = (market.get("margin") or {}).get("data") or {}
    news = market.get("news") or {}
    sources = market.get("sources") or {}
    return {
        "generated_at": market.get("generated_at"),
        "up": breadth.get("up"),
        "down": breadth.get("down"),
        "amount": _num(breadth.get("amount_yuan")),
        "amount_prev": _num(breadth.get("amount_prev_yuan")),
        "sealed": pools.get("zt"),
        "broken": pools.get("zb"),
        "limit_down": pools.get("dt"),
        "break_rate": _num(pools.get("break_rate")),
        "max_streak": pools.get("max_streak"),
        "prev_sealed_n": sentiment.get("yzt_n"),
        "prev_sealed_mean_pct": _num(sentiment.get("yzt_mean_pct")),
        "themes": themes[:12],
        "flow": {
            "provider": (flow.get("provider") or {}).get("concept"),
            "fetched_at": (sources.get("board_flow_concept") or {}).get("fetched_at"),
            "concept": boards(flow.get("concept") or [], 8),
            "industry": boards(flow.get("industry") or [], 8),
        },
        "margin": {
            "date": margin.get("date"),
            "balance": _num(margin.get("fin_balance_all")),
            "change_20d": _num(margin.get("fin_balance_all_change_20d")),
        }
        if margin.get("date")
        else None,
        "news": [
            {k: n.get(k) for k in ("source", "time", "title", "url")}
            for n in [*(news.get("cls") or [])[:8], *(news.get("eastmoney") or [])[:4]]
            if n.get("title")
        ],
    }


def history(ledger: pd.DataFrame, asof: str) -> list[dict[str, Any]]:
    """连板候选和首板候选最近若干个信号日的逐日记录，新的在前。"""
    rows = ledger[ledger.rule.isin([k for k, _ in CANDIDATES]) & (ledger.signal_date <= asof)]
    days = sorted(rows.signal_date.unique())[-HISTORY_DAYS:]
    cols = [
        "rule", "version", "code", "name", "score", "next_limit", "status", "entry_price", "r1",
        "recorded", "style", "miss",
    ]  # fmt: skip
    out = []
    for day in reversed(days):
        part = rows[rows.signal_date == day].sort_values(["rule", "score"], ascending=[True, False])
        out.append(
            {
                "date": day,
                "picks": json.loads(
                    part[cols].astype(object).where(part[cols].notna(), None).to_json(orient="records")
                ),
            }
        )
    return out


def _pick(r: Any, reasons: dict[str, str], cards: dict[str, dict] | None = None) -> dict[str, Any]:
    return {
        "card": (cards or {}).get(r.six),
        "code": r.six,
        "name": r.stock_name,
        "close": round(float(r.close), 2),
        "pct": round(float(r.ret) * 100, 2),
        "streak": int(r.streak),
        "prev_streak": int(r.pstreak),
        "touched": bool(r.touch),
        "oneword": bool(r.oneword),
        "industry_sealed": int(r.ind_lim),
        "amount": float(r.amt),
        "volume_ratio": round(float(r.vr), 2) if np.isfinite(r.vr) else None,
        "last_limit_days": int(r.lastlim) if r.lastlim < 999 else None,
        "score": round(float(r.p), 4) if np.isfinite(r.p) else None,
        "style": getattr(r, "style", None) or None,
        "reason": reasons.get(r.six),
    }


def build(
    rows: pd.DataFrame,
    chosen: dict[str, pd.DataFrame],
    ledger: pd.DataFrame,
    result: dict[str, Any],
    asof: str,
    market: dict[str, Any] | None = None,
    styles_payload: dict[str, Any] | None = None,
    v2_result: dict[str, Any] | None = None,
    candidates: pd.DataFrame | None = None,
    v2_model: dict[str, Any] | None = None,
    named: dict[str, dict] | None = None,
) -> dict[str, Any]:
    view = market_view(market or {}, asof)
    reasons = {
        str(r.get("code")): r.get("reason")
        for r in ((market or {}).get("limit_pools") or {}).get("zt_rows") or []
        if view and r.get("reason")
    }
    m20 = float(rows.m20.iloc[0]) if len(rows) and np.isfinite(rows.m20.iloc[0]) else None
    model = result["limit_model"]
    weak = m20 is not None and m20 < WEAK_M20
    cards = {
        key: pick_cards.cards(
            chosen[key], candidates, v2_model and v2_model[pool], pool, market, asof, v2_result, named, weak
        )
        for key, pool in CANDIDATES
    }
    rules = []
    for key, rule in RULES.items():
        recent = ledger[(ledger.rule == key) & (ledger.signal_date < asof)].tail(40)
        rules.append(
            {
                "key": key,
                **rule,
                "picks": [_pick(r, reasons, cards.get(key)) for r in chosen[key].head(12).itertuples()],
                "picked_total": int(len(chosen[key])),
                "forward": forward(ledger, key),
                "recent": json.loads(
                    recent.astype(object).where(recent.notna(), None).to_json(orient="records")
                ),
            }
        )
    registered = None
    if styles_payload and styles_payload.get("asof") == asof:
        registered = [
            {
                "key": r["key"],
                "name": r["name"],
                "names": [p["name"] for p in r["picks"]],
                "net_mean": r["backtest"]["net_mean"],
                "passed": r["backtest"]["passed"],
            }
            for r in styles_payload.get("rules") or []
        ]
    return {
        "schema": SCHEMA,
        "version": types.VERSION,
        "asof": asof,
        "evidence_level": "exploratory",
        "note": "按规则选出的记录，不是买入建议。类型和打分模型都没有预先登记，回测属于探索；"
        "历史上没有一种类型在三个时段都稳定赚钱。",
        "market": view,
        "regime": {
            "m20": round(m20, 4) if m20 is not None else None,
            "weak": m20 is not None and m20 < WEAK_M20,
            "rule": result["regime"]["rule"],
        },
        "rules": rules,
        "plan": {**pick_cards.PLAN, "frozen_for": asof},
        "limit_version": limit_v2.VERSION,
        "candidates": [
            {"key": key, "top_n": limit_v2.TOP_N, **v2_result[pool]} for key, pool in CANDIDATES
        ]
        if v2_result
        else None,
        "history": history(ledger, asof),
        "registered": registered,
        "backtest": {
            "range": result["range"],
            "sessions": result["sessions"],
            "cost": result["cost"],
            "hold": result["hold"],
            "segments": result["segments"],
            "types": result["types"],
            "combos": {
                "tested": result["combos"]["tested"],
                "stable": [
                    {k: c[k] for k in ("type", "gap", "hold", "n", "win", "daymean", "seg")}
                    for c in result["combos"]["stable"]
                ],
            },
            "regime": result["regime"],
            "limit_model": {
                k: {s: model[k][s] for s in ("dev", "test", "test_years")} for k in ("all", "open")
            },
        },
    }


def candidate_news(asof: str) -> dict[str, dict] | None:
    """信号日及之前两天财联社电报点名的股票；取不到返回 None，理由卡里写明缺失。"""
    import requests

    from research.data import event_forecast

    since, until = pick_cards.news_window(asof)
    if datetime.now(event_forecast.CN) - until > timedelta(days=5):
        return None  # 电报接口翻不回太久以前，补跑旧日期时不取
    try:
        return event_forecast.named(event_forecast.fetch_news(since, requests.Session()), since, until)
    except (requests.RequestException, RuntimeError, KeyError, ValueError) as error:
        print(f"::warning::财联社电报没有取到：{error}")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asof", required=True)
    parser.add_argument("--cache-dir", type=Path, default=style_picks.DEFAULT_CACHE)
    parser.add_argument("--previous", type=Path, help="上一份留存账本；不存在时从空账本开始")
    parser.add_argument("--market", type=Path, help="当天的 market_latest.json")
    parser.add_argument("--styles", type=Path, help="当天的 style_picks_latest.json")
    parser.add_argument("--state", type=Path, help="上一份涨停史状态表；不存在时用仓库里的初始表")
    parser.add_argument("--out", type=Path, default=Path("out/review"))
    args = parser.parse_args(argv)
    bars = style_picks.collect(args.asof, args.cache_dir)
    industry = pd.read_csv(style_picks.IND_HISTORY, dtype=str).sort_values(["code", "start"])
    result = json.loads(RESULT.read_text(encoding="utf-8"))
    v2_model = json.loads((V2_DIR / "model.json").read_text(encoding="utf-8"))
    v2_result = json.loads((V2_DIR / "result.json").read_text(encoding="utf-8"))
    state = (args.state and limit_v2.read_state(args.state)) or limit_v2.read_state(
        V2_DIR / "state_seed.csv"
    )
    previous = (
        pd.read_csv(args.previous, dtype=str)
        if args.previous and args.previous.is_file()
        else pd.DataFrame(columns=LEDGER_COLS)
    ).reindex(columns=LEDGER_COLS)
    for column in ("entry_price", "r1", "r3", "r5", "score", "next_limit"):
        previous[column] = pd.to_numeric(previous[column], errors="coerce")
    today = max(args.asof, datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d"))
    ledger = previous
    missed = style_picks.missed_sessions(previous, bars, args.asof)
    new = [k for k, _ in CANDIDATES]
    seed = (
        []
        if previous.rule.isin(new).any()
        else sorted(d for d in bars.date.unique() if d < args.asof)[-SEED_DAYS:]
    )
    for day in sorted({*missed, *seed}):
        earlier = bars[bars.date <= day]
        window = window_features(earlier, industry, day)
        cand, state = candidate_rows(window, state, day)
        past = choose(window[window.date == day], result["limit_model"], cand, v2_model)
        if day not in missed:  # 新加的候选规则第一次运行：只补这两条，其余规则不动
            past = {k: v if k in new else v.iloc[0:0] for k, v in past.items()}
        ledger = update_ledger(ledger, past, earlier, day, today)
        print(f"补记 {day}")
    window = window_features(bars, industry, args.asof)
    rows = window[window.date == args.asof].copy()
    cand, state = candidate_rows(window, state, args.asof)
    if cand is None:
        print(f"::warning::涨停史状态表（截至 {state and state['asof']}）接不上 {args.asof}，当天不出候选")
    chosen = choose(rows, result["limit_model"], cand, v2_model)
    ledger = update_ledger(ledger, chosen, bars, args.asof, today)
    payload = build(
        rows,
        chosen,
        ledger,
        result,
        args.asof,
        style_picks._load(args.market),
        style_picks._load(args.styles),
        v2_result,
        cand,
        v2_model,
        candidate_news(args.asof),
    )
    args.out.mkdir(parents=True, exist_ok=True)
    ledger.to_csv(args.out / "daily_review_ledger.csv", index=False)
    if cand is not None:
        limit_v2.write_state(state, args.out / "limit_v2_state.csv")
        if v2_model is not None:
            score_table(cand, v2_model).to_csv(args.out / SCORES, index=False)
    (args.out / "daily_review_latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"{args.asof}: " + " ".join(f"{k}={len(v)}" for k, v in chosen.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
