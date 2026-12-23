"""事件驱动记录：财联社电报里点名的消息 → 相关股票当时有没有涨停。

午间收盘后和尾盘收盘后各记一次；只记采集当时已经发生的事，写入后不改，
只在下一个交易日收盘后回填“次日有没有涨停”。未经回测，不是买入建议。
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

from . import market_base as market
from .leader_capture import CN, SH_SZ
from .trading_calendar import cn_sessions

LATEST, LEDGER = "event_review_latest.json", "event_review_ledger.csv"
QUOTE_URL = "https://qt.gtimg.cn/q="
PROBE = "sh000001"
NOTE = "消息和涨停只是同一天先后发生，不代表因果；本栏未经回测，只作记录，不是买入建议。"
KEY = ["date", "session", "news_id", "code"]
FROZEN = [
    "news_time",
    "kind",
    "title",
    "catalyst",
    "name",
    "pct",
    "limited",
    "touched",
    "seal_time",
    "recorded",
]
FILLED = ["next_date", "next_pct", "next_limited"]
COLUMNS = KEY + FROZEN + FILLED
SESSIONS = {"noon": "午间", "close": "收盘"}
MARK = "消息面上，"
GOOD = re.compile(r"订单|中标|控制权|收购|重组|涨价|提价|获批|签署|合作|增持|扭亏|预增")
BAD = re.compile(r"终止|退市|立案|减持|异常波动|风险提示|处罚|亏损|问询|低于1元")
HISTORY_DAYS = 10


def session_of(now: datetime) -> str | None:
    """午间收盘后算 noon，尾盘收盘后算 close；其余时间和非交易日不记。"""
    local = now.astimezone(CN)
    if not len(cn_sessions(local.date().isoformat(), local.date().isoformat())):
        return None
    hm = local.strftime("%H:%M")
    return "noon" if "11:30" <= hm < "13:00" else "close" if hm >= "15:00" else None


def previous_close(day: str) -> datetime:
    days = cn_sessions((pd.Timestamp(day) - pd.Timedelta(days=20)).date().isoformat(), day)
    before = [d for d in days.strftime("%Y-%m-%d") if d < day]
    return datetime.fromisoformat(f"{before[-1]}T15:00:00").replace(tzinfo=CN)


def fetch_news(since: datetime, session: requests.Session, pages: int = 60) -> list[dict]:
    rows, last = [], ""
    for _ in range(pages):
        params = {"appName": "CailianpressWeb", "os": "web", "sv": "7.7.5",
                  "last_time": str(last), "refresh_type": "1", "rn": "50"}  # fmt: skip
        qs, sign = market._cls_query(params)
        url = f"{market.CLS_ROLL_URL}?{qs}&sign={sign}"
        for attempt in range(3):
            try:
                response = session.get(
                    url,
                    headers={"User-Agent": market.UA, "Referer": "https://www.cls.cn/"},
                    timeout=15,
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
    raise RuntimeError("财联社电报没有翻到上一交易日收盘")


def classify(items: list[dict], since: datetime, now: datetime) -> list[dict]:
    """盘中点名“消息面上”的记为 move；上一交易日收盘后到现在的利好公告记为 filing。"""
    day_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    day_close = now.replace(hour=15, minute=0, second=0, microsecond=0)
    out, seen = [], set()
    for item in items:
        stamp = datetime.fromtimestamp(int(item["ctime"]), CN)
        if not since <= stamp <= now or item["id"] in seen:
            continue
        stocks = [
            {"code": s["StockID"][2:], "name": str(s.get("name") or "")}
            for s in item.get("stock_list") or []
            if SH_SZ.fullmatch(str(s.get("StockID") or ""))
        ]
        text = str(item.get("content") or "")
        title = str(item.get("title") or "") or text[:40]
        if not stocks:
            continue
        if MARK in text:
            kind, catalyst = "move", text.split(MARK, 1)[1].strip()
        elif (
            (stamp < day_open or stamp >= day_close)
            and len(stocks) == 1
            and GOOD.search(title)
            and not BAD.search(title)
        ):
            kind, catalyst = "filing", text.split("电，", 1)[-1].strip()
        else:
            continue
        seen.add(item["id"])
        out.append(
            {
                "id": str(item["id"]),
                "time": stamp.strftime("%Y-%m-%d %H:%M"),
                "kind": kind,
                "title": title,
                "catalyst": catalyst[:200],
                "pending": stamp >= day_close,
                "stocks": stocks,
            }
        )
    return sorted(out, key=lambda e: e["time"])


def parse_quotes(text: str, day: str) -> dict[str, dict]:
    """腾讯行情；只接受行情日期等于 day 的记录。"""
    out = {}
    for line in text.strip().split(";"):
        f = line.split("~")
        if len(f) < 49 or f[30][:8] != day.replace("-", ""):
            continue
        try:
            price, high, top = float(f[3]), float(f[33]), float(f[47])
            pct = float(f[32])
        except ValueError:
            continue
        if price <= 0 or top <= 0 or f[6] in ("0", ""):  # 停牌没有成交，不当成 0%
            continue
        out[f[2]] = {"pct": pct, "limited": price >= top - 1e-6, "touched": high >= top - 1e-6}
    return out


def fetch_quotes(codes: list[str], day: str, session: requests.Session) -> dict[str, dict]:
    """个股行情；同时取上证指数，它的日期不是 day 就说明行情源还没更新，整次不记。"""
    out: dict[str, dict] = {}
    names = [("sh" if c[0] == "6" else "sz") + c for c in sorted(set(codes))]
    for i in range(0, max(len(names), 1), 60):
        response = session.get(QUOTE_URL + ",".join([PROBE, *names[i : i + 60]]), timeout=15)
        response.raise_for_status()
        probe, _, rest = response.content.decode("gbk", "replace").partition(";")
        f = probe.split("~")
        if PROBE not in probe or len(f) < 31 or f[30][:8] != day.replace("-", ""):
            raise RuntimeError("腾讯行情没有返回当天的数据")
        out.update(parse_quotes(rest, day))
    if len(names) >= 3 and not out:  # 一两只可能都停牌；三只以上一只都没有就是行情源的问题
        raise RuntimeError("腾讯行情没有返回任何个股")
    return out


def seal_times(day: str) -> dict[str, str]:
    try:
        return {r["code"]: r.get("first_seal") or "" for r in market.limit_pools(day)["zt_rows"]}
    except Exception as exc:  # 封板时间只是补充信息，取不到不影响记录
        print("Seal times unavailable:", type(exc).__name__, str(exc)[:120])
        return {}


def read_ledger(path: Path | None) -> pd.DataFrame:
    if path and path.is_file():
        return (
            pd.read_csv(path, dtype=str, keep_default_na=False).reindex(columns=COLUMNS).fillna("")
        )
    return pd.DataFrame(columns=COLUMNS)


def _flag(value: bool | None) -> str:
    return "" if value is None else "1" if value else "0"


def update_ledger(
    old: pd.DataFrame,
    events: list[dict],
    quotes: dict[str, dict],
    seals: dict[str, str],
    day: str,
    session: str,
    recorded: str,
) -> pd.DataFrame:
    """已有记录原样保留；只追加本次新记录，并在收盘那次回填上一信号日的次日结果。"""
    old = old.copy()
    if session == "close":
        # 只回填上一个交易日的记录；中间漏记过一天的，不拿更晚的行情冒充次日。
        fill = (old.date == previous_close(day).date().isoformat()) & (old.next_date == "")
        for i in old.index[fill]:
            q = quotes.get(old.at[i, "code"])
            if q:
                old.loc[i, FILLED] = [day, f"{q['pct']:.2f}", _flag(q["limited"])]
    have = set(map(tuple, old[KEY].to_numpy()))
    rows = []
    for e in events:
        for s in e["stocks"]:
            if (day, session, e["id"], s["code"]) in have:
                continue
            q = {} if e["pending"] else quotes.get(s["code"]) or {}
            rows.append(
                {
                    "date": day,
                    "session": session,
                    "news_id": e["id"],
                    "code": s["code"],
                    "news_time": e["time"],
                    "kind": "pending" if e["pending"] else e["kind"],
                    "title": e["title"],
                    "catalyst": e["catalyst"],
                    "name": s["name"],
                    "pct": f"{q['pct']:.2f}" if q else "",
                    "limited": _flag(q.get("limited")),
                    "touched": _flag(q.get("touched")),
                    "seal_time": seals.get(s["code"], "") if q.get("limited") else "",
                    "recorded": recorded,
                    **dict.fromkeys(FILLED, ""),
                }  # fmt: skip
            )
    return pd.concat([old, pd.DataFrame(rows, columns=COLUMNS)], ignore_index=True)


def lost(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    """被删除或被改写的记录；空列表才可以发布。"""
    merged = old.merge(new, on=KEY, how="left", suffixes=("", "_new"), indicator=True)
    problems = [
        "缺少 " + "/".join(r[k] for k in KEY)
        for _, r in merged[merged._merge == "left_only"].iterrows()
    ]
    both = merged[merged._merge == "both"]
    for column in FROZEN + FILLED:
        changed = (both[column] != "") & (both[column] != both[f"{column}_new"])
        if column in FROZEN:
            changed |= both[column] != both[f"{column}_new"]
        problems += [
            f"改写 {'/'.join(r[k] for k in KEY)} 的 {column}" for _, r in both[changed].iterrows()
        ]
    return problems


def _bool(value: str) -> bool | None:
    return None if value == "" else value == "1"


def _float(value: str) -> float | None:
    return None if value == "" else float(value)


def _events(rows: pd.DataFrame) -> list[dict[str, Any]]:
    out = []
    for news_id, g in rows.groupby("news_id", sort=False):
        first = g.iloc[0]
        out.append(
            {
                "id": news_id,
                "time": first.news_time,
                "kind": first.kind,
                "title": first.title,
                "catalyst": first.catalyst or None,
                "stocks": [
                    {
                        "code": r.code,
                        "name": r["name"],
                        "pct": _float(r.pct),
                        "limited": _bool(r.limited),
                        "touched": _bool(r.touched),
                        "seal_time": r.seal_time or None,
                        "next_date": r.next_date or None,
                        "next_pct": _float(r.next_pct),
                        "next_limited": _bool(r.next_limited),
                    }
                    for _, r in g.iterrows()
                ],
            }  # fmt: skip
        )
    return sorted(out, key=lambda e: e["time"], reverse=True)


def _latest_session(day_rows: pd.DataFrame) -> pd.DataFrame:
    return day_rows[
        day_rows.session == ("close" if (day_rows.session == "close").any() else "noon")
    ]


def tally(ledger: pd.DataFrame) -> dict[str, Any]:
    """留存至今：点名股票里当天收盘涨停的比例，以及次日仍涨停的比例。"""
    rows = ledger[(ledger.session == "close") & (ledger.kind != "pending") & (ledger.limited != "")]
    done = rows[rows.next_limited != ""]
    return {
        "days": int(rows.date.nunique()),
        "stocks": len(rows),
        "limited": int((rows.limited == "1").sum()),
        "next_done": len(done),
        "next_limited": int((done.next_limited == "1").sum()),
    }


def build(
    ledger: pd.DataFrame, events: list[dict], day: str, session: str, generated: str
) -> dict[str, Any]:
    today = ledger[(ledger.date == day) & (ledger.session == session)]
    history = [
        {
            "date": d,
            "session": _latest_session(g).session.iloc[0],
            "events": _events(_latest_session(g)),
        }
        for d, g in sorted(ledger[ledger.date < day].groupby("date"), reverse=True)[:HISTORY_DAYS]
    ]
    return {
        "schema": 1,
        "asof": day,
        "session": session,
        "session_label": SESSIONS[session],
        "generated_at": generated,
        "note": NOTE,
        "source": "财联社电报（消息与点名股票）、腾讯行情（涨跌与涨停）、东方财富涨停池（封板时间）",
        "events": _events(today[today.kind != "pending"]),
        "pending": _events(today[today.kind == "pending"]),
        "history": history,
        "tally": tally(ledger),
    }


def run(previous: Path | None, out: Path, now: datetime) -> dict | None:
    session = session_of(now)
    if session is None:
        print("不在午间或收盘后的记录时段，或今天不是交易日；不记录。")
        return None
    day = now.astimezone(CN).date().isoformat()
    since = previous_close(day)
    with requests.Session() as http:
        events = classify(fetch_news(since - timedelta(minutes=1), http), since, now)
        old = read_ledger(previous)
        due = (old.date == since.date().isoformat()) & (old.next_date == "")
        codes = [s["code"] for e in events for s in e["stocks"]] + old.code[due].tolist()
        quotes = fetch_quotes(codes, day, http)
    generated = now.astimezone(CN).isoformat(timespec="seconds")
    ledger = update_ledger(old, events, quotes, seal_times(day), day, session, generated)
    problems = lost(old, ledger)
    if problems:
        raise RuntimeError("留存记录被改写：" + "；".join(problems[:5]))
    payload = build(ledger, events, day, session, generated)
    out.mkdir(parents=True, exist_ok=True)
    ledger.to_csv(out / LEDGER, index=False)
    (out / LATEST).write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, help="已发布的 market 目录")
    parser.add_argument("--out", type=Path, default=Path("out/events"))
    args = parser.parse_args(argv)
    payload = run(args.previous / LEDGER if args.previous else None, args.out, datetime.now(CN))
    if payload:
        print(
            payload["asof"],
            payload["session"],
            len(payload["events"]),
            "条消息",
            len(payload["pending"]),
            "条待验证",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
