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
from .leader_capture import CN, SH_SZ
from .trading_calendar import cn_sessions

LATEST, LEDGER, SCORES = "event_forecast_latest.json", "event_forecast_ledger.csv", "limit_v2_scores.csv"
QUOTE_URL = "https://qt.gtimg.cn/q="
PROBE = "sh000001"
PICKS, KEEP, HISTORY = 5, 30, 30
KEY = ["date", "session", "code"]
FROZEN = [
    "name", "status", "order", "score", "score_rank", "score_n", "score_date", "style",
    "n_news", "solo", "kinds", "news", "ref_pct", "ref_touched", "out_reason",
    "window_from", "window_to", "frozen_at",
]  # fmt: skip
FILLED = ["am_limited", "am_touched", "pct", "limited", "touched", "open_pct", "miss", "filled_at"]
AM = ["am_limited", "am_touched"]
COLUMNS = KEY + FROZEN + FILLED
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
# 利空：只看“只点名这一只股票”的消息标题。先去掉“撤销风险警示”“终止减持”这类反向说法再匹配。
NEG_SKIP = re.compile(
    r"撤销(?:其他|退市)?风险警示|(?:终止|完成|完毕|届满)(?:本次|实施)?减持|"
    r"减持(?:计划|股份)?(?:实施|期限|时间)?(?:提前)?(?:终止|完成|完毕|届满)|不存在[^，。；\s]*"
)
NEG_RE = re.compile(
    "终止|立案|处罚|退市|风险警示|冻结|未通过|未获|减持|预亏|亏损|下修|问询函|监管函|警示函|被调查|留置|"
    "违规|失败|取消|跌停|下滑|下降|预减|被执行|破产|被起诉"
)


def negative(title: str) -> bool:
    return bool(NEG_RE.search(NEG_SKIP.sub("", title)))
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
    "名单在时点冻结，之后只回填结果。排序只看行情打分，消息只作理由；回放里这样选（约 11%）不如不看消息的"
    "行情打分前 5（16.4%），午间时点没有回测。2026-12-24 起，只点名一只股票且标题是利空的消息"
    "（终止重组、立案、处罚、退市、冻结、减持、预亏等，按关键词判断）不进名单，这条排除没有回测。"
    "只作记录和检验，不是买入建议。"
)
SOURCE = "财联社电报（消息与点名股票）、每日复盘的 v2 行情打分（首板池）、腾讯行情（冻结时和事后的涨跌、涨停）"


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
    if hm < "09:15":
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
        for s in stocks:
            row = out.setdefault(
                s["StockID"][2:], {"name": str(s.get("name") or ""), "n_news": 0, "solo": False, "kinds": [], "news": [], "neg": ""}
            )
            if len(stocks) == 1 and negative(title):
                row["neg"] = title[:60]
            row["n_news"] += 1
            row["solo"] |= len(stocks) == 1
            row["kinds"] += [k for k in kinds if k not in row["kinds"]]
            row["news"].append({"id": str(item["id"]), "time": stamp.strftime("%Y-%m-%d %H:%M"), "title": title[:80]})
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
    if len(names) >= 3 and not out:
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
        return pd.read_csv(path, dtype=str, keep_default_na=False).reindex(columns=COLUMNS).fillna("")
    return pd.DataFrame(columns=COLUMNS)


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
    ok = ok.sort_values(["_s", "code"], ascending=[False, True]).drop(columns="_s")  # 有分数的全部留下，“全部点名”的统计才不偏
    ok["order"] = [str(i) for i in range(1, len(ok) + 1)]
    ok["status"] = ["pick" if i < PICKS else "watch" for i in range(len(ok))]
    out = frame[frame.status.isin(["out", "neg"])].copy()
    out["_n"] = ~out.out_reason.str.startswith("利空")  # 利空的排前面，不被条数上限截掉
    out = out.sort_values(["_n", "code"]).drop(columns="_n").head(KEEP)
    return pd.concat([ok, out], ignore_index=True)


