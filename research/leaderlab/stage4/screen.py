"""Stage 4 close-only shortlist. Input dates must come from an exchange calendar."""

from __future__ import annotations

import argparse
import csv
import math
from datetime import date, datetime, timedelta
from pathlib import Path

if __package__:
    from .paper import CST, EARLIEST, HEADERS, TRIAL_GROUPS, checksum, encode, stamp
else:
    from paper import CST, EARLIEST, HEADERS, TRIAL_GROUPS, checksum, encode, stamp


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        yield from csv.DictReader(fp)


def ranks(values):
    """Descending minimum rank. Equal values share the lower numerical rank."""
    by_value = {}
    for index, value in enumerate(sorted(values.values(), reverse=True), start=1):
        by_value.setdefault(value, index)
    return {code: by_value[v] for code, v in values.items()}


def ranked_history(history, code):
    """Link past closes onto T's basis via each day's own reference price."""
    linked = []
    scale = 1.0
    following_pre = None
    for day in reversed(history):
        if code not in day:
            break
        row = day[code]
        if following_pre is not None:
            scale *= following_pre / row["c"]
        linked.append(row["c"] * scale)
        following_pre = row["pre"]
    return linked[::-1]


def select(history):
    latest = history[-1]
    valid = {c: r for c, r in latest.items() if not r["st"]}
    adjusted = {code: ranked_history(history, code) for code in valid}
    amount = ranks({code: row["amt"] for code, row in valid.items()})
    momentum = {}
    for horizon in (5, 10, 20):
        gains = {
            code: round(100 * (marks[-1] / marks[-1 - horizon] - 1), 8)
            for code, marks in adjusted.items()
            if len(marks) > horizon
        }
        momentum[horizon] = ranks(gains)
    top = [
        code
        for code in momentum[5]
        if min(group.get(code, 32767) for group in momentum.values()) <= 10
    ]
    focus = sorted((c for c in top if amount[c] <= 50), key=lambda c: (-valid[c]["amt"], c))
    picks = []
    for code in focus[:3]:
        row = valid[code]
        ranks_t = {f"rank{n}": group.get(code) for n, group in momentum.items()}
        windows = [f"{n}日" for n, group in momentum.items() if group.get(code, 32767) <= 10]
        picks.append(
            {
                "code": code,
                "name": row["name"],
                "pre": row["pre"],
                "close": row["c"],
                "amount": row["amt"],
                "close_history": adjusted[code],
                "structure": "/".join(windows) + "前十",
                "ranks": dict(ranks_t, rankA=amount[code]),
            }
        )
    funnel = dict(
        universe=len(latest),
        eligible=len(valid),
        valid5=len(momentum[5]),
        momentum_top10=len(top),
        also_amount_top50=len(focus),
        picks=len(picks),
    )
    return picks, funnel


def screen(calendar_path: Path, daily_path: Path, as_of: datetime):
    if as_of.utcoffset() != timedelta(hours=8) or as_of < stamp(as_of.date().isoformat(), "15:00"):
        raise ValueError("使用 T 日收盘后 +08:00 截点")
    calendar = list(read_rows(calendar_path))
    dates = [row["date"] for row in calendar]
    if (
        len(dates) != 27
        or dates != sorted(set(dates))
        or dates[20] != as_of.date().isoformat()
        or any(date.fromisoformat(d).weekday() >= 5 for d in dates)
    ):
        raise ValueError("须提供连续 21 个历史交易日及 6 个后续交易日，T 日为第 21 行")
    panels = {d: {} for d in dates[:21]}
    for raw in read_rows(daily_path):
        day, code = raw["date"], raw["code"]
        if day not in panels:
            raise ValueError("日线含截点外行情")
        available = datetime.fromisoformat(raw["available_at"])
        if (
            available.utcoffset() != timedelta(hours=8)
            or not stamp(day, "15:00") <= available <= as_of
        ):
            raise ValueError("收盘资料未到或晚于截点")
        if (
            len(code) != 6
            or not code.isdigit()
            or not code.startswith(("00", "30", "60", "68"))
            or code in panels[day]
        ):
            raise ValueError(f"{day} {code} 不属于沪深普通股范围或重复")
        fields = {key: float(raw[key]) for key in ("pre", "c", "amt", "vol")}
        if not all(math.isfinite(x) and x > 0 for x in fields.values()):
            raise ValueError(f"{day} {code} 非正或无效行情，停牌请移出当日可交易截面")
        name = raw["name"].strip()
        if not name or raw.get("st", "") not in {"", "0", "1"}:
            raise ValueError("缺股票名称或 st 非 0/1")
        st = raw.get("st") == "1" or "ST" in name.upper() or "退" in name
        panels[day][code] = dict(fields, name=name, st=st)
    for row in calendar[:21]:
        expected = int(row["expected_rows"])
        if expected <= 0 or len(panels[row["date"]]) != expected:
            raise ValueError(f"{row['date']} 当日截面行数与清单不符")
    picks, funnel = select(list(panels.values()))
    return dict(
        signal_day=dates[20],
        trading_days=dates[21:],
        checkpoints=[1, 3, 5],
        history_dates=dates[:21],
        accounts=TRIAL_GROUPS,
        picks=picks,
        funnel=funnel,
        snapshot_created_at=as_of.isoformat(),
        evidence_sha256={
            "daily": checksum(daily_path.read_bytes()),
            "calendar": checksum(calendar_path.read_bytes()),
        },
    )


def freeze(result, folder):
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "evidence").mkdir()
    raw = encode(result)
    (folder / "frozen.json").write_bytes(raw)
    with (folder / "input_template.csv").open("x", newline="", encoding="utf-8-sig") as fp:
        writer = csv.DictWriter(fp, fieldnames=HEADERS)
        writer.writeheader()
        for day in result["trading_days"]:
            for row in result["picks"]:
                for event in EARLIEST:
                    writer.writerow(dict(date=day, code=row["code"], event=event))
    return checksum(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calendar", type=Path, required=True)
    parser.add_argument("--daily", type=Path, required=True)
    parser.add_argument("--as-of", type=datetime.fromisoformat, required=True)
    parser.add_argument("--book", type=Path, required=True, help="New, non-existing directory")
    args = parser.parse_args()
    if args.as_of.tzinfo is None or args.as_of > datetime.now(CST):
        parser.error("as-of must be timezone-aware and cannot be in the future")
    result = screen(args.calendar, args.daily, args.as_of)
    pin = freeze(result, args.book)
    print(result["funnel"])
    for item in result["picks"]:
        print(item["code"], item["name"], item["ranks"])
    print("frozen_sha256", pin)


if __name__ == "__main__":
    main()
