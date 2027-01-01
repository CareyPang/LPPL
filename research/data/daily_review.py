"""每日复盘：题材和资金归纳、各类型当天选出的股票、次日涨停打分最高的一只，以及留存账本。

类型和打分模型来自 research.eval.short_term_types（探索，未登记检验）；连板候选和首板候选
用 research.eval.limit_v2（开发段定版，留存段只验一次）。这里只读当天已发布的盘后数据和
近期日线，不重新回测。账本只追加：已写入的记录不改，之后只回填空白结果。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from research.data import pullback_watch, style_picks
from research.eval import limit_v2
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
LIQUIDITY_MIN_YUAN = 3e8
CLEAN_SEAL_AMP_MAX_PCT = 8.5
LR9_CLEAN_AMP_MAX_PCT = 11.0
ROTTEN_BOARD_AMP_MIN_PCT = 11.0
EARLY_BRAKE_BOMB_RATE = 0.40
RULES = {
    "Z1": {
        "name": "次日涨停打分第一（含一字板）",
        "signal": "当天收盘涨停、涨跌幅限制 10% 的股票里，模型打分最高的一只",
    },
    "Z2": {
        "name": "次日涨停打分第一（不含一字板）",
        "signal": "同上，但去掉当天一字板的股票",
    },
    "L3": {
        "name": "连板精选（L-R7 过门槛，最多 3 只，可空仓）",
        "signal": "当天收盘涨停、涨跌幅限制 10% 的股票里，按 L_bh（买得到且涨停）模型打分 ≥ 0.265 最多取 3 只；"
        "配次日 09:25 高开 +2%~+6%（L-R8）与次日收盘不封板离场（X2）纪律观察",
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
}
ENTRY = "次日开盘价"
SCORED = ("Z1", "Z2", "L3", "L5", "S5")
CANDIDATES = (("L5", "L"), ("S5", "S"))
HISTORY_DAYS = 30
SEED_DAYS = 10


def version(key: str) -> str:
    if key == "L3":
        return limit_v2.LBH_VERSION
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
    lbh_model: dict[str, Any] | None = None,
) -> dict[str, pd.DataFrame]:
    """各规则当天选出的行；Z1、Z2 各一只并带分数。candidates 为空时候选名单当天留空。"""
    out = {}
    for key, name in (("Z1", "all"), ("Z2", "open")):
        pool = types.limit_pool(rows, key == "Z1")
        out[key] = types.top_pick(pool, model[name]) if len(pool) else pool.assign(p=np.nan)
    lbh_tree = (lbh_model or {}).get("L_bh")
    lbh_thr = float((lbh_model or {}).get("threshold", limit_v2.LBH_THRESHOLD))
    lbh_top = int((lbh_model or {}).get("max_picks", limit_v2.LBH_TOP_N))
    out["L3"] = (
        rows.iloc[0:0].assign(p=np.nan, style="")
        if candidates is None or lbh_tree is None
        else limit_v2.top_r7(candidates, lbh_tree, threshold=lbh_thr, n=lbh_top)
    )
    for key, pool in CANDIDATES:
        out[key] = (
            rows.iloc[0:0].assign(p=np.nan, style="")
            if candidates is None or v2_model is None
            else limit_v2.top(candidates, v2_model[pool], pool)
        )
    out["E"] = rows[types.type_pullback5(rows)].sort_values("amt", ascending=False).assign(p=np.nan)
    out["F"] = rows[types.type_rebound(rows)].sort_values("amt", ascending=False).assign(p=np.nan)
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
                if row.version in (limit_v2.VERSION, limit_v2.LBH_VERSION):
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


def outcomes_x2(bars: pd.DataFrame, code: str, signal_date: str, max_hold: int = 5) -> dict[str, Any]:
    """按 X2 卖点纪律与 L-R8 开盘区间核算次日开盘后的真实结果（含一字跌停卖不出顺延）。"""
    g = bars[bars.code == code].sort_values("date").reset_index(drop=True)
    hit = g.index[g.date == signal_date]
    if not len(hit):
        return {}
    i = int(hit[0])
    days = sorted(bars.date.unique())
    pos = {d: k for k, d in enumerate(days)}
    if pos[signal_date] + 1 >= len(days):
        return {}
    e = i + 1
    if e >= len(g) or pos[g.date[e]] != pos[signal_date] + 1:
        return {"status": "次日停牌"}
    adj = np.cumprod((g.close / g.prev_close).to_numpy(float))
    scale = adj / g.close.to_numpy(float)
    up_e, _ = styles.limit_prices(g.prev_close[e], styles.limit_pct(f"x.{code}", g.date[e]))
    open_e = float(g.open[e])
    open_pct = open_e / float(g.prev_close[e]) - 1
    if open_e >= up_e - styles.EPS:
        return {"status": "开盘涨停买不到", "open_pct": round(open_pct, 5), "in_r8": False}
    lo, hi = limit_v2.LBH_OPEN_WINDOW
    in_r8 = lo <= open_pct < hi
    entry_adj = open_e * scale[e]
    out: dict[str, Any] = {
        "status": "已买入",
        "open_pct": round(open_pct, 5),
        "in_r8": in_r8,
    }
    # X2 卖出：从买入次日（e+1）起最多持有 max_hold 天；收盘未封涨停当天收盘走（一字跌停卖不出则顺延）
    last = min(e + max_hold - 1, len(g) - 1)
    for k in range(e + 1, last + 1):
        up_k, dn_k = styles.limit_prices(g.prev_close[k], styles.limit_pct(f"x.{code}", g.date[k]))
        sealed_up = float(g.close[k]) >= up_k - styles.EPS
        locked_down = (
            float(g.close[k]) <= dn_k + styles.EPS
            and float(g.high[k]) <= dn_k + styles.EPS
        )
        if locked_down and k < last:
            continue  # 一字跌停当日卖不出，顺延下一交易日
        if not sealed_up or k == last:
            out["r_x2"] = round(float(adj[k] / entry_adj - 1), 5)
            out["x2_days"] = int(k - e)
            out["x2_locked_down"] = bool(locked_down)
            break
    return out


def _lhb_veto_index(payload: dict[str, Any] | None, asof: str) -> dict[str, list[str]]:
    """从当日 lhb_seats_latest.json 提取个股排雷原因（红灯散户接盘、橙灯做T/砸盘、核心游资大额出货）。"""
    if not payload or not isinstance(payload, dict):
        return {}
    p_asof = str(payload.get("asof") or payload.get("trade_date") or "")
    badge = str(payload.get("date_badge") or "")
    if p_asof and p_asof != asof:
        return {}
    if not p_asof and asof.replace("-", ".") not in badge and asof not in badge:
        return {}

    alerts: dict[str, list[str]] = {}
    st = payload.get("strategy") or {}
    for it in st.get("escape_red") or []:
        c = str(it.get("code") or "").strip()
        if c:
            alerts.setdefault(c, []).append(f"龙虎榜红灯（{it.get('tag') or '散户接盘'}）")
    for it in st.get("caution_orange") or []:
        c = str(it.get("code") or "").strip()
        if c:
            alerts.setdefault(c, []).append(f"龙虎榜橙灯（{it.get('tag') or '做T/强兑现'}）")

    # 检查已识别游资（如彩田路等）在单只标的上的大额净出货（>=1000万）
    # 若该股同日已由彩田合体/单核重仓主导进入 strategy.picks（净买远大于配角卖盘），不因另一配角游资小卖单误否决
    caitian_dom_codes = {
        str(it.get("code") or "").strip()
        for it in (st.get("picks") or [])
        if it.get("caitian_pick") and not it.get("caitian_exit")
    }
    by_code_yz: dict[str, dict[str, float]] = {}
    for grp in payload.get("youzi") or []:
        alias = str(grp.get("alias") or "").strip()
        if not alias:
            continue
        for ch in grp.get("chips") or []:
            c = str(ch.get("code") or "").strip()
            if not c:
                continue
            amt = float(ch.get("amount") or 0.0)
            side = str(ch.get("side") or "")
            net_map = by_code_yz.setdefault(c, {})
            net_map[alias] = net_map.get(alias, 0.0) + (amt if side == "in" else -amt if side == "out" else 0.0)
    for c, alias_map in by_code_yz.items():
        if c in caitian_dom_codes and alias_map.get("彩田路", 0.0) > 0:
            continue
        sellers = [f"{al}净卖{abs(v)/1e4:.0f}万" for al, v in alias_map.items() if v <= -1e7]
        if sellers:
            alerts.setdefault(c, []).append("龙虎榜游资出货（" + "、".join(sellers[:2]) + "）")
    return alerts


def _lhb_positive_index(payload: dict[str, Any] | None, asof: str) -> dict[str, dict[str, Any]]:
    """从当日 lhb_seats_latest.json 提取纯买锁仓精选命中（彩田合体/单核主导/经验贝叶斯正期望/机构纯买），供龙头正向共振高亮。"""
    if not payload or not isinstance(payload, dict):
        return {}
    p_asof = str(payload.get("asof") or payload.get("trade_date") or "")
    badge = str(payload.get("date_badge") or "")
    if p_asof and p_asof != asof:
        return {}
    if not p_asof and asof.replace("-", ".") not in badge and asof not in badge:
        return {}
    out: dict[str, dict[str, Any]] = {}
    st = payload.get("strategy") or {}
    for it in st.get("picks") or []:
        c = str(it.get("code") or "").strip()
        if c and c not in out:
            out[c] = {
                "tag": str(it.get("tag") or "龙虎榜纯买精选"),
                "caitian_combo": bool(it.get("caitian_combo")),
                "caitian_pick": bool(it.get("caitian_pick") or it.get("caitian_combo")),
                "eb_positive": bool(it.get("eb_positive")),
                "net": float(it.get("net") or 0.0),
            }
    return out


def _score_utility_map(
    df_sub: pd.DataFrame | None,
    utility_model: dict[str, Any] | None,
) -> dict[str, tuple[float, bool, bool]]:
    """对候选集合计算单调效用回归树预测值与 P75（L-R9 入选线）/ P82（高确信线）标记。"""
    if df_sub is None or df_sub.empty or not isinstance(utility_model, dict):
        return {}
    tree_spec = utility_model.get("model")
    if not isinstance(tree_spec, dict) or not tree_spec.get("trees"):
        return {}
    try:
        ux = limit_v2.utility_X(df_sub)
        preds = limit_v2.predict_reg(tree_spec, ux)
    except Exception:
        return {}
    p75 = float(utility_model.get("p75_threshold", 0.02188))
    p82 = float(utility_model.get("p82_threshold", 0.0277))
    out: dict[str, tuple[float, bool, bool]] = {}
    for code_six, val in zip(df_sub["six"].astype(str), preds, strict=False):
        if np.isfinite(val):
            v = float(val)
            out[code_six] = (round(v, 4), bool(v >= p75), bool(v >= p82))
    return out


def _norm_seal_hhmm(val: Any) -> str | None:
    s = str(val or "").strip()
    if not s:
        return None
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) >= 4:
        return f"{digits[:2]}:{digits[2:4]}"
    return None


def _pick(
    r: Any,
    reasons: dict[str, str],
    abnormal: dict[str, dict[str, Any]] | None = None,
    first_seals: dict[str, str] | None = None,
    lhb_alerts: dict[str, list[str]] | None = None,
    lhb_positives: dict[str, dict[str, Any]] | None = None,
    utility_scores: dict[str, tuple[float, bool, bool]] | None = None,
) -> dict[str, Any]:
    ab = (abnormal or {}).get(r.six)
    amt = float(r.amt)
    first_seal = (first_seals or {}).get(r.six)
    seal_hhmm = _norm_seal_hhmm(first_seal)
    is_late_seal = bool(seal_hhmm and seal_hhmm >= "14:30")
    lhb_reasons = list((lhb_alerts or {}).get(r.six) or [])
    raw_amp = getattr(r, "amp", np.nan)
    amp_pct = round(float(raw_amp) * 100.0, 2) if (raw_amp is not None and np.isfinite(raw_amp)) else None
    is_clean_seal = bool(amp_pct is not None and amp_pct <= CLEAN_SEAL_AMP_MAX_PCT and not bool(r.oneword))
    u_triple = (utility_scores or {}).get(r.six)
    u_score = u_triple[0] if u_triple is not None else None
    u_p75 = bool(u_triple[1]) if u_triple is not None else False
    u_high = bool(u_triple[2]) if u_triple is not None else False
    pos_hit = (lhb_positives or {}).get(r.six)

    flags: list[str] = []
    veto_reasons: list[str] = []
    if bool(r.oneword):
        flags.append("一字无量（次日可能买不到）")
    if amt < LIQUIDITY_MIN_YUAN:
        msg = "成交额<3亿（防滑点）"
        flags.append(msg)
        veto_reasons.append(msg)
    if is_late_seal:
        msg = f"14:30后尾盘偷袭板（{seal_hhmm}首封）"
        flags.append(msg)
        veto_reasons.append(msg)
    if int(r.ind_lim) <= 1 and int(r.streak) >= 1:
        msg = "同业独苗（缺板块共振）"
        flags.append(msg)
        veto_reasons.append(msg)
    if ab and (ab.get("near") or ab.get("triggered")):
        rem = ab.get("remaining_pp")
        ab_msg = "已触发异动" if ab.get("triggered") else f"距异动红线约 {float(rem):.1f}pp" if rem is not None else "临近异动红线"
        flags.append(ab_msg)
        if ab.get("triggered"):
            veto_reasons.append("已触发异动")
    if amp_pct is not None and amp_pct > ROTTEN_BOARD_AMP_MIN_PCT:
        flags.append(f"日内高振幅烂板（振幅{amp_pct:.1f}%>11%，L-R9实证回撤显著）")
    for lr in lhb_reasons:
        flags.append(lr)
        veto_reasons.append(lr)

    lr9_clean_pass = bool(
        not veto_reasons
        and not bool(r.oneword)
        and u_p75
        and (amp_pct is None or amp_pct <= LR9_CLEAN_AMP_MAX_PCT)
    )
    lhb_resonance: str | None = None
    conviction_tags: list[str] = []
    if pos_hit and not veto_reasons:
        if pos_hit.get("caitian_combo"):
            lhb_resonance = "★ 龙头×彩田合体共振"
        elif pos_hit.get("caitian_pick"):
            lhb_resonance = "★ 龙头×彩田纯买共振"
        elif pos_hit.get("eb_positive"):
            lhb_resonance = "★ 龙头×EB正期望席位共振"
        else:
            lhb_resonance = "★ 龙头×龙虎榜纯买共振"
        conviction_tags.append(lhb_resonance)
    if lr9_clean_pass:
        conviction_tags.append("★ L-R9净效用精选(留存PF 1.84)")
    elif u_high and not veto_reasons:
        conviction_tags.append("效用高确信(≥P82)")
    if is_clean_seal and not veto_reasons:
        conviction_tags.append(f"低振幅干净板({amp_pct:.1f}%)")

    return {
        "code": r.six,
        "name": r.stock_name,
        "close": round(float(r.close), 2),
        "pct": round(float(r.ret) * 100, 2),
        "streak": int(r.streak),
        "prev_streak": int(r.pstreak),
        "touched": bool(r.touch),
        "oneword": bool(r.oneword),
        "first_seal": first_seal,
        "industry_sealed": int(r.ind_lim),
        "amount": amt,
        "volume_ratio": round(float(r.vr), 2) if np.isfinite(r.vr) else None,
        "last_limit_days": int(r.lastlim) if r.lastlim < 999 else None,
        "score": round(float(r.p), 4) if np.isfinite(r.p) else None,
        "amplitude_pct": amp_pct,
        "clean_seal": is_clean_seal,
        "utility_score": u_score,
        "utility_p75": u_p75,
        "utility_high": u_high,
        "lr9_clean_pass": lr9_clean_pass,
        "lhb_resonance": lhb_resonance,
        "conviction_tags": conviction_tags,
        "style": getattr(r, "style", None) or None,
        "reason": reasons.get(r.six),
        "liquidity_ok": amt >= LIQUIDITY_MIN_YUAN,
        "lone_wolf": int(r.ind_lim) <= 1,
        "late_seal": is_late_seal,
        "abnormal_near": bool(ab and (ab.get("near") or ab.get("triggered"))),
        "lhb_alerts": lhb_reasons,
        "risk_flags": flags,
        "vetoed": len(veto_reasons) > 0,
        "veto_reasons": veto_reasons,
    }


def _abnormal_index(payload: dict[str, Any] | None, asof: str) -> dict[str, dict[str, Any]]:
    if not payload or payload.get("asof") != asof:
        return {}
    return {str(it.get("code")): it for it in (payload.get("items") or []) if it.get("code")}


DUAL_MODES_SPEC: dict[str, Any] = {
    "win_mode": {
        "key": "win_mode",
        "name": "模式 A · 唯一龙头锁溢价版（胜率优先）",
        "entry_rule": "仅取过风控硬否决后的第 1 名唯一龙头（rk==1）+ 非退潮（~G1）+ 次日 09:25 竞价 +3%～+8%",
        "exit_rule": "E7 锁溢价纪律：买入日（T+1）封涨停，则 T+2 不开一字即在早盘开盘落袋溢价；T+1 未封板收盘离场",
        "open_window": [0.03, 0.08],
        "tune_17_22": {"n": 160, "bh": 0.525, "win_03": 0.562, "mean_03": 0.0038, "win_06": 0.556, "mean_06": 0.0008, "pl_03": 0.84},
        "val_23_24": {"n": 65, "bh": 0.585, "win_03": 0.662, "mean_03": 0.0155, "win_06": 0.646, "mean_06": 0.0125, "pl_03": 0.68, "pos_years": "2/2"},
        "recheck_25_26": {"n": 61, "bh": 0.541, "win_03": 0.623, "mean_03": 0.0067, "win_06": 0.623, "mean_06": 0.0037, "pl_03": 0.70, "pos_years": "2/2"},
        "tradeoff": "三段扣 0.6% 滑点胜率均 >55%（55.6%–64.6%），连亏期短；代价是切掉连板长尾大妖，盈亏比 0.68–0.84（25–26 为历史重算口径）。",
    },
    "x2_mode": {
        "key": "x2_mode",
        "name": "模式 B · L-R8 封板骑行版（盈亏比优先）",
        "entry_rule": "过风控硬否决前 3 只（rk≤3）+ 非退潮（~G1）+ 次日 09:25 竞价 +2%～+6%",
        "exit_rule": "E1_x2 骑板纪律：买入日（T+1）封板续拿（最多 5 日），哪天收盘未封涨停当日离场",
        "open_window": [0.02, 0.06],
        "tune_17_22": {"n": 328, "bh": 0.463, "win_03": 0.448, "mean_03": 0.0262, "mean_06": 0.0232, "pl_03": 1.89},
        "val_23_24": {"n": 130, "bh": 0.462, "win_03": 0.438, "mean_03": 0.0115, "mean_06": 0.0085, "pl_03": 1.52, "pos_years": "2/2"},
        "recheck_25_26": {"n": 161, "bh": 0.516, "win_03": 0.503, "mean_03": 0.0182, "mean_06": 0.0152, "pl_03": 1.40, "pos_years": "2/2"},
        "tradeoff": "长期单笔期望最高、盈亏比 1.40–1.89，适合博连板主升；但胜率 44%–50%，须承受分歧期连亏（25–26 为历史重算口径）。",
    },
}


def _l_r7_summary(
    chosen_l3: pd.DataFrame | None,
    ledger: pd.DataFrame,
    lbh_model: dict[str, Any] | None,
    reasons: dict[str, str],
    abnormal: dict[str, dict[str, Any]],
    bars: pd.DataFrame | None = None,
    first_seals: dict[str, str] | None = None,
    lhb_alerts: dict[str, list[str]] | None = None,
    lhb_positives: dict[str, dict[str, Any]] | None = None,
    utility_model: dict[str, Any] | None = None,
    regime_blocked: bool = False,
    early_brake: bool = False,
    bomb_rate: float | None = None,
) -> dict[str, Any] | None:
    if lbh_model is None or chosen_l3 is None:
        return None
    l3_rows = ledger[(ledger.rule == "L3") & (ledger.version == limit_v2.LBH_VERSION)]
    r8_rets: list[float] = []
    x2_rets: list[float] = []
    if bars is not None and not bars.empty and not l3_rows.empty:
        for r in l3_rows.itertuples():
            res = outcomes_x2(bars, str(r.code), str(r.signal_date))
            if res.get("status") == "已买入" and res.get("r_x2") is not None:
                x2_rets.append(float(res["r_x2"]))
                if res.get("in_r8"):
                    r8_rets.append(float(res["r_x2"]))
    u_map = _score_utility_map(chosen_l3, utility_model)
    raw_picks = [
        _pick(
            r,
            reasons,
            abnormal,
            first_seals=first_seals,
            lhb_alerts=lhb_alerts,
            lhb_positives=lhb_positives,
            utility_scores=u_map,
        )
        for r in chosen_l3.itertuples()
    ]
    clean_picks = [p for p in raw_picks if not p.get("vetoed")]
    clean_picks.sort(
        key=lambda p: (
            0 if p.get("lr9_clean_pass") else 1,
            -(p.get("utility_score") if p.get("utility_score") is not None else -9.0),
            -(p.get("score") or 0.0),
        )
    )
    lr9_picks = (
        []
        if (regime_blocked or early_brake)
        else [p for p in clean_picks if p.get("lr9_clean_pass")][:2]
    )
    vetoed_picks = [p for p in raw_picks if p.get("vetoed")]
    return {
        "key": "L3",
        "version": lbh_model.get("version", limit_v2.LBH_VERSION),
        "threshold": float(lbh_model.get("threshold", limit_v2.LBH_THRESHOLD)),
        "max_picks": int(lbh_model.get("max_picks", limit_v2.LBH_TOP_N)),
        "open_window": list(lbh_model.get("open_window", limit_v2.LBH_OPEN_WINDOW)),
        "open_rule": "L-R8 执行观察：次日 09:25 开盘涨幅 +2%（含）至 +6%（不含）；唯一龙头锁溢价模式取 #1 + +3%～+8%",
        "exit_rule": "骑板模式（X2）：T+1 收盘未封涨停离场（不踩 T+2 早盘竞价核按钮割肉坑），封板续拿；锁溢价模式（E7）：T+1 封板后 T+2 不开一字早盘落袋",
        "slippage_note": "短线实盘须按双边 0.5%–0.8% 含滑点口径评估；已自动硬否决拦截成交额<3亿、14:30后尾盘板、同业独苗、触发异动及龙虎榜做T/散户/游资出货标的。",
        "train_to": (lbh_model.get("L_bh") or {}).get("train_to"),
        "holdout": lbh_model.get("holdout"),
        "dual_modes": DUAL_MODES_SPEC,
        "utility_upgrade": {
            "clean_seal_desc": (
                "L-R9 净效用精选（过硬否决 + 单调效用≥P75前2 + 炸板率<40% + 振幅≤11% + 09:25 [+2%,+6.5%) + X2 双槽）："
                "23–24 隔离验证 PF 1.63 / 盈亏比 2.03 / 回撤 -20.4%（Calmar 0.89）；"
                "25–26 单次留存盲测胜率 50.0% / 盈亏比 1.84 / PF 1.84（0.6%高滑点 PF 1.70）/ 组合回撤 -17.8%（Calmar 1.56）"
            ),
            "utility_gbm_desc": "双零假设超额（25–26 单次留存）：较同日可买涨停池 +2.82%/笔、较全市场等权 +3.04%/笔",
        },
        "regime_blocked": bool(regime_blocked),
        "early_brake": bool(early_brake),
        "bomb_rate": round(float(bomb_rate), 4) if (bomb_rate is not None and np.isfinite(bomb_rate)) else None,
        "empty_day": len(chosen_l3) == 0,
        "clean_empty": len(clean_picks) == 0,
        "picks": raw_picks,
        "clean_picks": clean_picks,
        "lr9_picks": lr9_picks,
        "vetoed_picks": vetoed_picks,
        "forward": forward(ledger, "L3"),
        "x2_forward": {
            "completed": len(x2_rets),
            "mean_net_03": round(float(np.mean([v - types.COST for v in x2_rets])), 5) if x2_rets else None,
            "mean_net_06": round(float(np.mean([v - 0.006 for v in x2_rets])), 5) if x2_rets else None,
            "r8_completed": len(r8_rets),
            "r8_mean_net_03": round(float(np.mean([v - types.COST for v in r8_rets])), 5) if r8_rets else None,
        },
    }


def _dh_summary(dh_payload: dict[str, Any] | None, asof: str) -> dict[str, Any] | None:
    if not dh_payload or not isinstance(dh_payload.get("date"), str):
        return None
    dh_date = str(dh_payload["date"])

    def _norm(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        out = []
        for s in (items or [])[:8]:
            raw_code = str(s.get("code") or "")
            six = raw_code.split(".")[-1]
            out.append(
                {
                    "code": six,
                    "name": s.get("name") or six,
                    "close": _num(s.get("close")),
                    "pct": _num(s.get("pct")),
                    "cap": _num(s.get("cap")),
                    "streak": s.get("streak"),
                    "gap_days": s.get("gap_days"),
                    "dscore": s.get("dscore"),
                    "miss": list(s.get("miss") or []),
                    "nl20": s.get("nl20"),
                    "h_bt": bool(s.get("h_bt")),
                    "limit_low": _num(s.get("limit_low")),
                    "above20": bool(s.get("above20")),
                    "trend": bool(s.get("trend")),
                    "macd0": bool(s.get("macd0")),
                    "flow1": _num(s.get("flow1")),
                }
            )
        return out

    return {
        "date": dh_date,
        "stale": dh_date != asof,
        "version": dh_payload.get("version"),
        "pool": dh_payload.get("pool"),
        "D": _norm(dh_payload.get("D")),
        "H": _norm(dh_payload.get("H")),
        "note": dh_payload.get("note")
        or "断板反包 D（低位吸筹）/ H（辨识度）仅作每日存档观察；分时买点没有回测，非买入建议。",
    }


def _pullback_watch_summary(
    bars: pd.DataFrame | None,
    asof: str,
    view: dict[str, Any] | None,
    dh_payload: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """构造市场退潮硬停手状态 + 路线二（强势回调 LeaderLab young / 断板反包 D·H）观察池。"""
    if bars is not None and not bars.empty:
        young = pullback_watch.screen_leaderlab_young(bars, asof, max_picks=3)
        mkt_regime = young.get("regime") or pullback_watch.market_regime_snapshot(bars, asof)
    else:
        mkt_regime = {
            "asof": asof,
            "phase": "未知",
            "block_entry": False,
            "reason": "",
            "breadth": None,
            "sealed": view.get("sealed") if view else None,
            "limit_down": view.get("limit_down") if view else None,
        }
        if view and view.get("up") is not None and view.get("down") is not None:
            tot = int(view["up"]) + int(view["down"])
            if tot > 0:
                b = int(view["up"]) / tot
                dt = int(view.get("limit_down") or 0)
                zt = int(view.get("sealed") or 0)
                blk = b < 0.30 or (dt >= 20 and dt > zt)
                parts = []
                if b < 0.30:
                    parts.append(f"上涨占比 {b * 100:.1f}% < 30%")
                if dt >= 20 and dt > zt:
                    parts.append(f"跌停 {dt} 家 ≥ 20 且多于涨停 {zt} 家")
                mkt_regime.update(
                    {
                        "phase": "退潮" if blk else ("冰点" if b < 0.40 else "修复"),
                        "block_entry": blk,
                        "reason": "；".join(parts),
                        "breadth": round(b, 4),
                    }
                )
        young = {
            "asof": asof,
            "regime": mkt_regime,
            "counts": {},
            "picks": [],
            "entry_rule": "次日早盘 09:30–09:40 确认：低开/平开探低（strict5 -4.5%~0%，放宽观察 broad -4%~+1.5%，严禁追高开 >+1.5%），两根 5 分钟低点抬高且收复昨收与分时均价 VWAP，守住动态 MA5；跌破首根低点或 0.8×ATR10 止损。",
            "note": "未传入日线窗口时暂不出早修池。",
        }
    young["mode_eval"] = {
        "strict5_desc": "原版 strict5（-4.5% ≤ 开盘 < 0%）：2017–2026 非退潮日年均 241 只候选（原 5m 复现 B_ATR 2023–2026 仅 19 笔，2021–2022 仅 7 笔）",
        "broad_desc": "放宽观察 broad（-4.0% ≤ 开盘 ≤ +1.5%）：候选量 +37.5%（年均 332 只）；0%~+1.5% 日线开盘三段全正但缺历史 5m 分时复核，高开 >+1.5% 三段全负须回避",
        "report": "reports/leaderlab/mode_relax_eval.md",
    }
    return mkt_regime, {
        "asof": asof,
        "leaderlab_young": young,
        "dh": _dh_summary(dh_payload, asof),
        "track_note": "路线二（强势回调 / 断板反包）与路线一（连板高开加速）方向相反：本线严禁追高开 >+1.5%，须在低开/平开或微幅高开后结合次日早盘分时承接确认；退潮日禁开新仓，非买入建议。",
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
    lbh_model: dict[str, Any] | None = None,
    abnormal_payload: dict[str, Any] | None = None,
    bars: pd.DataFrame | None = None,
    dh_payload: dict[str, Any] | None = None,
    lhb_payload: dict[str, Any] | None = None,
    utility_model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    view = market_view(market or {}, asof)
    zt_rows = ((market or {}).get("limit_pools") or {}).get("zt_rows") or []
    reasons = {
        str(r.get("code")): r.get("reason")
        for r in zt_rows
        if view and r.get("reason")
    }
    first_seals = {
        str(r.get("code")): str(r.get("first_seal"))
        for r in zt_rows
        if view and r.get("first_seal")
    }
    abnormal = _abnormal_index(abnormal_payload, asof)
    lhb_alerts = _lhb_veto_index(lhb_payload, asof)
    lhb_positives = _lhb_positive_index(lhb_payload, asof)
    if utility_model is None and (V2_DIR / "model_utility.json").is_file():
        utility_model = style_picks._load(V2_DIR / "model_utility.json")
    m20 = float(rows.m20.iloc[0]) if len(rows) and np.isfinite(rows.m20.iloc[0]) else None
    model = result["limit_model"]
    rules = []
    for key, rule in RULES.items():
        if key not in chosen:
            continue
        recent = ledger[(ledger.rule == key) & (ledger.signal_date < asof)].tail(40)
        rules.append(
            {
                "key": key,
                **rule,
                "picks": [
                    _pick(r, reasons, abnormal, first_seals=first_seals, lhb_alerts=lhb_alerts)
                    for r in chosen[key].head(12).itertuples()
                ],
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
    mkt_regime, pb_watch = _pullback_watch_summary(bars, asof, view, dh_payload)
    bomb_rate: float | None = None
    if view and view.get("sealed") is not None and view.get("broken") is not None:
        tot_touch = int(view["sealed"] or 0) + int(view["broken"] or 0)
        if tot_touch > 0:
            bomb_rate = int(view["broken"] or 0) / tot_touch
    elif len(rows) and "nlim_d" in rows.columns and "touch" in rows.columns:
        n_touch = int(rows["touch"].sum())
        n_lim = int(rows["lim"].sum()) if "lim" in rows.columns else 0
        if n_touch > 0:
            bomb_rate = max(0.0, 1.0 - n_lim / n_touch)
    early_brake = bool(not mkt_regime.get("block_entry") and bomb_rate is not None and bomb_rate >= EARLY_BRAKE_BOMB_RATE)
    mkt_regime["bomb_rate"] = round(float(bomb_rate), 4) if bomb_rate is not None else None
    mkt_regime["early_brake"] = early_brake
    mkt_regime["early_brake_reason"] = (
        f"全市场炸板率 {bomb_rate * 100:.1f}% ≥ 40%（打板接力退潮早刹预警）" if early_brake and bomb_rate is not None else ""
    )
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
        "market_regime": mkt_regime,
        "rules": rules,
        "limit_version": limit_v2.VERSION,
        "candidates": [
            {"key": key, "top_n": limit_v2.TOP_N, **v2_result[pool]} for key, pool in CANDIDATES
        ]
        if v2_result
        else None,
        "l_r7": _l_r7_summary(
            chosen.get("L3"),
            ledger,
            lbh_model,
            reasons,
            abnormal,
            bars=bars,
            first_seals=first_seals,
            lhb_alerts=lhb_alerts,
            lhb_positives=lhb_positives,
            utility_model=utility_model,
            regime_blocked=bool(mkt_regime.get("block_entry")),
            early_brake=early_brake,
            bomb_rate=bomb_rate,
        ),
        "pullback_watch": pb_watch,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asof", required=True)
    parser.add_argument("--cache-dir", type=Path, default=style_picks.DEFAULT_CACHE)
    parser.add_argument("--previous", type=Path, help="上一份留存账本；不存在时从空账本开始")
    parser.add_argument("--market", type=Path, help="当天的 market_latest.json")
    parser.add_argument("--styles", type=Path, help="当天的 style_picks_latest.json")
    parser.add_argument("--abnormal", type=Path, help="当天的 abnormal_latest.json（异动红线提醒）")
    parser.add_argument("--dh", type=Path, help="最新的断板反包 dh_latest.json（D/H 观察名单）")
    parser.add_argument("--lhb", type=Path, help="当天的 lhb_seats_latest.json（龙虎榜交叉排雷）")
    parser.add_argument("--state", type=Path, help="上一份涨停史状态表；不存在时用仓库里的初始表")
    parser.add_argument("--lbh-model", type=Path, default=V2_DIR / "model_lbh.json", help="L_bh（L-R7）模型文件")
    parser.add_argument("--out", type=Path, default=Path("out/review"))
    args = parser.parse_args(argv)
    bars = style_picks.collect(args.asof, args.cache_dir)
    industry = pd.read_csv(style_picks.IND_HISTORY, dtype=str).sort_values(["code", "start"])
    result = json.loads(RESULT.read_text(encoding="utf-8"))
    v2_model = json.loads((V2_DIR / "model.json").read_text(encoding="utf-8"))
    v2_result = json.loads((V2_DIR / "result.json").read_text(encoding="utf-8"))
    lbh_model = style_picks._load(args.lbh_model) or None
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
        past = choose(window[window.date == day], result["limit_model"], cand, v2_model, lbh_model)
        if day not in missed:  # 新加的候选规则第一次运行：只补这两条，其余规则不动
            past = {k: v if k in new else v.iloc[0:0] for k, v in past.items()}
        ledger = update_ledger(ledger, past, earlier, day, today)
        print(f"补记 {day}")
    window = window_features(bars, industry, args.asof)
    rows = window[window.date == args.asof].copy()
    cand, state = candidate_rows(window, state, args.asof)
    if cand is None:
        print(f"::warning::涨停史状态表（截至 {state and state['asof']}）接不上 {args.asof}，当天不出候选")
    chosen = choose(rows, result["limit_model"], cand, v2_model, lbh_model)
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
        lbh_model=lbh_model,
        abnormal_payload=style_picks._load(args.abnormal),
        bars=bars,
        dh_payload=style_picks._load(args.dh),
        lhb_payload=style_picks._load(args.lhb),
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
