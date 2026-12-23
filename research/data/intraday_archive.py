"""收盘后存档候选股当天的盘中记录：Worker 逐分钟记下的条件触发、这十几只股票的分钟线，以及一份只追加的账本。

只存前一晚名单里的股票，不下载全市场。账本每行是一只股票在买入日或卖出日的结论；
卖出日那一行在前一日确实触发过买点时，按触发价算出扣成本后的结果。买卖条件没有回测。
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

CN = ZoneInfo("Asia/Shanghai")
WORKER = "https://lppl-stock-query.careypang.workers.dev"
MINUTE_URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
COST = 0.003
COLS = [
    "date", "role", "signal_date", "list", "code", "name", "plan", "state", "by", "time", "price",
    "events", "open", "prev_close", "close", "sealed_close", "problem", "buy_date", "buy_price",
    "exit_kind", "exit_price", "ret_net", "recorded_at",
]  # fmt: skip


def minute_rows(payload: dict, symbol: str, day: str) -> list[list] | None:
    """[时刻, 价格, 累计成交手数, 累计成交额]；行情日期不是 day 时返回 None。"""
    node = (payload.get("data") or {}).get(symbol) or {}
    data = node.get("data") or {}
    if str(data.get("date")) != day.replace("-", ""):
        return None
    out = []
    for row in data.get("data") or []:
        parts = str(row).split(" ")
        if len(parts) == 4 and parts[0] <= "1500":
            out.append([parts[0], float(parts[1]), int(float(parts[2])), float(parts[3])])
    return out or None


def ledger_rows(record: dict, minutes: dict[str, list], previous: pd.DataFrame, now: str) -> pd.DataFrame:
    day = record["date"]
    done = set(zip(previous.date, previous.role, previous.code, strict=True))
    rows = []
    for stock in record["stocks"].values():
        if (day, stock["role"], stock["code"]) in done:
            continue
        decision = stock.get("decision") or {}
        bars = minutes.get(stock["code"])
        close = bars[-1][1] if bars else None
        limit = stock.get("limit_up")
        row = {
            "date": day, "role": stock["role"], "signal_date": stock["signal_date"], "list": stock["list"],
            "code": stock["code"], "name": stock.get("name"), "plan": record.get("plan"),
            "state": decision.get("state"), "by": decision.get("by"), "time": decision.get("time"),
            "price": decision.get("price"),
            "events": " ".join(f"{e['id']}@{e['time']}" for e in stock.get("events") or []),
            "open": stock.get("open"), "prev_close": stock.get("prev_close"), "close": close,
            "sealed_close": None if close is None or limit is None else int(close >= limit - 0.0011),
            "problem": stock.get("problem"), "recorded_at": now,
        }  # fmt: skip
        if stock["role"] == "sell":
            bought = previous[
                (previous.role == "buy") & (previous.code == stock["code"]) & (previous.state == "buy")
                & (previous.signal_date == stock["signal_date"]) & (previous.date < day)
            ]  # fmt: skip
            if len(bought):
                buy = bought.iloc[-1]
                sold = decision.get("state") == "sell"
                exit_price = decision.get("price") if sold else close
                row |= {"buy_date": buy.date, "buy_price": float(buy.price),
                        "exit_kind": decision.get("by") if sold else "收盘仍持有",
                        "exit_price": exit_price}  # fmt: skip
                if exit_price is not None:
                    row["ret_net"] = round(float(exit_price) / float(buy.price) - 1 - COST, 5)
        rows.append(row)
    return pd.DataFrame(rows, columns=COLS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", help="默认今天（北京时间）")
    parser.add_argument("--previous", type=Path, required=True, help="已发布的 intraday 目录")
    parser.add_argument("--out", type=Path, default=Path("out/intraday"))
    parser.add_argument("--worker", default=WORKER)
    args = parser.parse_args(argv)
    now = datetime.now(CN)
    day = args.date or now.strftime("%Y-%m-%d")
    if day == now.strftime("%Y-%m-%d") and now.strftime("%H%M") < "1501":
        print("还没有收盘，不存档")
        return 0
    if (args.previous / f"{day}.json").is_file():
        print(f"{day} 已经存档，不改写")
        return 0
    session = requests.Session()
    response = session.get(f"{args.worker}/intraday", params={"date": day}, timeout=20)
    if response.status_code == 404:
        print(f"{day} 没有盘中记录（休市，或当天名单没有取到）")
        return 0
    response.raise_for_status()
    record = response.json()
    if record.get("date") != day or not isinstance(record.get("stocks"), dict):
        raise RuntimeError("盘中记录的日期或结构不对")
    minutes, missing = {}, []
    for code in sorted({s["code"] for s in record["stocks"].values()}):
        symbol = ("sh" if code.startswith("6") else "sz") + code
        rows = None
        for _ in range(3):
            try:
                rows = minute_rows(session.get(MINUTE_URL, params={"code": symbol}, timeout=15).json(), symbol, day)
                break
            except (requests.RequestException, ValueError):
                time.sleep(2)
        if rows is None:
            missing.append(code)
        else:
            minutes[code] = rows
        time.sleep(0.2)
    if not minutes:
        print(f"{day} 的分钟线一只都没有取到（腾讯只给最近一个交易日），不存档")
        return 0
    path = args.previous / "intraday_ledger.csv"
    previous = (
        pd.read_csv(path, dtype={"code": str}) if path.is_file() else pd.DataFrame(columns=COLS)
    ).reindex(columns=COLS)
    stamp = now.isoformat(timespec="seconds")
    added = ledger_rows(record, minutes, previous, stamp)
    args.out.mkdir(parents=True, exist_ok=True)
    # 已有的行原样保留（逐字节），只在后面追加，避免重写时把 1 变成 1.0。
    old = path.read_text(encoding="utf-8") if path.is_file() else ",".join(COLS) + "\n"
    (args.out / "intraday_ledger.csv").write_text(
        old + ("" if old.endswith("\n") else "\n") + added.to_csv(index=False, header=False), encoding="utf-8"
    )
    payload = {
        "schema": "intraday_archive_v1", "date": day, "archived_at": stamp,
        "source": "腾讯分钟线（收盘后取全天）；触发记录来自 Worker 盘中逐分钟的判断",
        "note": "买卖条件没有回测；只作记录和检验，不是买入或卖出建议。",
        "minutes_cols": ["时刻", "价格", "累计成交手数", "累计成交额"],
        "minutes_missing": missing, "record": record, "minutes": minutes,
    }  # fmt: skip
    (args.out / f"{day}.json").write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8"
    )
    print(f"{day}: {len(record['stocks'])} 条记录，分钟线 {len(minutes)} 只，缺 {len(missing)} 只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
