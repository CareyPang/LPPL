"""事件预测：某个时点以前的财联社电报点名了哪些股票 → 按行情打分排序 → 冻结名单 → 事后回填有没有涨停。

三个时点各自冻结一次，冻结后只回填结果：
  pre   盘前（09:15 前）：上一交易日 15:00 之后的消息，预测当天；打分用上一交易日收盘。
  noon  午间（11:30–13:00）：当天 09:15 之后的消息，预测当天下午；午间已涨停的不选。没有回测。
  close 收盘后（20:00 以后，消息截到 22:00）：当天 13:00 之后的消息，预测下一交易日；打分用当天收盘。
名单只含消息直接点名、且在信号日首板池（未涨停、未跌停、非 ST）里有分数的股票；排序只看行情分数，
消息只作理由。逐日回放（2024-02 至 2025-06）里这样选不如不看消息，页面照实写明；不是买入建议。
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from research.eval import limit_v2

from . import market_base as market
from . import theme_catalyst as tc
from .leader_capture import CN, SH_SZ
from .trading_calendar import cn_sessions

LATEST, LEDGER, SCORES = "event_forecast_latest.json", "event_forecast_ledger.csv", "limit_v2_scores.csv"
SECTOR_LEDGER = "event_sector_ledger.csv"
QUOTE_URL = "https://qt.gtimg.cn/q="
PROBE = "sh000001"
PICKS, KEEP, HISTORY = 5, 30, 30
KEY = ["date", "session", "code"]
FROZEN = [
    "name", "status", "order", "score", "score_rank", "score_n", "score_date", "style",
    "n_news", "solo", "kinds", "news", "ref_pct", "ref_touched", "out_reason",
    "window_from", "window_to", "frozen_at",
]  # fmt: skip
FILLED = ["auction_pct", "auction_gate", "am_limited", "am_touched", "pct", "limited", "touched", "open_pct", "miss", "filled_at"]
AUCTION_COLS = ["auction_pct", "auction_gate"]
AM = ["am_limited", "am_touched"]
COLUMNS = KEY + FROZEN + FILLED
SECTOR_KEY = ["date", "session", "theme_id", "code"]
SECTOR_FROZEN = [
    "theme_name", "grade", "ceiling_score", "axes", "concepts", "n_news", "max_level", "news",
    "pool_total", "order", "name", "score", "rank_score", "score_rank", "score_date", "style",
    "matched_concepts", "direct_mention", "memory_zt", "memory_max_streak", "memory_early",
    "ref_pct", "window_from", "window_to", "frozen_at",
]  # fmt: skip
SECTOR_COLUMNS = SECTOR_KEY + SECTOR_FROZEN + FILLED
SESSIONS = {
    "pre": ("盘前", "当天"),
    "noon": ("午间", "当天下午"),
    "close": ("收盘后", "下一交易日"),
}
# 和回放用的关键词一致；一条消息可以属于多类
KINDS = {
    "订单合同": "中标|订单|合同|签署|签订",
    "并购重组": "重组|收购|控制权|实控人|要约|易主|借壳|入主",
    "业绩": "预增|扭亏|同比增长|净利润增|业绩大增|超预期",
    "回购增持": "回购|增持",
    "减持解禁": "减持|解禁",
    "风险": "立案|处罚|退市|问询|监管函|警示|ST|亏损|预亏|下修|终止",
    "异动澄清": "异常波动|异动公告|澄清|风险提示",
    "融资": "定增|定向增发|可转债|配股|募资",
    "涨价": "涨价|提价|价格上调",
    "获批": "获批|批准|注册证|临床|通过审核|过会",
    "合作": "合作|战略协议|框架协议",
    "政策": "国务院|发改委|工信部|印发|政策|规划|意见",
    "AI 机器人芯片": "机器人|算力|芯片|半导体|人工智能|AI|大模型",
    "盘面异动": "涨停|封板|连板|拉升|大涨|走强|异动|活跃",
}
KIND_RE = {k: re.compile(v) for k, v in KINDS.items()}
# 利空：扩充覆盖项目延期、火情事故、停产、解禁、减值、澄清、监管问询等；先剥离反向说法再匹配。
NEG_SKIP = tc.NEG_SKIP
NEG_RE = tc.NEG_RE


def negative(title: str, content: str = "") -> bool:
    return tc.negative(title, content)
BACKTEST = {
    "range": "2024-02 至 2025-06，336 个交易日",
    "note": "逐日回放，每个时点只用当时以前的电报和行情，每天取 5 只，看下一交易日收盘是否涨停；"
    "回放时的行情打分是 v2 之前的版本。午间时点没有历史分时行情，没有回测。",
    "rows": [
        {"label": "不看消息，只用行情打分（对照）", "pre": 16.4, "close": 16.4},
        {"label": "消息点名的股票里行情打分前 5（本栏的选法）", "pre": 11.0, "close": 10.7},
        {"label": "消息点名的全部股票", "pre": 3.7, "close": 3.7},
        {"label": "全体未涨停股票", "pre": 1.5, "close": 1.5},
    ],
}
NOTE = (
    "名单在时点冻结，之后只回填结果。通道 1（直接点名）已升级全文利空黑名单（拦截终止、延期、火情事故、解禁、减值、澄清、减持、预亏等）"
    "并将真实正向催化（订单/重组/业绩/政策/获批等）排在盘面异动复述之前；同时新增通道 2（行业/政策大题材 → 首板先锋映射池，"
    "捕获未直接点名个股的核电/水电/消费/鸿蒙等重磅催化并结合 PIT 题材记忆排序）。上述极性过滤升级与通道 2 尚未回测，"
    "回放基线（约 11%）仍低于纯行情打分（16.4%）。只作前瞻记录和检验，不是买入建议。"
)
SOURCE = (
    "财联社电报（个股点名与行业/政策催化）、东方财富概念成分表与历史涨停记忆（严格 PIT）、"
    "每日复盘 v2 行情打分（首板池）、腾讯行情（冻结与事后回填）"
)


def trading_days(start: str, end: str) -> list[str]:
    return list(cn_sessions(start, end).strftime("%Y-%m-%d"))


def neighbours(day: str) -> tuple[str, str]:
    """day 的上一个和下一个交易日。"""
    stamp = pd.Timestamp(day)
    days = trading_days(
        (stamp - pd.Timedelta(days=20)).date().isoformat(), (stamp + pd.Timedelta(days=20)).date().isoformat()
    )
    return [d for d in days if d < day][-1], [d for d in days if d > day][0]


def plan(now: datetime) -> dict[str, Any] | None:
    """现在该冻结哪个时点：消息窗口、预测的交易日、打分用哪天收盘。不在时点内返回 None。"""
    local = now.astimezone(CN)
    day, hm = local.date().isoformat(), local.strftime("%H:%M")
    if not trading_days(day, day):
        return None
    before, after = neighbours(day)
    at = lambda d, t: datetime.fromisoformat(f"{d}T{t}:00").replace(tzinfo=CN)  # noqa: E731
    if "07:45" <= hm < "09:15":
        return {"session": "pre", "date": day, "score_date": before, "since": at(before, "15:00"), "until": local}
    if "11:30" <= hm < "13:00":
        return {"session": "noon", "date": day, "score_date": before, "since": at(day, "09:15"), "until": local}
    if hm >= "20:00":
        until = min(local, at(day, "22:00"))
        return {"session": "close", "date": after, "score_date": day, "since": at(day, "13:00"), "until": until}
    return None


def fetch_news(since: datetime, session: requests.Session, pages: int = 200) -> list[dict]:
    rows, last = [], ""
    for _ in range(pages):
        params = {"appName": "CailianpressWeb", "os": "web", "sv": "7.7.5",
                  "last_time": str(last), "refresh_type": "1", "rn": "50"}  # fmt: skip
        qs, sign = market._cls_query(params)
        url = f"{market.CLS_ROLL_URL}?{qs}&sign={sign}"
        for attempt in range(3):
            try:
                response = session.get(
                    url, headers={"User-Agent": market.UA, "Referer": "https://www.cls.cn/"}, timeout=15
                )
                response.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(3)
        time.sleep(0.3)
        page = (response.json().get("data") or {}).get("roll_data")
        if not isinstance(page, list):
            raise RuntimeError("CLS response lacks data.roll_data")
        if not page:
            break
        rows += page
        last = page[-1]["ctime"]
        if last < since.timestamp():
            return rows
    raise RuntimeError("财联社电报没有翻到消息窗口的起点")


def named(items: list[dict], since: datetime, until: datetime) -> dict[str, dict]:
    """窗口 [since, until) 内每只被点名的沪深股票：消息条数、是否有只点名它一只的消息、类别、消息列表。"""
    out: dict[str, dict] = {}
    seen = set()
    for item in sorted(items, key=lambda x: int(x["ctime"])):
        stamp = datetime.fromtimestamp(int(item["ctime"]), CN)
        if not since <= stamp < until or item["id"] in seen:
            continue
        seen.add(item["id"])
        stocks = [s for s in item.get("stock_list") or [] if SH_SZ.fullmatch(str(s.get("StockID") or ""))]
        if not stocks:
            continue
        content = str(item.get("content") or "")
        title = str(item.get("title") or "") or content[:40]
        text = f"{title} {content}"
        kinds = [k for k, pattern in KIND_RE.items() if pattern.search(text)]
        recap = tc.is_recap_text(title, content)
        for s in stocks:
            sname = str(s.get("name") or "")
            row = out.setdefault(
                s["StockID"][2:],
                {"name": sname, "n_news": 0, "solo": False, "kinds": [], "news": [], "neg": ""},
            )
            if len(stocks) == 1 and negative(title, content):
                row["neg"] = title[:60]
            elif len(stocks) > 1:
                hit = tc.multi_stock_negative(title, content, sname, recap)
                if hit:
                    row["neg"] = f"{hit}｜{title[:50]}"
            row["n_news"] += 1
            row["solo"] |= len(stocks) == 1
            row["kinds"] += [k for k in kinds if k not in row["kinds"]]
            row["news"].append({"id": str(item["id"]), "time": stamp.strftime("%Y-%m-%d %H:%M"), "title": title[:80]})
    for row in out.values():
        pol, grade, tier = tc.classify_stock_catalyst(row)
        row["polarity"], row["grade"], row["tier"] = pol, grade, tier
    return out


def parse_quotes(text: str, day: str) -> dict[str, dict]:
    """腾讯行情；只接受行情日期等于 day 且当天有成交的记录。"""
    out = {}
    for line in text.strip().split(";"):
        f = line.split("~")
        if len(f) < 49 or f[30][:8] != day.replace("-", ""):
            continue
        try:
            price, prev, opened, high, top, pct = (float(f[i]) for i in (3, 4, 5, 33, 47, 32))
        except ValueError:
            continue
        if price <= 0 or top <= 0 or prev <= 0 or opened <= 0 or f[6] in ("0", ""):
            continue
        out[f[2]] = {
            "pct": pct,
            "limited": price >= top - 1e-6,
            "touched": high >= top - 1e-6,
            "open_pct": (opened / prev - 1) * 100,
        }
    return out


def fetch_quotes(codes: list[str], session: requests.Session) -> tuple[str, str, dict[str, dict]]:
    """返回 (行情日期, 时分秒, 个股行情)；日期和时间取自上证指数，个股只收同一天的。"""
    names = [("sh" if c[0] == "6" else "sz") + c for c in sorted(set(codes))]
    out: dict[str, dict] = {}
    day = clock = ""
    for i in range(0, max(len(names), 1), 60):
        response = session.get(QUOTE_URL + ",".join([PROBE, *names[i : i + 60]]), timeout=15)
        response.raise_for_status()
        probe, _, rest = response.content.decode("gbk", "replace").partition(";")
        f = probe.split("~")
        if PROBE not in probe or len(f) < 31 or len(f[30]) < 14:
            raise RuntimeError("腾讯行情没有返回上证指数")
        stamp = f"{f[30][:4]}-{f[30][4:6]}-{f[30][6:8]}"
        if day and stamp != day:
            raise RuntimeError("腾讯行情两次返回的日期不一致")
        day, clock = stamp, max(clock, f[30][8:14])
        out.update(parse_quotes(rest, day))
    if len(names) >= 3 and not out and clock >= "092500":
        raise RuntimeError("腾讯行情没有返回任何个股")
    return day, clock, out


def read_scores(path: Path | None, score_date: str) -> pd.DataFrame | None:
    """信号日的 v2 首板池分数；文件不是那一天的就返回 None，不拿别的日子的分数排序。"""
    if not path or not path.is_file():
        return None
    scores = pd.read_csv(path, dtype={"code": str, "date": str}).dropna(subset=["score"])
    if scores.empty or set(scores.date) != {score_date}:
        return None
    return scores.set_index("code")


def read_ledger(path: Path | None) -> pd.DataFrame:
    if path and path.is_file():
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        for col in COLUMNS:
            if col not in df.columns:
                df[col] = ""
        return df[COLUMNS]
    return pd.DataFrame(columns=COLUMNS)


def read_sector_ledger(path: Path | None) -> pd.DataFrame:
    if path and path.is_file():
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        for col in SECTOR_COLUMNS:
            if col not in df.columns:
                df[col] = ""
        return df[SECTOR_COLUMNS]
    return pd.DataFrame(columns=SECTOR_COLUMNS)


def _flag(value: bool | None) -> str:
    return "" if value is None else "1" if value else "0"


def freeze(
    stocks: dict[str, dict], scores: pd.DataFrame, quotes: dict[str, dict] | None, when: dict[str, Any], frozen_at: str
) -> pd.DataFrame:
    """按行情分数排序；前 PICKS 只是预测名单，其后是观察，不能选的记下原因。quotes 只在午间给。"""
    rows = []
    for code, info in stocks.items():
        q = None if quotes is None else quotes.get(code)
        reason = ""
        if code not in scores.index:
            reason = "信号日不在首板池（只含主板非 ST；或当天已涨停、跌停、停牌、上市不久）"
        elif quotes is not None and q is None:
            reason = "午间没有成交或没取到行情"
        elif q and q["limited"]:
            reason = "午间已经涨停"
        neg = f"利空消息，不选：{info['neg']}" if info.get("neg") else ""
        s = scores.loc[code] if code in scores.index else None
        rows.append(
            {
                "date": when["date"],
                "session": when["session"],
                "code": code,
                "name": info["name"] or ("" if s is None else str(s["name"])),
                # neg：只因利空不选。仍回填结果、仍计入“全部点名”的统计，页面上和不能选的列在一起
                "status": "out" if reason else "neg" if neg else "",
                "score": "" if s is None else f"{float(s['score']):.5f}",
                "score_rank": "" if s is None else str(int(s["rank"])),
                "score_n": str(len(scores)),
                "score_date": when["score_date"],
                "style": "" if s is None or pd.isna(s["style"]) else str(s["style"]),
                "n_news": str(info["n_news"]),
                "solo": _flag(info["solo"]),
                "kinds": "|".join(info["kinds"]),
                "news": json.dumps(info["news"][-5:], ensure_ascii=False, separators=(",", ":")),
                "ref_pct": f"{q['pct']:.2f}" if q else "",
                "ref_touched": _flag(q["touched"]) if q else "",
                "out_reason": "；".join(x for x in (neg, reason) if x),
                "window_from": when["since"].strftime("%Y-%m-%d %H:%M"),
                "window_to": when["until"].strftime("%Y-%m-%d %H:%M"),
                "frozen_at": frozen_at,
            }
        )
    frame = pd.DataFrame(rows, columns=COLUMNS, dtype=object).fillna("")
    if frame.empty:
        return frame
    ok = frame[frame.status == ""].copy()
    ok["_s"] = ok.score.astype(float)
    # 催化分层：核心硬催化（tier=2：并购/订单/业绩/政策/涨价/获批/AI芯片）> 中性/常规回购（tier=1）> 纯盘面复述（tier=0）；
    # 同层内用“首板行情分 + 催化质量加权（独享/等级/弹性形态）”排序，避免大盘常规回购挤占真实首板催化。
    tiers = {}
    bonuses = {}
    for code, info in stocks.items():
        _, _, t_val = tc.classify_stock_catalyst(info)
        tiers[code] = int(info["tier"]) if "tier" in info else t_val
        s_row = scores.loc[code] if code in scores.index else None
        st_str = "" if s_row is None or pd.isna(s_row["style"]) else str(s_row["style"])
        bonuses[code] = tc.catalyst_rank_bonus(info, style=st_str)
    ok["_tier"] = ok.code.map(tiers).fillna(1).astype(int)
    ok["_rank"] = ok["_s"] + ok.code.map(bonuses).fillna(0.0).astype(float)
    ok = ok.sort_values(["_tier", "_rank", "_s", "code"], ascending=[False, False, False, True]).drop(
        columns=["_tier", "_rank", "_s"]
    )  # 有分数的全部留下，“全部点名”的统计才不偏
    ok["order"] = [str(i) for i in range(1, len(ok) + 1)]
    ok["status"] = ["pick" if i < PICKS else "watch" for i in range(len(ok))]
    out = frame[frame.status.isin(["out", "neg"])].copy()
    out["_n"] = ~out.out_reason.str.startswith("利空")  # 利空的排前面，不被条数上限截掉
    out = out.sort_values(["_n", "code"]).drop(columns="_n").head(KEEP)
    return pd.concat([ok, out], ignore_index=True)


def freeze_sector(
    sector_events: list[dict[str, Any]], when: dict[str, Any], frozen_at: str
) -> pd.DataFrame:
    """将通道 2（行业/政策大题材映射首板先锋）冻结到独立追加账本。"""
    rows = []
    for ev in sector_events:
        axes_json = json.dumps(ev["axes"], ensure_ascii=False, separators=(",", ":"))
        concepts_str = "|".join(ev["concepts"])
        news_json = json.dumps(ev["news"], ensure_ascii=False, separators=(",", ":"))
        for idx, p in enumerate(ev["picks"], start=1):
            rows.append(
                {
                    "date": when["date"],
                    "session": when["session"],
                    "theme_id": ev["theme_id"],
                    "code": p["code"],
                    "theme_name": ev["theme_name"],
                    "grade": ev["grade"],
                    "ceiling_score": str(ev["ceiling_score"]),
                    "axes": axes_json,
                    "concepts": concepts_str,
                    "n_news": str(ev["n_news"]),
                    "max_level": ev.get("max_level") or "",
                    "news": news_json,
                    "pool_total": str(ev["pool_total"]),
                    "order": str(idx),
                    "name": p["name"],
                    "score": f"{float(p['score']):.5f}",
                    "rank_score": f"{float(p['rank_score']):.5f}",
                    "score_rank": str(p["score_rank"]),
                    "score_date": when["score_date"],
                    "style": p.get("style") or "",
                    "matched_concepts": "|".join(p.get("matched_concepts") or []),
                    "direct_mention": _flag(bool(p.get("direct_mention"))),
                    "memory_zt": str(p.get("memory_zt", 0)),
                    "memory_max_streak": str(p.get("memory_max_streak", 0)),
                    "memory_early": str(p.get("memory_early", 0)),
                    "ref_pct": f"{p['ref_pct']:.2f}" if p.get("ref_pct") is not None else "",
                    "window_from": when["since"].strftime("%Y-%m-%d %H:%M"),
                    "window_to": when["until"].strftime("%Y-%m-%d %H:%M"),
                    "frozen_at": frozen_at,
                }
            )
    return pd.DataFrame(rows, columns=SECTOR_COLUMNS, dtype=object).fillna("")


def fill_sector(
    ledger: pd.DataFrame, day: str, clock: str, quotes: dict[str, dict], filled_at: str
) -> pd.DataFrame:
    """回填通道 2 行业催化先锋的 09:25 竞价、午间和收盘结果。"""
    if ledger.empty:
        return ledger
    ledger = ledger.copy()
    live = ledger.date == day
    if "092500" <= clock < "093000":
        for i in ledger.index[live & ledger.session.isin(["pre", "close"]) & (ledger.auction_pct == "")]:
            q = quotes.get(ledger.at[i, "code"])
            if q:
                ledger.loc[i, AUCTION_COLS] = [f"{q['open_pct']:.2f}", tc.classify_auction(q["open_pct"])]
    if "113000" <= clock < "130000":
        for i in ledger.index[live & (ledger.session == "pre") & (ledger.am_limited == "")]:
            q = quotes.get(ledger.at[i, "code"])
            if q:
                ledger.loc[i, AM] = [_flag(q["limited"]), _flag(q["touched"])]
    if clock >= "150000":
        for i in ledger.index[live & (ledger.limited == "")]:
            q = quotes.get(ledger.at[i, "code"])
            if not q:
                continue
            miss = "" if q["limited"] else limit_v2.miss(q["open_pct"] / 100, q["touched"])
            if ledger.at[i, "auction_pct"] == "" and ledger.at[i, "session"] in ("pre", "close"):
                ledger.loc[i, AUCTION_COLS] = [f"{q['open_pct']:.2f}", tc.classify_auction(q["open_pct"])]
            ledger.loc[i, ["pct", "limited", "touched", "open_pct", "miss", "filled_at"]] = [
                f"{q['pct']:.2f}", _flag(q["limited"]), _flag(q["touched"]), f"{q['open_pct']:.2f}", miss, filled_at,
            ]  # fmt: skip
    return ledger


def lost_sector(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    if old.empty:
        return []
    merged = old.merge(new, on=SECTOR_KEY, how="left", suffixes=("", "_new"), indicator=True)
    problems = ["缺少行业催化 " + "/".join(r[k] for k in SECTOR_KEY) for _, r in merged[merged._merge == "left_only"].iterrows()]
    both = merged[merged._merge == "both"]
    for column in SECTOR_FROZEN + FILLED:
        changed = both[column] != both[f"{column}_new"]
        if column in FILLED:
            changed &= both[column] != ""
        problems += [f"改写行业催化 {'/'.join(r[k] for k in SECTOR_KEY)} 的 {column}" for _, r in both[changed].iterrows()]
    if new.duplicated(SECTOR_KEY).any():
        problems.append("同一时点同一题材同一只股票出现两次")
    return problems


def fill(ledger: pd.DataFrame, day: str, clock: str, quotes: dict[str, dict], filled_at: str) -> pd.DataFrame:
    """只回填预测日等于行情日的记录：09:25–09:29 回填竞价门控，午间休市回填盘前上午结果，15:00 后填当天收盘结果。"""
    ledger = ledger.copy()
    live = (ledger.date == day) & (ledger.status != "out")
    if "092500" <= clock < "093000":
        for i in ledger.index[live & ledger.session.isin(["pre", "close"]) & (ledger.auction_pct == "")]:
            q = quotes.get(ledger.at[i, "code"])
            if q:
                ledger.loc[i, AUCTION_COLS] = [f"{q['open_pct']:.2f}", tc.classify_auction(q["open_pct"])]
    if "113000" <= clock < "130000":
        for i in ledger.index[live & (ledger.session == "pre") & (ledger.am_limited == "")]:
            q = quotes.get(ledger.at[i, "code"])
            if q:
                ledger.loc[i, AM] = [_flag(q["limited"]), _flag(q["touched"])]
    if clock >= "150000":
        for i in ledger.index[live & (ledger.limited == "")]:
            q = quotes.get(ledger.at[i, "code"])
            if not q:
                continue
            # 午间名单里上午已经触过板的，收盘时分不清下午有没有再触板，留空
            touched = "" if ledger.at[i, "ref_touched"] == "1" and not q["limited"] else _flag(q["touched"])
            miss = "" if q["limited"] else limit_v2.miss(q["open_pct"] / 100, q["touched"])
            if ledger.at[i, "auction_pct"] == "" and ledger.at[i, "session"] in ("pre", "close"):
                ledger.loc[i, AUCTION_COLS] = [f"{q['open_pct']:.2f}", tc.classify_auction(q["open_pct"])]
            ledger.loc[i, ["pct", "limited", "touched", "open_pct", "miss", "filled_at"]] = [
                f"{q['pct']:.2f}", _flag(q["limited"]), touched, f"{q['open_pct']:.2f}", miss, filled_at,
            ]  # fmt: skip
    return ledger


def lost(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    """被删除或被改写的记录；空列表才可以发布。冻结列不能变，回填列填过以后不能变。"""
    merged = old.merge(new, on=KEY, how="left", suffixes=("", "_new"), indicator=True)
    problems = ["缺少 " + "/".join(r[k] for k in KEY) for _, r in merged[merged._merge == "left_only"].iterrows()]
    both = merged[merged._merge == "both"]
    for column in FROZEN + FILLED:
        changed = both[column] != both[f"{column}_new"]
        if column in FILLED:
            changed &= both[column] != ""
        problems += [f"改写 {'/'.join(r[k] for k in KEY)} 的 {column}" for _, r in both[changed].iterrows()]
    if new.duplicated(KEY).any():
        problems.append("同一时点同一只股票出现两次")
    return problems


def _bool(value: str) -> bool | None:
    return None if value == "" else value == "1"


def _float(value: str) -> float | None:
    return None if value == "" else float(value)


def _stock(r: pd.Series) -> dict[str, Any]:
    kinds = [k for k in r.kinds.split("|") if k]
    news_items = json.loads(r.news) if r.news else []
    is_neg = str(r.out_reason or "").startswith("利空") or r.status == "neg"
    polarity, grade, tier = tc.classify_stock_catalyst(
        {"kinds": kinds, "news": news_items, "solo": _bool(r.solo), "neg": "1" if is_neg else ""}
    )
    open_val = _float(r.open_pct)
    auct_val = _float(r.get("auction_pct", ""))
    if auct_val is None and open_val is not None:
        auct_val = open_val
    auct_gate = str(r.get("auction_gate", "") or "") or (tc.classify_auction(auct_val) if auct_val is not None else "")
    return {
        "code": r.code,
        "name": r["name"],
        "order": int(r.order) if r.order else None,
        "score": _float(r.score),
        "score_rank": int(r.score_rank) if r.score_rank else None,
        "style": r["style"] or None,
        "n_news": int(r.n_news),
        "solo": _bool(r.solo),
        "kinds": kinds,
        "polarity": polarity,
        "grade": grade,
        "tier": tier,
        "news": news_items,
        "ref_pct": _float(r.ref_pct),
        "out_reason": r.out_reason or None,
        "auction_pct": auct_val,
        "auction_gate": auct_gate or None,
        "am_limited": _bool(r.am_limited),
        "am_touched": _bool(r.am_touched),
        "pct": _float(r.pct),
        "limited": _bool(r.limited),
        "touched": _bool(r.touched),
        "open_pct": open_val,
        "miss": r.miss or None,
    }


def _sector_events_for(sector_ledger: pd.DataFrame | None, date: str, session: str) -> list[dict[str, Any]]:
    if sector_ledger is None or sector_ledger.empty:
        return []
    sub = sector_ledger[(sector_ledger.date == date) & (sector_ledger.session == session)]
    if sub.empty:
        return []
    out: list[dict[str, Any]] = []
    for theme_id, g in sub.groupby("theme_id", sort=False):
        first = g.iloc[0]
        g = g.copy()
        g["_ord"] = pd.to_numeric(g.order, errors="coerce").fillna(999)
        g = g.sort_values("_ord")
        out.append(
            {
                "theme_id": str(theme_id),
                "theme_name": first["theme_name"],
                "grade": first["grade"],
                "ceiling_score": int(first["ceiling_score"]) if first["ceiling_score"] else 0,
                "axes": json.loads(first["axes"]) if first["axes"] else {},
                "concepts": [c for c in first["concepts"].split("|") if c],
                "n_news": int(first["n_news"]) if first["n_news"] else 0,
                "max_level": first["max_level"] or None,
                "news": json.loads(first["news"]) if first["news"] else [],
                "pool_total": int(first["pool_total"]) if first["pool_total"] else len(g),
                "auction_rule": tc.AUCTION_RULE_TEXT,
                "picks": [
                    {
                        "code": r["code"],
                        "name": r["name"],
                        "order": int(r["order"]) if r["order"] else None,
                        "score": _float(r["score"]),
                        "rank_score": _float(r["rank_score"]),
                        "score_rank": int(r["score_rank"]) if r["score_rank"] else None,
                        "style": r["style"] or None,
                        "matched_concepts": [c for c in r["matched_concepts"].split("|") if c],
                        "direct_mention": _bool(r["direct_mention"]),
                        "memory_zt": int(r["memory_zt"]) if r["memory_zt"] else 0,
                        "memory_max_streak": int(r["memory_max_streak"]) if r["memory_max_streak"] else 0,
                        "memory_early": int(r["memory_early"]) if r["memory_early"] else 0,
                        "ref_pct": _float(r["ref_pct"]),
                        "auction_pct": _float(r.get("auction_pct", "")) if r.get("auction_pct", "") != "" else _float(r["open_pct"]),
                        "auction_gate": (
                            str(r.get("auction_gate", "") or "")
                            or (tc.classify_auction(_float(r["open_pct"])) if _float(r["open_pct"]) is not None else "")
                        ) or None,
                        "am_limited": _bool(r["am_limited"]),
                        "am_touched": _bool(r["am_touched"]),
                        "pct": _float(r["pct"]),
                        "limited": _bool(r["limited"]),
                        "touched": _bool(r["touched"]),
                        "open_pct": _float(r["open_pct"]),
                        "miss": r["miss"] or None,
                    }
                    for _, r in g.iterrows()
                ],
            }
        )
    out.sort(key=lambda x: (-x["ceiling_score"], x["theme_id"]))
    return out


def _group(rows: pd.DataFrame, sector_ledger: pd.DataFrame | None = None) -> dict[str, Any]:
    first = rows.iloc[0]
    label, target = SESSIONS[first.session]
    part = lambda status: [_stock(r) for _, r in rows[rows.status == status].iterrows()]  # noqa: E731
    picks = part("pick")
    neg_blocked = sum(1 for _, r in rows.iterrows() if r.status == "neg" or str(r.out_reason or "").startswith("利空"))
    return {
        "date": first.date,
        "session": first.session,
        "label": label,
        "target": target,
        "score_date": first.score_date,
        "score_n": int(first.score_n) if first.score_n else None,
        "window": [first.window_from, first.window_to],
        "frozen_at": first.frozen_at,
        "tested": first.session != "noon",
        "done": bool(picks) and all(p["limited"] is not None for p in picks),
        "neg_blocked": int(neg_blocked),
        "picks": picks,
        "watch": part("watch"),
        "out": part("neg") + part("out"),
        "sector_events": _sector_events_for(sector_ledger, first.date, first.session),
    }


def _rate(rows: pd.DataFrame) -> dict[str, int]:
    done = rows[rows.limited != ""]
    return {
        "n": len(done),
        "hit": int((done.limited == "1").sum()),
        "touched": int(((done.limited == "0") & (done.touched == "1")).sum()),
    }


def tally(ledger: pd.DataFrame) -> dict[str, Any]:
    """留存至今各时点：预测名单和全部有分数的点名股票里，预测日收盘涨停的只数；按消息类别另列。"""
    out: dict[str, Any] = {}
    for session in SESSIONS:
        rows = ledger[(ledger.session == session) & (ledger.status != "out")]
        picks = rows[rows.status == "pick"]
        kinds = []
        for kind in KINDS:
            r = _rate(rows[rows.kinds.map(lambda ks, k=kind: k in ks.split("|")).astype(bool)])
            if r["n"]:
                kinds.append({"kind": kind, **r})
        out[session] = {
            "days": int(picks[picks.limited != ""].date.nunique()),
            "picks": _rate(picks),
            "named": _rate(rows),
            "auction_pass": _rate(
                rows[
                    rows.apply(
                        lambda r: (
                            r.get("auction_gate", "") == "竞价通过"
                            or (
                                r.get("auction_gate", "") == ""
                                and r.open_pct != ""
                                and tc.classify_auction(float(r.open_pct)) == "竞价通过"
                            )
                        ),
                        axis=1,
                    )
                ]
            )
            if len(rows)
            else {"n": 0, "hit": 0, "touched": 0},
            "am": {
                "n": int((picks.am_limited != "").sum()),
                "hit": int((picks.am_limited == "1").sum()),
            },
            "kinds": kinds,
        }
    return out


def sector_tally(sector_ledger: pd.DataFrame | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for session in SESSIONS:
        if sector_ledger is None or sector_ledger.empty:
            out[session] = {"days": 0, "themes": 0, "picks": {"n": 0, "hit": 0, "touched": 0}}
            continue
        rows = sector_ledger[sector_ledger.session == session]
        done = rows[rows.limited != ""]
        out[session] = {
            "days": int(done.date.nunique()),
            "themes": int(rows.groupby(["date", "theme_id"]).ngroups) if len(rows) else 0,
            "picks": _rate(rows),
        }
    return out


def build(
    ledger: pd.DataFrame,
    generated: str,
    problems: list[str],
    sector_ledger: pd.DataFrame | None = None,
) -> dict[str, Any]:
    groups = [_group(g, sector_ledger) for _, g in ledger.groupby(["date", "session"], sort=False)]
    seen_ds = {(g["date"], g["session"]) for g in groups}
    if sector_ledger is not None and not sector_ledger.empty:
        for (date, session), sg in sector_ledger.groupby(["date", "session"], sort=False):
            if (date, session) in seen_ds:
                continue
            first = sg.iloc[0]
            label, target = SESSIONS[session]
            sev = _sector_events_for(sector_ledger, date, session)
            groups.append(
                {
                    "date": date,
                    "session": session,
                    "label": label,
                    "target": target,
                    "score_date": first.score_date,
                    "score_n": None,
                    "window": [first.window_from, first.window_to],
                    "frozen_at": first.frozen_at,
                    "tested": False,
                    "done": all(p["limited"] is not None for ev in sev for p in ev["picks"]),
                    "neg_blocked": 0,
                    "picks": [],
                    "watch": [],
                    "out": [],
                    "sector_events": sev,
                }
            )
    order = {s: i for i, s in enumerate(SESSIONS)}
    groups.sort(key=lambda g: (g["frozen_at"], order[g["session"]]), reverse=True)
    current = {s: next((g for g in groups if g["session"] == s), None) for s in SESSIONS}
    shown = {id(g) for g in current.values() if g}
    return {
        "schema": 2,
        "generated_at": generated,
        "note": NOTE,
        "source": SOURCE,
        "backtest": BACKTEST,
        "sessions": [{"key": k, "label": v[0], "target": v[1]} for k, v in SESSIONS.items()],
        "current": current,
        "history": [g for g in groups if id(g) not in shown][:HISTORY],
        "tally": tally(ledger),
        "sector_tally": sector_tally(sector_ledger),
        "problems": problems,
    }


def run(
    previous: Path | None,
    out: Path,
    now: datetime,
    concepts_path: Path | None = None,
) -> dict | None:
    old = read_ledger(previous / LEDGER if previous else None)
    old_sector = read_sector_ledger(previous / SECTOR_LEDGER if previous else None)
    when = plan(now)
    already_frozen = bool(
        when
        and (
            ((old.date == when["date"]) & (old.session == when["session"])).any()
            or ((old_sector.date == when["date"]) & (old_sector.session == when["session"])).any()
        )
    )
    if already_frozen:
        when = None  # 这个时点已经冻结过，不重选
    generated = now.astimezone(CN).isoformat(timespec="seconds")
    problems, ledger, sector_ledger = [], old, old_sector
    with requests.Session() as http:
        stocks: dict[str, dict] = {}
        raw_items: list[dict] = []
        sector_catalysts: list[dict[str, Any]] = []
        concepts = tc.load_concepts(concepts_path)
        scores = None
        if when:
            scores = read_scores(previous / SCORES if previous else None, when["score_date"])
            if scores is None:
                problems.append(f"{SESSIONS[when['session']][0]}名单没有生成：没有 {when['score_date']} 收盘的行情打分")
            else:
                raw_items = fetch_news(when["since"] - timedelta(minutes=1), http)
                stocks = named(raw_items, when["since"], when["until"])
                stocks = tc.verify_polarity_llm(stocks, http)
                sector_catalysts = tc.detect_sector_catalysts(raw_items, when["since"], when["until"])
        today = now.astimezone(CN).date().isoformat()
        open_rows = old[(old.status != "out") & (old.limited == "") & (old.date <= today)]
        open_rows = open_rows[open_rows.date >= neighbours(today)[0]]
        open_sec = old_sector[(old_sector.limited == "") & (old_sector.date <= today)]
        if not open_sec.empty:
            open_sec = open_sec[open_sec.date >= neighbours(today)[0]]
        sector_codes: set[str] = set()
        if sector_catalysts and not concepts.empty:
            theme_concepts = {c for ev in sector_catalysts for c in ev["concepts"]}
            sector_codes = set(concepts[concepts["concept"].isin(theme_concepts)]["code"])
            if scores is not None:
                sector_codes &= set(scores.index)
        codes = sorted({*open_rows.code, *open_sec.code, *stocks, *sector_codes})
        day = clock = ""
        quotes: dict[str, dict] = {}
        if codes or when:
            day, clock, quotes = fetch_quotes(codes, http)
            ledger = fill(old, day, clock, quotes, generated)
            sector_ledger = fill_sector(old_sector, day, clock, quotes, generated)
        if when and scores is not None:
            noon = when["session"] == "noon"
            if noon and not (day == when["date"] and "113000" <= clock < "130000"):
                problems.append("午间名单没有生成：取到的行情不在午间休市时段")
            else:
                new = freeze(stocks, scores, quotes if noon else None, when, generated)
                memory = tc.build_theme_memory(previous, when["score_date"])
                mapped = tc.map_sector_pioneers(
                    sector_catalysts, concepts, scores, memory=memory, quotes=quotes if noon else None
                )
                new_sector = freeze_sector(mapped, when, generated)
                if new.empty and new_sector.empty:
                    problems.append(f"{SESSIONS[when['session']][0]}消息窗口内没有点名沪深股票或重磅行业催化的电报")
                ledger = pd.concat([ledger, new], ignore_index=True)
                if not new_sector.empty:
                    sector_ledger = pd.concat([sector_ledger, new_sector], ignore_index=True)
    damaged = lost(old, ledger) + lost_sector(old_sector, sector_ledger)
    if damaged:
        raise RuntimeError("留存记录被改写：" + "；".join(damaged[:5]))
    if ledger.equals(old) and sector_ledger.equals(old_sector) and not problems:
        return None
    payload = build(ledger, generated, problems, sector_ledger)
    out.mkdir(parents=True, exist_ok=True)
    ledger.to_csv(out / LEDGER, index=False)
    if not sector_ledger.empty or (previous and (previous / SECTOR_LEDGER).is_file()):
        sector_ledger.to_csv(out / SECTOR_LEDGER, index=False)
    (out / LATEST).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, help="已发布的 market 目录")
    parser.add_argument("--concepts", type=Path, default=tc.DEFAULT_CONCEPTS, help="东方财富概念成分表")
    parser.add_argument("--out", type=Path, default=Path("out/events"))
    args = parser.parse_args(argv)
    payload = run(args.previous, args.out, datetime.now(CN), concepts_path=args.concepts)
    if payload is None:
        print("没有新的名单，也没有可回填的结果。")
        return 0
    for key, group in payload["current"].items():
        if group:
            names = "、".join(p["name"] for p in group["picks"])
            print(key, group["date"], f"名单 {len(group['picks'])} 只：{names}；观察 {len(group['watch'])}，不选 {len(group['out'])}")
    for problem in payload["problems"]:
        print("::warning::" + problem)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