def fill(ledger: pd.DataFrame, day: str, clock: str, quotes: dict[str, dict], filled_at: str) -> pd.DataFrame:
    """只回填预测日等于行情日的记录：午间休市时填盘前名单的上午结果，15:00 以后填当天收盘结果。"""
    ledger = ledger.copy()
    live = (ledger.date == day) & (ledger.status != "out")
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
    return {
        "code": r.code,
        "name": r["name"],
        "order": int(r.order) if r.order else None,
        "score": _float(r.score),
        "score_rank": int(r.score_rank) if r.score_rank else None,
        "style": r["style"] or None,
        "n_news": int(r.n_news),
        "solo": _bool(r.solo),
        "kinds": [k for k in r.kinds.split("|") if k],
        "news": json.loads(r.news) if r.news else [],
        "ref_pct": _float(r.ref_pct),
        "out_reason": r.out_reason or None,
        "am_limited": _bool(r.am_limited),
        "am_touched": _bool(r.am_touched),
        "pct": _float(r.pct),
        "limited": _bool(r.limited),
        "touched": _bool(r.touched),
        "open_pct": _float(r.open_pct),
        "miss": r.miss or None,
    }


def _group(rows: pd.DataFrame) -> dict[str, Any]:
    first = rows.iloc[0]
    label, target = SESSIONS[first.session]
    part = lambda status: [_stock(r) for _, r in rows[rows.status == status].iterrows()]  # noqa: E731
    picks = part("pick")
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
        "picks": picks,
        "watch": part("watch"),
        "out": part("neg") + part("out"),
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
            "am": {
                "n": int((picks.am_limited != "").sum()),
                "hit": int((picks.am_limited == "1").sum()),
            },
            "kinds": kinds,
        }
    return out


def build(ledger: pd.DataFrame, generated: str, problems: list[str]) -> dict[str, Any]:
    groups = [_group(g) for _, g in ledger.groupby(["date", "session"], sort=False)]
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
        "problems": problems,
    }


def run(previous: Path | None, out: Path, now: datetime) -> dict | None:
    old = read_ledger(previous / LEDGER if previous else None)
    when = plan(now)
    if when and ((old.date == when["date"]) & (old.session == when["session"])).any():
        when = None  # 这个时点已经冻结过，不重选
    generated = now.astimezone(CN).isoformat(timespec="seconds")
    problems, ledger = [], old
    with requests.Session() as http:
        stocks: dict[str, dict] = {}
        scores = None
        if when:
            scores = read_scores(previous / SCORES if previous else None, when["score_date"])
            if scores is None:
                problems.append(f"{SESSIONS[when['session']][0]}名单没有生成：没有 {when['score_date']} 收盘的行情打分")
            else:
                stocks = named(fetch_news(when["since"] - timedelta(minutes=1), http), when["since"], when["until"])
        today = now.astimezone(CN).date().isoformat()
        open_rows = old[(old.status != "out") & (old.limited == "") & (old.date <= today)]
        open_rows = open_rows[open_rows.date >= neighbours(today)[0]]
        codes = sorted({*open_rows.code, *stocks})
        day = clock = ""
        quotes: dict[str, dict] = {}
        if codes or when:
            day, clock, quotes = fetch_quotes(codes, http)
            ledger = fill(old, day, clock, quotes, generated)
        if when and scores is not None:
            noon = when["session"] == "noon"
            if noon and not (day == when["date"] and "113000" <= clock < "130000"):
                problems.append("午间名单没有生成：取到的行情不在午间休市时段")
            else:
                new = freeze(stocks, scores, quotes if noon else None, when, generated)
                if new.empty:
                    problems.append(f"{SESSIONS[when['session']][0]}消息窗口内没有点名沪深股票的电报")
                ledger = pd.concat([ledger, new], ignore_index=True)
    damaged = lost(old, ledger)
    if damaged:
        raise RuntimeError("留存记录被改写：" + "；".join(damaged[:5]))
    if ledger.equals(old) and not problems:
        return None
    payload = build(ledger, generated, problems)
    out.mkdir(parents=True, exist_ok=True)
    ledger.to_csv(out / LEDGER, index=False)
    (out / LATEST).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, help="已发布的 market 目录")
    parser.add_argument("--out", type=Path, default=Path("out/events"))
    args = parser.parse_args(argv)
    payload = run(args.previous, args.out, datetime.now(CN))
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
