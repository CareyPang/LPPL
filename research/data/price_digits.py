"""盘口数字：对子顶 / 对子底每日扫描与行业集体新高提示。

口径和回测结果见 docs/price_digits_v1.md。数字形态本身在回测里没有带来差别，
这里输出的是盘面记录；有回测支持的只有“高位放量跌破”和“行业集体新高”两项。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from research.data import breadth

SCHEMA = "price_digits_v1"
TYPES = ("", "豹子", "AABB", "ABAB", "拖拉机", "对子")
WINDOW = 120  # 极值窗口：此前 120 个交易日
CCI_N = 14
TOP = {"wait": 5, "vol": 2.0}  # 顶：5 日内放量收盘跌破该 K 线最低价
BOTTOM = {"wait": 10, "vol": 1.5}  # 底：10 日内放量收盘突破该 K 线最高价
TECH_L1 = ("电子", "计算机", "通信")  # “科技”合并警告用的申万一级行业
IND_WINDOW, IND_MIN, IND_ALERT, IND_WATCH = 60, 15, 0.40, 0.30
LIST_DAYS = {"top": 30, "bottom": 60}
PLAIN_DAYS = 5  # 既不是新高 / 新低、CCI 也没过线的，只保留最近 5 个交易日
SPIKE = {"up": 0.03, "back": 0.03, "min_members": 15, "alert": 0.30, "days": 60}  # 冲高回落：最高价比前收盘高 3% 以上，收盘比最高价低 3% 以上
VOID_DAYS = 10
KEEP_DAYS, BACKFILL = 260, 200
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE = ROOT / "data" / "cache" / "digits"
IND_HISTORY = ROOT / "data" / "market" / "sw_industry_history.csv"
IND_CODES = ROOT / "data" / "market" / "sw_industry_codes.csv"
CONCEPTS = ROOT / "data" / "market" / "concept_members.csv"
NAMES_MAX = 80
TECH_NAMES_MAX = 400  # 科技三个行业合计，冲高回落的名单更长
CONCEPT_RANK = 20
BAR_COLS = ["date", "market", "code", "name", "prev_close", "high", "low", "close", "volume"]
EVIDENCE = {
    "sample": "2015-01 至 2025-09 全部沪深 A 股；超额 = 之后 20 个交易日涨跌减同期全市场等权平均；"
    "标准在 2015–2018 年选定，2019–2021、2022–2025 两段只验证",
    "digits": "五种数字形态与普通数字的结果没有稳定差别，顶、底两侧都是如此",
    "bottom": "120 日新低 + CCI 超卖 + 放量突破：72 套标准的超额，五种形态在 −2.1% 到 +1.3% 之间，普通数字在 −1.5% 到 +0.6% 之间，三段方向不一致，未跑赢市场",
    "top_warn": "120 日新高 + CCI 超买 + 5 日内 2 倍量收盘跌破该 K 线最低价：之后 20 日超额 "
    "−5.6% / −2.5% / −3.5%（三段），约三分之二跑输市场",
    "marks": "最高价是五种形态的日子，之后 20 日超额（按天平均，三段）：CCI 没过 100 的 −1.1% / +0.1% / +0.1%，"
    "CCI 高于 100、没创 120 日新高的 −2.7% / −0.4% / −1.2%，CCI 高于 100、又创 120 日新高的 −1.5% / −0.5% / −2.0%；普通数字同样分组结果相同。"
    "CCI 高于 100 之后偏弱，三段方向一致；是否创新高没有再带来稳定差别。底部一侧 CCI 低于 −100、创 120 日新低之后都没有跑赢",
    "industry": "申万二级行业当天创 60 日新高的股票占比 ≥ 40%：之后 20 日行业超额 −1.1% / −1.3% / −1.2%（三段）",
    "day_high": "不要求新高、只看当天最高价：五种形态之后 20 日超额 −0.0% / −0.0% / −0.1%（三段），和普通数字没有差别；"
    "最高价是整数的 −0.8% / −0.6% / −0.7%",
    "spike": "冲高回落（最高价比前收盘高 3% 以上、收盘比最高价低 3% 以上）之后 20 日超额：普通数字 −1.4% / −1.2% / −1.2%，"
    "五种形态 −1.5% / −1.2% / −1.4%，整数 −1.7% / −2.5% / −2.3%（三段）",
    "industry_spike": "申万二级行业当天冲高回落的股票占比 ≥ 30%：之后 20 日行业超额 −0.8% / −1.1% / −0.7%（三段）；"
    "其中最高价是形态的占比高低没有带来差别",
    "tech_spike": "电子、计算机、通信三个申万一级行业合计冲高回落占比 ≥ 30%：2015–2025 年只有 72 天，之后 20 日科技股相对全市场 "
    "+1.7% / −1.7% / +1.8%（三段，43 / 10 / 19 天），方向不一致，回测不支持把它当作偏弱的提示",
}


def classify(cents: int) -> str:
    """按最高价或最低价（分）判断形态；小数为 00 不算。"""
    whole, dec = divmod(int(cents), 100)
    if dec == 0 or whole < 1:
        return ""
    a, b, unit = dec // 10, dec % 10, whole % 10
    if a == b == unit:
        return "豹子"
    if whole >= 10 and a == b and (whole // 10) % 10 == unit:
        return "AABB"
    if whole >= 10 and whole % 100 == dec:
        return "ABAB"
    if a == unit + 1 and b == a + 1:
        return "拖拉机"
    return "对子" if a == b else ""


def classify_high(cents: int) -> str:
    """当日最高价一栏的分类：五种形态之外，小数为 00 的记作“整数”。"""
    return "整数" if int(cents) >= 100 and int(cents) % 100 == 0 else classify(cents)


def day_highs(bars: pd.DataFrame, industry: pd.DataFrame) -> dict[str, Any]:
    """当日最高价是形态或整数的股票（不要求新高），和行业集体冲高回落记录。"""
    days = sorted(bars["date"].unique())
    asof = days[-1]
    d = bars.loc[bars["date"] >= days[-min(SPIKE["days"], len(days))]].copy()
    d = d.loc[d["prev_close"] > 0]
    d["up"] = d["high"] / d["prev_close"] - 1
    d["back"] = d["close"] / d["high"] - 1
    d["spike"] = (d["up"] >= SPIKE["up"] - 1e-9) & (d["back"] <= -SPIKE["back"] + 1e-9)
    d["type"] = [classify_high(c) for c in _cents(d["high"].to_numpy())]
    d["pattern"] = d["type"] != ""
    d = pd.merge_asof(
        d.assign(_d=pd.to_datetime(d["date"])).sort_values("_d"),
        industry.assign(_d=pd.to_datetime(industry["start"])).sort_values("_d")[["_d", "code", "l1", "l2"]],
        on="_d", by="code",
    ).drop(columns="_d")
    d["both"] = d["spike"] & d["pattern"]
    today = d.loc[d["date"] == asof]
    items = [
        {"code": r.code, "name": r.name, "price": round(float(r.high), 2), "type": r.type,
         "up_pct": round(float(r.up) * 100, 1), "back_pct": round(float(r.back) * 100, 1),
         "close": round(float(r.close), 2), "spike": bool(r.spike), "l2": None if pd.isna(r.l2) else r.l2}
        for r in today.loc[today["pattern"]].sort_values(["spike", "back"], ascending=[False, True]).itertuples(index=False)
    ]
    grouped = d.loc[d["l2"].notna()].groupby(["date", "l1", "l2"]).agg(
        n=("code", "size"), k=("spike", "sum"), p=("both", "sum")).reset_index()
    grouped = grouped.loc[(grouped["n"] >= SPIKE["min_members"]) & (grouped["k"] >= SPIKE["alert"] * grouped["n"])]
    rows = []
    for row in grouped.itertuples(index=False):
        day = d.loc[(d["date"] == row.date) & (d["l2"] == row.l2) & d["spike"]].sort_values("back")
        rows.append({
            "date": row.date, "l1": row.l1, "l2": row.l2, "n": int(row.n), "spike": int(row.k),
            "share_pct": round(float(row.k / row.n) * 100, 1), "pattern": int(row.p),
            "pattern_names": [f"{r.name} {r.high:.2f}" for r in day.loc[day["both"]].itertuples(index=False)][:NAMES_MAX],
            "spike_names": day["name"].tolist()[:NAMES_MAX],
            "spike_codes": day["code"].tolist()[:NAMES_MAX],
        })
    rows.sort(key=lambda r: (r["date"], r["share_pct"]), reverse=True)
    tech_rows = []
    tech = d.loc[d["l1"].isin(TECH_L1)]
    for date, day in tech.groupby("date"):
        n, k = len(day), int(day["spike"].sum())
        if n < SPIKE["min_members"] or k < SPIKE["alert"] * n:
            continue
        parts = day.groupby("l2").agg(n=("code", "size"), k=("spike", "sum")).reset_index()
        parts = parts.loc[parts["n"] >= SPIKE["min_members"]].assign(share=lambda x: x["k"] / x["n"]).sort_values("share", ascending=False)
        both = day.loc[day["both"]].sort_values("back")
        hit = day.loc[day["spike"]].sort_values("back")
        tech_rows.append({
            "date": date, "l1": list(TECH_L1), "n": n, "spike": k, "share_pct": round(k / n * 100, 1),
            "pattern": int(len(both)),
            "pattern_names": [f"{r.name} {r.high:.2f}" for r in both.itertuples(index=False)][:NAMES_MAX],
            "spike_names": hit["name"].tolist()[:TECH_NAMES_MAX],
            "spike_codes": hit["code"].tolist()[:TECH_NAMES_MAX],
            "parts": [{"l2": r.l2, "n": int(r.n), "spike": int(r.k), "share_pct": round(float(r.share) * 100, 1)}
                      for r in parts.itertuples(index=False)],
        })
    tech_rows.sort(key=lambda r: r["date"], reverse=True)
    return {
        "tech_alert": next((r for r in tech_rows if r["date"] == asof), None),
        "tech_history": [{k: v for k, v in r.items() if k not in ("spike_names", "spike_codes")}
                         for r in tech_rows if r["date"] != asof],
        "asof": asof, "stocks": int(len(today)), "pattern": int(today["pattern"].sum()),
        "spike": int(today["spike"].sum()), "both": int(today["both"].sum()),
        "items": items,
        "alerts": [r for r in rows if r["date"] == asof],
        "history": [r for r in rows if r["date"] != asof],
    }


def _cents(prices: np.ndarray) -> np.ndarray:
    return np.rint(np.asarray(prices, dtype=float) * 100).astype(np.int64)


def _td_count(close: np.ndarray, down: bool) -> np.ndarray:
    out = np.zeros(len(close), dtype=int)
    for i in range(4, len(close)):
        hit = close[i] < close[i - 4] if down else close[i] > close[i - 4]
        out[i] = out[i - 1] + 1 if hit else 0
    return out


def _cci(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    tp = pd.Series((high + low + close) / 3)
    mean = tp.rolling(CCI_N).mean()
    mad = tp.rolling(CCI_N).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    return ((tp - mean) / (0.015 * mad)).to_numpy()


def load_industry(history: Path = IND_HISTORY, codes: Path = IND_CODES) -> pd.DataFrame:
    hist = pd.read_csv(history, dtype={"code": str, "start": str, "ind": str})
    names = pd.read_csv(codes, dtype={"ind": str})
    return hist.merge(names, on="ind", how="left").sort_values(["code", "start"])


def industry_asof(industry: pd.DataFrame, day: str) -> pd.DataFrame:
    """每只股票在 day 当天的申万归属（只用计入日期不晚于 day 的记录）。"""
    valid = industry.loc[industry["start"] <= day]
    return valid.groupby("code").tail(1).set_index("code")[["l1", "l2", "l3"]]


def _stock_events(g: pd.DataFrame) -> tuple[list[dict[str, Any]], np.ndarray]:
    n = len(g)
    high, low, close, prev, vol = (
        g[c].to_numpy(dtype=float) for c in ("high", "low", "close", "prev_close", "volume")
    )
    dates = g["date"].to_numpy()
    ratio = np.ones(n)
    ratio[1:] = prev[1:] / close[:-1]
    factor = np.cumprod(ratio)  # 除权日前后的价格按前收盘折算后再比较
    ah, al, ac = high / factor, low / factor, close / factor
    s_high, s_low = pd.Series(ah), pd.Series(al)
    new_high60 = (ah > s_high.shift(1).rolling(IND_WINDOW).max().to_numpy())
    if n <= WINDOW:
        return [], new_high60
    cci = _cci(ah, al, ac)
    vr = vol / pd.Series(vol).shift(1).rolling(5).mean().to_numpy()
    code, name = str(g["code"].iloc[-1]), str(g["name"].iloc[-1])
    limit = 0.05 if "ST" in name.upper() else 0.20 if code.startswith(("30", "688", "689")) else 0.10
    limit_up = (close >= np.round(prev * (1 + limit), 2) - 0.005) & (close == high)
    limit_dn = (close <= np.round(prev * (1 - limit), 2) + 0.005) & (close == low)
    out: list[dict[str, Any]] = []
    for side, a, raw, rule in (("top", ah, high, TOP), ("bottom", al, low, BOTTOM)):
        series = s_high if side == "top" else s_low
        if side == "top":
            record, hot = a > series.shift(1).rolling(WINDOW).max().to_numpy(), cci > 100
        else:
            record, hot = a < series.shift(1).rolling(WINDOW).min().to_numpy(), cci < -100
        idx = np.arange(max(n - LIST_DAYS[side], WINDOW), n)  # 新高 / 新低和 CCI 只作标记，不作门槛
        if not len(idx):
            continue
        nine = _td_count(ac, side == "bottom")
        for t in idx:
            kind = classify(_cents(raw[t]))
            if not kind:
                continue
            later = slice(t + 1, n)
            if side == "top":
                broken = np.flatnonzero(ah[later] > ah[t])
                cross = (ac[later] < al[t]) & ~limit_dn[later]
                line = low[t]
            else:
                broken = np.flatnonzero(al[later] < al[t])
                cross = (ac[later] > ah[t]) & ~limit_up[later]
                line = high[t]
            dead = int(broken[0]) if len(broken) else None
            hits = np.flatnonzero(cross & (vr[later] >= rule["vol"]))
            hit = int(hits[0]) if len(hits) and hits[0] < rule["wait"] else None
            if hit is not None and dead is not None and dead < hit:
                hit = None
            elapsed = int(n - 1 - t)
            event = {
                "date": str(dates[t]),
                "price": round(float(raw[t]), 2),
                "type": kind,
                "nine": bool(nine[t] >= 9),
                "record": bool(record[t]),  # 是否高于（低于）此前 WINDOW 日的最高（最低）
                "cci": bool(hot[t]),  # 顶 CCI > 100，底 CCI < −100
                "line": round(float(line / factor[t] * factor[-1]), 2),  # 折算到最新价格口径，和最新收盘可比
                "close": round(float(close[-1]), 2),
                "from_price_pct": round(float(ac[-1] / a[t] - 1) * 100, 2),
                "confirm_date": None,
                "void_date": None,
            }
            if hit is not None:
                event["confirm_date"] = str(dates[t + 1 + hit])
            if dead is not None:
                event["void_date"] = str(dates[t + 1 + dead])
            if side == "top":
                event["status"] = (
                    "void" if dead is not None else "warn" if hit is not None
                    else "waiting" if elapsed < rule["wait"] else "record"
                )
            else:
                if dead is not None:
                    event["status"] = "void"  # 最低价被跌破，这个底不算
                elif hit is not None:
                    j = t + 1 + hit
                    event["status"] = "fell_back" if (ac[j + 1 :] < ah[t]).any() else "broke_out"
                else:
                    event["status"] = "waiting" if elapsed < rule["wait"] else "expired"
            event["days_left"] = max(rule["wait"] - elapsed, 0) if event["status"] == "waiting" else None
            event["side"] = side
            out.append(event)
    return out, new_high60


def scan(bars: pd.DataFrame, industry: pd.DataFrame, concepts: pd.DataFrame | None = None) -> dict[str, Any]:
    """bars：最近若干交易日的全市场日线（未复权盘面价）；返回发布用的结构。"""
    bars = bars.sort_values(["market", "code", "date"]).reset_index(drop=True)
    days = sorted(bars["date"].unique())
    asof = days[-1]
    owner = industry_asof(industry, asof)
    events: list[dict[str, Any]] = []
    flags: list[pd.DataFrame] = []
    for (_, code), g in bars.groupby(["market", "code"], sort=False):
        found, new_high = _stock_events(g)
        name = str(g["name"].iloc[-1])
        ind = owner.loc[code] if code in owner.index else None
        for event in found:
            event.update(
                code=code, name=name,
                l1=None if ind is None else ind["l1"],
                l2=None if ind is None else ind["l2"],
                l3=None if ind is None or pd.isna(ind["l3"]) else ind["l3"],
            )
            events.append(event)
        flags.append(pd.DataFrame({
            "date": g["date"].to_numpy(), "code": code, "name": name,
            "new_high": new_high, "pattern": [bool(classify(c)) for c in _cents(g["high"].to_numpy())],
        }))
    events.sort(key=lambda e: (e["date"], e["code"]), reverse=True)
    recent = days[-min(VOID_DAYS, len(days))]  # 已跌破的底只保留最近 10 个交易日出现的
    plain = days[-min(PLAIN_DAYS, len(days))]
    tops, bottoms = (
        [e for e in events if e["side"] == side and e["date"] >= (
            recent if e["status"] == "void" and (e["record"] or e["cci"])
            else plain if not (e["record"] or e["cci"]) else ""
        )]
        for side in ("top", "bottom")
    )

    def by_industry(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        live = [e for e in items if e["status"] != "void" and e["l2"]]
        if not live:
            return []
        frame = pd.DataFrame(live)
        rows = [
            {"l1": l1, "l2": l2, "count": int(sub["code"].nunique()), "names": sub["name"].drop_duplicates().tolist()[:12]}
            for (l1, l2), sub in frame.groupby(["l1", "l2"])
        ]
        return sorted(rows, key=lambda r: -r["count"])[:20]

    def by_concept(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """各概念里有几只股票在名单上，按只数排名；成分是快照日的名单。"""
        live = [e for e in items if e["status"] != "void"]
        if not live or concepts is None or concepts.empty:
            return []
        size = concepts.groupby("concept")["code"].nunique()
        frame = pd.DataFrame(live)[["code", "name", "date"]].merge(concepts[["concept", "code"]], on="code")
        rows = []
        for concept, sub in frame.groupby("concept"):
            stocks = sub.drop_duplicates("code")
            rows.append({
                "concept": concept, "count": int(len(stocks)), "n": int(size[concept]),
                "share_pct": round(float(len(stocks) / size[concept] * 100), 1),
                "today": int(stocks.loc[stocks["date"] == asof, "code"].nunique()),
                "names": stocks["name"].tolist()[:12],
            })
        return sorted(rows, key=lambda r: (-r["count"], -r["share_pct"], r["concept"]))[:CONCEPT_RANK]

    n_stocks = int(bars.loc[bars["date"] == asof, "code"].nunique())
    traded = set(bars.loc[bars["date"] == asof, "code"])
    history: list[dict[str, Any]] = []
    concept_rows: list[dict[str, Any]] = []
    if flags:
        flag = pd.concat(flags, ignore_index=True)
        flag = flag.loc[flag["date"] >= days[min(IND_WINDOW, len(days) - 1)]]
        concept_rows = _concept_rows(flag, concepts)
        # 行业按每个交易日当时的归属，不用今天的归属回填
        flag = pd.merge_asof(
            flag.assign(_d=pd.to_datetime(flag["date"])).sort_values("_d"),
            industry.assign(_d=pd.to_datetime(industry["start"])).sort_values("_d")[["_d", "code", "l1", "l2"]],
            on="_d", by="code",
        ).drop(columns="_d")
        flag = flag.loc[flag["l2"].notna()]
        flag["pat_high"] = flag["new_high"] & flag["pattern"]
        grouped = flag.groupby(["date", "l1", "l2"]).agg(
            n=("code", "size"), k=("new_high", "sum"), p=("pat_high", "sum")
        ).reset_index()
        grouped = grouped.loc[grouped["n"] >= IND_MIN]
        grouped["share"] = grouped["k"] / grouped["n"]
        for row in grouped.loc[grouped["share"] >= IND_WATCH].itertuples(index=False):
            day = flag.loc[(flag["date"] == row.date) & (flag["l2"] == row.l2)]
            members = day.loc[day["pat_high"], "name"]
            history.append({
                "date": row.date, "l1": row.l1, "l2": row.l2, "n": int(row.n), "new_high": int(row.k),
                "share_pct": round(float(row.share) * 100, 1), "pattern_tops": int(row.p),
                "pattern_names": members.tolist()[:12], "level": "alert" if row.share >= IND_ALERT else "watch",
                "high_names": day.loc[day["new_high"], "name"].tolist()[:NAMES_MAX],
            })
        history.sort(key=lambda r: (r["date"], r["share_pct"]), reverse=True)
    return {
        "schema": SCHEMA,
        "asof": asof,
        "source": {"provider": "通达信盘后数据 · 申万行业分类", "days": len(days), "first_day": days[0],
                   "stocks": n_stocks},
        "params": {"window": WINDOW, "cci": CCI_N, "top": TOP, "bottom": BOTTOM,
                   "industry": {"window": IND_WINDOW, "min_members": IND_MIN, "alert": IND_ALERT, "watch": IND_WATCH},
                   "list_days": LIST_DAYS, "plain_days": PLAIN_DAYS, "void_days": VOID_DAYS, "spike": SPIKE},
        "evidence": EVIDENCE,
        "tops": tops,
        "bottoms": bottoms,
        "industries": {"top": by_industry(tops), "bottom": by_industry(bottoms)},
        "day_high": day_highs(bars, industry),
        "alerts": [r for r in history if r["date"] == asof],
        "alert_history": [r for r in history if r["date"] != asof][:120],
        "concepts": {
            "snapshot": None if concepts is None or concepts.empty else str(concepts["snapshot"].max()),
            "boards": 0 if concepts is None or concepts.empty else int(concepts["concept"].nunique()),
            "top": by_concept(tops),
            "bottom": by_concept(bottoms),
            # 全市场同一口径的占比，用来对照某个概念是不是比平常多
            "market_pct": {
                side: round(len(live) / max(len(traded | live), 1) * 100, 1)
                for side, live in (
                    # 名单里含当天停牌的股票，分母把它们补上；已退市的不算
                    (side, {e["code"] for e in items if e["status"] != "void"}) for side, items in (("top", tops), ("bottom", bottoms))
                )
            },
            "today": [r for r in concept_rows if r["date"] == asof and r["new_high"] >= IND_WATCH * r["n"]][:CONCEPT_RANK],
            "history": [r for r in concept_rows if r["date"] != asof and r["new_high"] >= IND_ALERT * r["n"]][:60],
        },
    }


def _concept_rows(flag: pd.DataFrame, concepts: pd.DataFrame | None) -> list[dict[str, Any]]:
    """概念板块当天创 60 日新高的占比。成分是快照日的名单，不是当时的名单，只作记录不报警。"""
    if concepts is None or concepts.empty:
        return []
    joined = flag.merge(concepts[["concept", "code"]], on="code")
    joined["pat_high"] = joined["new_high"] & joined["pattern"]
    rows = []
    for (date, concept), day in joined.groupby(["date", "concept"]):
        if len(day) < IND_MIN:
            continue
        high = day.loc[day["new_high"]]
        rows.append({
            "date": date, "concept": concept, "n": int(len(day)), "new_high": int(len(high)),
            "share_pct": round(len(high) / len(day) * 100, 1), "pattern_tops": int(day["pat_high"].sum()),
            "pattern_names": day.loc[day["pat_high"], "name"].tolist()[:12],
            "high_names": high["name"].tolist()[:NAMES_MAX],
        })
    return sorted(rows, key=lambda r: (r["date"], r["share_pct"]), reverse=True)


def load_concepts(path: Path = CONCEPTS) -> pd.DataFrame:
    if not Path(path).is_file():
        return pd.DataFrame(columns=["concept", "code", "name", "snapshot"])
    return pd.read_csv(path, dtype=str)


def _stocks(records: pd.DataFrame) -> pd.DataFrame:
    frame = breadth.filter_a_shares(records)
    frame = frame.loc[frame["market"].isin(["sh", "sz"]) & frame["high"].gt(0) & frame["low"].gt(0)]
    return frame[BAR_COLS]


def _fetch(day: str, retries: int) -> pd.DataFrame:
    error: Exception | None = None
    for _ in range(retries):
        try:
            return _stocks(breadth.tdx_daily_package(day))
        except Exception as exc:  # 当天的包未发布或下载失败
            error = exc
    raise RuntimeError(f"failed to fetch TDX package for {day}: {error}") from error


def collect(asof: str, cache_dir: Path = DEFAULT_CACHE, workers: int = 3, retries: int = 3) -> pd.DataFrame:
    cache_dir = Path(cache_dir)
    path = cache_dir / "bars.parquet"
    cached = pd.read_parquet(path) if path.is_file() else pd.DataFrame(columns=BAR_COLS)
    cached = cached.loc[cached["date"] <= asof]
    calendar = [d.date().isoformat() for d in breadth._trading_dates(asof)]
    if not calendar or calendar[-1] != asof:
        raise RuntimeError(f"{asof} is not the latest closed trading date in the calendar")
    wanted = calendar[-BACKFILL:] if cached.empty else [d for d in calendar if d > cached["date"].max()]
    have = set(cached["date"].unique())
    missing = [d for d in wanted if d not in have]
    parts = [cached]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        parts += list(pool.map(lambda d: _fetch(d, retries), missing))
    bars = pd.concat(parts, ignore_index=True).drop_duplicates(["date", "market", "code"], keep="last")
    keep = sorted(bars["date"].unique())[-KEEP_DAYS:]
    bars = bars.loc[bars["date"] >= keep[0]].sort_values(["date", "market", "code"]).reset_index(drop=True)
    if bars["date"].max() != asof or bars["date"].nunique() <= WINDOW + CCI_N:
        raise RuntimeError("daily bar cache is incomplete")
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".parquet", delete=False) as stream:
        temporary = stream.name
    bars.to_parquet(temporary)
    os.replace(temporary, path)
    return bars


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asof", required=True)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=Path("out/digits/digits_latest.json"))
    parser.add_argument("--concepts", type=Path, default=CONCEPTS, help="概念成分名单；文件不存在时用仓库里的名单")
    args = parser.parse_args(argv)
    result = scan(collect(args.asof, args.cache_dir), load_industry(), load_concepts(args.concepts if args.concepts.is_file() else CONCEPTS))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    print(f"{args.out}: {result['asof']} tops={len(result['tops'])} bottoms={len(result['bottoms'])} "
          f"alerts={len(result['alerts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
