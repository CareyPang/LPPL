"""盯住的龙虎榜席位：每天记下它们买卖了什么，和此前的记录比出新进、加仓、卖出。

只是如实记录席位动向。席位叫法来自市场传言，不是交易所披露的身份；
龙虎榜收盘后才公布，席位卖出只有那只股票当天再上榜才看得到。跟着买有没有用，没有回测。
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date, timedelta
from pathlib import Path

from .lhb_seats import _normalize_seat_name, _write_json, fetch_lhb_seats

ROOT = Path(__file__).resolve().parents[2]
WATCH_PATH = ROOT / "data" / "seat_watch.json"
FIELDS = ["date", "group", "seat", "code", "name", "list", "buy", "sell"]
LOOKBACK = 30  # “新进”指此前 30 个自然日内这个席位没有买过这只股票
NOTE = (
    "席位叫法来自市场传言，不是交易所披露的身份。龙虎榜收盘后公布；"
    "席位卖出只有该股当天再上榜才看得到。只作记录，没有回测，不是买卖建议。"
)


def load_ledger(path: Path | None) -> list[dict]:
    if not path or not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def day_rows(payload: dict, watch: dict[str, list[str]]) -> list[dict]:
    """当天盯住的席位在每只股票上的买卖额。同一只股票单日榜和多日榜都有时只记单日榜。"""
    group_of = {seat: group for group, seats in watch.items() for seat in seats}
    cells: dict[tuple, dict] = {}
    for seat in payload.get("seats") or []:
        name = _normalize_seat_name(seat["seat"])
        if name not in group_of:
            continue
        for trade in seat["trades"]:
            cell = cells.setdefault((name, trade["code"], trade["list"]), {"name": trade["name"], "buy": 0.0, "sell": 0.0})
            cell["buy" if trade["side"] == "in" else "sell"] += trade["amount"]
    rows = []
    for (seat, code, kind), cell in sorted(cells.items()):
        if kind == "multi" and (seat, code, "single") in cells:
            continue
        rows.append(
            dict(date=payload["asof"], group=group_of[seat], seat=seat, code=code, name=cell["name"],
                 list=kind, buy=round(cell["buy"], 2), sell=round(cell["sell"], 2))
        )
    return rows


def events(asof: str, rows: list[dict], ledger: list[dict], payload: dict, watch: dict) -> list[dict]:
    since = (date.fromisoformat(asof) - timedelta(days=LOOKBACK)).isoformat()
    watched = {seat for seats in watch.values() for seat in seats}
    others: dict[str, list[dict]] = {}
    for seat in payload.get("seats") or []:
        if not seat.get("alias") or seat["alias"] in watch or _normalize_seat_name(seat["seat"]) in watched:
            continue
        buys: dict[str, dict[str, float]] = {}
        for trade in seat["trades"]:
            if trade["side"] == "in":
                kinds = buys.setdefault(trade["code"], {})
                kinds[trade["list"]] = kinds.get(trade["list"], 0.0) + trade["amount"]
        for code, kinds in buys.items():  # 多日榜含当天，两张榜都有时只算单日榜
            amount = kinds["single"] if "single" in kinds else sum(kinds.values())
            others.setdefault(code, []).append({"alias": seat["alias"], "amount": amount})
    merged: dict[tuple, dict] = {}
    for row in rows:
        item = merged.setdefault(
            (row["group"], row["code"]),
            dict(group=row["group"], code=row["code"], name=row["name"], buy=0.0, sell=0.0, multi=False),
        )
        item["buy"] += float(row["buy"])
        item["sell"] += float(row["sell"])
        item["multi"] |= row["list"] == "multi"
    out = []
    for (group, code), item in merged.items():
        net: dict[str, float] = {}
        for r in ledger:
            if r["group"] == group and r["code"] == code and since <= r["date"] < asof:
                net[r["date"]] = net.get(r["date"], 0.0) + float(r["buy"]) - float(r["sell"])
        bought = sorted(day for day, value in net.items() if value > 0)
        if item["buy"] > item["sell"]:
            kind = "add" if bought else "new"
        elif item["sell"] > 0:
            kind = "sell"
        else:
            continue
        seen = {}
        for other in others.get(code, []):
            seen[other["alias"]] = seen.get(other["alias"], 0.0) + other["amount"]
        out.append(
            dict(item, kind=kind, buy=round(item["buy"], 2), sell=round(item["sell"], 2),
                 last_buy=bought[-1] if bought else None,
                 with_seats=[{"alias": a, "amount": round(v, 2)} for a, v in sorted(seen.items(), key=lambda x: -x[1])])
        )
    order = {"new": 0, "add": 1, "sell": 2}
    return sorted(out, key=lambda e: (order[e["kind"]], -max(e["buy"], e["sell"]), e["code"]))


def build(payload: dict, ledger: list[dict], watch: dict) -> tuple[dict, list[dict]]:
    asof = payload["asof"]
    rows = day_rows(payload, watch)
    if any(r["date"] > asof for r in ledger):
        new_ledger = ledger  # 账本已有更晚的日子，不回头改
    else:
        # 当天可能先跑到一份不全的榜单，所以当天的行按最新榜单重写；更早的日子不动
        ledger = [r for r in ledger if r["date"] < asof]
        new_ledger = ledger + [{k: str(v) for k, v in r.items()} for r in rows]
    latest = dict(
        schema="seat_watch.v1", asof=asof, source="东方财富龙虎榜", lookback_days=LOOKBACK,
        watch=watch, events=events(asof, rows, ledger, payload, watch), note=NOTE,
    )
    return latest, new_ledger


def write_ledger(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="盯住的龙虎榜席位：新进、加仓、卖出")
    parser.add_argument("--lhb", default="out/market/lhb_seats_latest.json")
    parser.add_argument("--previous", default=None, help="已发布的账本")
    parser.add_argument("--out", default="out/market")
    parser.add_argument("--watch", default=str(WATCH_PATH))
    parser.add_argument("--backfill", nargs=2, metavar=("FROM", "TO"), help="账本为空时按日期区间补记")
    args = parser.parse_args(argv)
    watch = json.loads(Path(args.watch).read_text(encoding="utf-8"))
    ledger = load_ledger(Path(args.previous) if args.previous else None)
    if args.backfill:
        day, end = (date.fromisoformat(x) for x in args.backfill)
        payloads = []
        while day <= end:
            if day.weekday() < 5:
                payloads.append(fetch_lhb_seats(day.isoformat()))
            day += timedelta(days=1)
    else:
        payloads = [json.loads(Path(args.lhb).read_text(encoding="utf-8"))]
    latest = None
    for payload in payloads:
        if payload.get("seats"):
            latest, ledger = build(payload, ledger, watch)
    if latest is None:
        raise SystemExit("没有龙虎榜席位数据")
    out = Path(args.out)
    write_ledger(out / "seat_watch_ledger.csv", ledger)
    _write_json(out / "seat_watch_latest.json", latest)
    print(f"{latest['asof']} 盯住的席位: {len(latest['events'])} 条变化, 账本 {len(ledger)} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
