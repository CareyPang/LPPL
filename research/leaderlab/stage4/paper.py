"""Replay a pinned Stage 4 paper book offline. Read-only unless explicitly requested."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from .decisions import classify
else:
    from decisions import classify

CST = timezone(timedelta(hours=8))
CAPITAL = 1_000_000.0
TRIAL_GROUPS = ["S", "P", "O", "SHADOW"]


class Trial:
    """One frozen cohort. Explicit state keeps simultaneous replays independent."""

    def __init__(self, frozen, pin, labels=None):
        self.pin = pin
        self.frozen = frozen
        self.picks = {row["code"]: row for row in frozen["picks"]}
        self.first = next(iter(self.picks), None)
        self.days = frozen["trading_days"]
        self.horizons = frozen["checkpoints"]
        if (
            len(self.picks) != len(frozen["picks"])
            or len(self.picks) > 3
            or frozen["accounts"] != TRIAL_GROUPS
            or self.horizons != [1, 3, 5]
        ):
            raise ValueError("名单或核验定义无效")
        calendar = [frozen["signal_day"], *self.days]
        if (
            len(self.days) != 6
            or calendar != sorted(set(calendar))
            or any(datetime.fromisoformat(d).weekday() >= 5 for d in calendar)
        ):
            raise ValueError("交易日顺序或长度无效")
        self.labels = labels or {
            "asof": frozen["signal_day"],
            "market": None,
            "note": "未提供观察标签",
            "labels": {c: {} for c in self.picks},
        }
        if self.labels["asof"] != frozen["signal_day"] or set(self.labels["labels"]) != set(
            self.picks
        ):
            raise ValueError("补充观察标签与封存日期或名单不符")

    @classmethod
    def read(cls, folder: Path, pin: str):
        raw = (folder / "frozen.json").read_bytes()
        if checksum(raw) != pin:
            raise ValueError("封存档校验失败")
        labels = folder / "stage_labels.json"
        return cls(
            json.loads(raw), pin, json.loads(labels.read_bytes()) if labels.exists() else None
        )


# Execution prices are the OPEN of bars labelled by end time, never their closes.
EARLIEST = {
    "OPEN": "09:30",
    "B1": "09:35",
    "B2": "09:40",
    "AM": "09:50",
    "TAIL": "14:45",
    "PM": "14:55",
    "CLOSE": "15:00",
}
FIELDS = {
    "OPEN": "flag pre price check up down",
    "B1": "low price amount volume",
    "B2": "low price amount volume",
    "AM": "flag price",
    "TAIL": "low high price amount volume downs rival active",
    "PM": "flag price",
    "CLOSE": "price amount",
}
HEADERS = [
    "date",
    "code",
    "event",
    "available_at",
    "source",
    "file",
    "flag",
    "pre",
    "price",
    "check",
    "up",
    "down",
    "low",
    "high",
    "amount",
    "volume",
    "downs",
    "rival",
    "active",
]


class Missing(Exception):
    """An unavailable cut-off stops only the account depending on it."""


def stamp(day: str, clock: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}:00+08:00")


def checksum(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def encode(obj) -> bytes:
    return (
        json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode(
            "utf-8"
        )
        + b"\n"
    )


def parse_event(trial, raw: dict, now: datetime, evidence: Path) -> dict:
    row = {k: v.strip() for k, v in raw.items() if v and v.strip()}
    day, code, event = (row[k] for k in ("date", "code", "event"))
    if code not in trial.picks or event not in EARLIEST:
        raise ValueError(f"非封存股票或未定义事件 {code} {event}")
    if datetime.fromisoformat(day).date().isoformat() != day:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    if day not in trial.days and (day <= trial.days[-1] or event not in ("OPEN", "CLOSE")):
        raise ValueError("复核窗外仅允许到期未卖出的后续开盘与收盘证据")
    available = datetime.fromisoformat(row["available_at"])
    if available.tzinfo is None or available.utcoffset() != timedelta(hours=8):
        raise ValueError("来源时间须含 +08:00")
    if (
        datetime.fromisoformat(day).weekday() >= 5
        or available < stamp(day, EARLIEST[event])
        or available > now
    ):
        raise ValueError(f"{day} {event} 周末、截点未到或未来数据")
    if len(row["source"]) < 2:
        raise ValueError("缺行情来源")
    report = (evidence / row["file"]).resolve()
    if not report.is_relative_to(evidence.resolve()) or not report.is_file():
        raise ValueError("file 需为 evidence 中已有的原始证据")
    digest = checksum(report.read_bytes())
    if not report.stat().st_size:
        raise ValueError("空证据")
    flag = row.get("flag", "")
    allowed = set(FIELDS[event].split())
    extras = set(row) - set(HEADERS[:6]) - allowed
    if extras:
        raise ValueError(f"{event} 混入其他截点字段 {sorted(extras)}")
    if event == "OPEN":
        if flag not in {"OK", "ST", "HALT"} and not (day > trial.days[-1] and flag == "CLOSED"):
            raise ValueError("OPEN 的 flag 必须为 OK / ST / HALT，核验窗后法定休市日可填 CLOSED")
        if flag in {"HALT", "CLOSED"}:
            if set(row) & (allowed - {"flag"}):
                raise ValueError("停牌不填虚拟报价")
            allowed = {"flag"}
        elif day != trial.days[0] or flag == "ST":
            allowed.discard("check")
    elif event in ("AM", "PM"):
        if flag not in {"OK", "NO_FILL"}:
            raise ValueError("成交 flag 必须为 OK / NO_FILL")
        if flag == "NO_FILL":
            if "price" in row:
                raise ValueError("无价不得填成交价格")
            allowed.discard("price")
    elif event == "TAIL":
        # Peer and active-segment flags are required only if the decision uses them.
        allowed -= {"downs", "rival", "active"}
    if allowed - set(row):
        raise ValueError(f"{event} 缺 {sorted(allowed - set(row))}")
    for key in set(row) & (set(HEADERS[7:])):
        num = float(row[key])
        if not math.isfinite(num):
            raise ValueError(f"{key} 无效")
        if key in {"downs", "rival", "active"}:
            if not num.is_integer() or num < 0 or (key != "downs" and num > 1):
                raise ValueError(f"{key} 标记无效")
            row[key] = int(num)
        elif num <= 0:
            raise ValueError(f"{key} 须为正值")
        else:
            row[key] = num
    if event == "OPEN" and flag not in {"HALT", "CLOSED"}:
        if not row["down"] < row["pre"] < row["up"] or not row["down"] <= row["price"] <= row["up"]:
            raise ValueError("开盘、前收参考、涨跌停价冲突")
    if "low" in row:
        if row["low"] > row["price"] or row["price"] > row.get("high", math.inf):
            raise ValueError("高低价与截点收盘冲突")
        avg = row["amount"] / row["volume"]
        if not row["low"] - 0.01 <= avg <= row.get("high", math.inf) + 0.01:
            raise ValueError("均价越界，请确认成交额为元，成交量为股")
    row["sha256"] = digest
    return row


def event_key(row: dict) -> tuple:
    return row["date"], row["code"], row["event"]


def load_book(
    trial, folder: Path, now: datetime, *, historical=False
) -> tuple[dict, str, int, datetime | None]:
    events, head, count, last = {}, trial.pin, 0, None
    for archive in sorted((folder / "records").glob("*.json")):
        block = json.loads(archive.read_bytes())
        # As-of replay only consumes the committed prefix visible on this clock.
        last_at = datetime.fromisoformat(block["logged_at"])
        if historical and last_at > now:
            break
        count += 1
        if block["parent"] != head or archive.name != f"{count:05d}.json":
            raise ValueError("流水缺页或摘要链不符")
        if last_at > now or (last is not None and last_at < last):
            raise ValueError("录入时间不连续")
        last = last_at
        for row in block["events"]:
            key = event_key(row)
            raw = {k: str(v) for k, v in row.items() if k != "sha256"}
            if key in events or parse_event(trial, raw, last, folder / "evidence") != row:
                raise ValueError(f"证据或流水已变化 {key}")
            events[key] = row
        head = checksum(encode({k: v for k, v in block.items() if k != "digest"}))
        if head != block["digest"]:
            raise ValueError("流水内容与校验值不一致")
    return events, head, count, last


def read_batch(trial, path: Path, existing: dict, now: datetime, evidence: Path) -> list[dict]:
    additions = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        data = csv.DictReader(handle)
        if data.fieldnames != HEADERS:
            raise ValueError("CSV 表头须与 input_template.csv 一致")
        for line, raw in enumerate(data, 2):
            if None in raw:
                raise ValueError(f"第 {line} 行列数有误")
            if not any(raw.get(k) for k in HEADERS[3:]):
                continue
            try:
                row = parse_event(trial, raw, now, evidence)
            except (KeyError, ValueError) as error:
                raise ValueError(f"第 {line} 行数据有误 {error}") from error
            key = event_key(row)
            previous = existing.get(key) or additions.get(key)
            if previous is not None and previous != row:
                raise ValueError(f"禁止改写、重选或覆盖 {key}")
            if previous is None:
                additions[key] = row
    return list(additions.values())


def append_block(folder: Path, rows: list, parent: str, count: int, now: datetime):
    records = folder / "records"
    records.mkdir(exist_ok=True)
    block = {"parent": parent, "logged_at": now.isoformat(), "events": rows}
    block["digest"] = checksum(encode(block))
    page = records / f"{count + 1:05d}.json"
    tmp = records / f"{page.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("xb") as writer:
            writer.write(encode(block))
            writer.flush()
            os.fsync(writer.fileno())
        os.link(tmp, page)  # commit a complete page atomically without replacing existing data
    finally:
        tmp.unlink(missing_ok=True)


def cost(value: float, sell=False) -> float:
    return max(5.0, value * 0.0003) + value * (0.00001 + 0.0005 + (0.0005 if sell else 0))


def exact_lots(price: float) -> int:
    shares = math.floor(CAPITAL / 3 / price / 100) * 100
    while shares > 0 and shares * price + cost(shares * price) > CAPITAL / 3:
        shares -= 100
    return shares


def require(events: dict, day: str, code: str, event: str) -> dict:
    key = (day, code, event)
    if key not in events:
        raise Missing(" ".join(key))
    return events[key]


def support(trial, events: dict, code: str) -> dict:
    today = trial.days[0]
    yesterday = trial.picks[code]["close"]
    opening = require(events, today, code, "OPEN")
    if opening["flag"] == "HALT" or opening["price"] >= yesterday:
        return {"trigger": False, "reason": "停牌或未低开"}
    b1 = require(events, today, code, "B1")
    b2 = require(events, today, code, "B2")
    v1 = b1["amount"] / b1["volume"]
    v2 = (b1["amount"] + b2["amount"]) / (b1["volume"] + b2["volume"])
    trigger = (
        b1["price"] > max(yesterday, v1) + 1e-6
        and b2["low"] > b1["low"]
        and b2["price"] > max(yesterday, v2) + 1e-6
    )
    return {
        "trigger": trigger,
        "vwap_0935": v1,
        "vwap_0940": v2,
        "low_0935": b1["low"],
        "low_0940": b2["low"],
        "c_0935": b1["price"],
        "c_0940": b2["price"],
    }


def execute_at(events: dict, day: str, code: str, opening: dict, event: str, buy=False):
    if opening["flag"] == "HALT":
        return None
    quote = require(events, day, code, event)
    if quote.get("flag") == "NO_FILL":
        return None
    price = quote["price"]
    if not opening["down"] <= price <= opening["up"]:
        raise ValueError(f"{day} {code} {event} 成交价超出交易限制")
    if price <= opening["down"] or (buy and price >= opening["up"]):
        return None
    return price


def entry(trial, events: dict, group: str):
    code = trial.first
    if code is None:
        return None, None, "预筛为空"
    if group in ("S", "SHADOW"):
        code = next((c for c in trial.picks if support(trial, events, c)["trigger"]), None)
        if not code:
            return None, None, "均未触发"
    opening = require(events, trial.days[0], code, "OPEN")
    if opening["flag"] != "OK":
        return code, None, "风险警示或停牌"
    if abs(opening["pre"] - trial.picks[code]["close"]) > 0.0001:
        return code, None, "参考前收跳变"
    if abs(opening["price"] - opening["check"]) > 0.0001:
        return code, None, "开盘价不一致"
    price = execute_at(events, trial.days[0], code, opening, "OPEN" if group == "O" else "AM", True)
    if price is None or exact_lots(price) < (200 if code.startswith("68") else 100):
        return code, None, "受限，未成交"
    return code, price, "纸面建仓"


@dataclass
class Position:
    code: str
    first_day: str
    qty: float
    cash: float
    floor: float
    marks: list
    previous_amount: float
    previous_limit_up: bool
    first_evaluated: bool = False
    review: bool = False
    queued: str = ""
    log: list = field(default_factory=list)
    nav: list = field(default_factory=lambda: [CAPITAL])

    @classmethod
    def buy(cls, trial, events: dict, group: str, code: str, price: float):
        n = exact_lots(price)
        fee = cost(n * price)
        item = trial.picks[code]
        floor = 0.0
        if group == "SHADOW":
            floor = min(require(events, trial.days[0], code, "B1")["low"], 0.94 * price)
        limit_pct = 120 if code.startswith(("30", "68")) else 110
        limit_hit = round(item["close"] * 100) == math.floor(
            item.get("pre", item["close_history"][-2]) * limit_pct + 0.500001
        )
        position = cls(
            code,
            trial.days[0],
            n,
            CAPITAL - n * price - fee,
            floor,
            item["close_history"][:],
            item["amount"],
            limit_hit,
        )
        position.log.append(
            {
                "date": trial.days[0],
                "time": "09:30" if group == "O" else "09:45",
                "event": "买入",
                "qty": n,
                "price": price,
                "cost": round(fee, 2),
            }
        )
        return position

    def adjust(self, day: str, pre: float):
        if abs(pre - self.marks[-1]) < 0.0001:
            return
        factor = pre / self.marks[-1]
        self.marks = [v * factor for v in self.marks]
        self.qty /= factor
        self.floor *= factor
        self.log.append(
            {
                "date": day,
                "event": "除权按参考前收衔接，持仓折为等价份额",
                "factor": factor,
                "units": self.qty,
            }
        )

    def equity(self, price: float, after_sale: bool = False):
        val = self.qty * price
        projected = cost(val, True) if after_sale and self.qty else 0
        return self.cash + val - projected

    def sell(self, day: str, when: str, price: float | None, action: str, reason: str):
        if not self.qty:
            return
        if day == self.first_day or price is None:
            self.queued = action
            self.log.append(
                {
                    "date": day,
                    "time": when,
                    "event": "顺延至可售开盘",
                    "order": action,
                    "reason": reason,
                }
            )
            return
        n = self.qty if action == "清仓" else 100 * math.floor(self.qty / 200)
        self.queued = ""
        if not n:
            self.log.append({"date": day, "time": when, "event": "不足整手，保留尾仓"})
            return
        fee = cost(n * price, True)
        self.qty -= n
        self.cash += n * price - fee
        self.log.append(
            {
                "date": day,
                "time": when,
                "event": action,
                "qty": n,
                "price": price,
                "cost": round(fee, 2),
                "reason": reason,
            }
        )
        if not self.qty:
            self.nav.append(self.cash)

    def morning(self, events: dict, day: str, opening: dict):
        b1 = require(events, day, self.code, "B1")
        b2 = require(events, day, self.code, "B2")
        vwap = (b1["amount"] + b2["amount"]) / (b1["volume"] + b2["volume"])
        failed = self.review and (b2["price"] < vwap or b2["low"] < self.floor)
        if self.review:
            self.log.append(
                {
                    "date": day,
                    "time": "09:40",
                    "event": "分歧复核",
                    "passed": not failed,
                    "vwap": vwap,
                    "floor": self.floor,
                }
            )
        self.review = False
        if failed or b2["price"] <= self.floor:
            price = execute_at(events, day, self.code, opening, "AM")
            self.sell(day, "09:45", price, "清仓", "分歧复核未过" if failed else "失守防线")

    def tail(self, events: dict, day: str, opening: dict):
        t = require(events, day, self.code, "TAIL")
        px = t["price"]
        prev = opening["pre"]
        below_ma = px < (sum(self.marks[-4:]) + px) / 5 - 1e-8
        broken = self.previous_limit_up and px < opening["up"] - 1e-6
        trend = False
        if not self.first_evaluated and not broken and px < prev and prev >= max(self.marks[-20:]):
            if "active" not in t:
                raise Missing(f"{day} {self.code} TAIL active 前一日阶段未核")
            trend = bool(t["active"])
        if not self.first_evaluated and (broken or trend):
            if "downs" not in t or ("rival" not in t and px < prev):
                raise Missing(f"{day} {self.code} TAIL 同行业截面缺失")
            clv = (px - t["low"]) / max(t["high"] - t["low"], 0.0001)
            ratio = t["amount"] * 48 / 45 / self.previous_amount
            diff = px / (t["amount"] / t["volume"]) - 1
            tier = classify(
                clv,
                px / prev - 1,
                diff,
                ratio,
                below_ma,
                bool(t.get("rival", 0) and px < prev),
                t["downs"],
            )
            self.first_evaluated = True
            self.log.append(
                {
                    "date": day,
                    "time": "14:45",
                    "event": "断板" if broken else "趋势首阴",
                    "tier": tier,
                    "clv": clv,
                    "ratio": ratio,
                    "vwap_diff": diff,
                }
            )
            if tier not in {"强承接", "待确认", "转弱"}:
                raise ValueError(f"未定义分类 {tier}")
            if tier != "转弱":
                self.floor = max(self.floor, t["low"])
            if tier == "强承接":
                return
            self.review = tier == "待确认"
            order = "减半" if self.review else "清仓"
            reason = "首次分类 · " + tier
        elif below_ma:
            order, reason = "清仓", "14:45 跌破动态 MA5"
        else:
            return
        price = None if day == self.first_day else execute_at(events, day, self.code, opening, "PM")
        self.sell(day, "14:50", price, order, reason)


def drawdown(path: list) -> float:
    peak, worst = CAPITAL, 0.0
    for equity in path:
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1)
    return worst


def nav_row(day: str, status: str, equity: float | None = None, **extra) -> dict:
    return {
        "date": day,
        "status": status,
        "value": round(equity, 2) if equity is not None else None,
        "return_pct": round(100 * (equity / CAPITAL - 1), 6) if equity is not None else None,
        **extra,
    }


def simulate(trial, events: dict, group: str, now: datetime) -> dict:
    checkpoints = {i: nav_row(trial.days[i], "待核") for i in trial.horizons}
    result = {
        "group": group,
        "status": "待核",
        "symbol": None,
        "entry_price": None,
        "checkpoints": checkpoints,
        "daily": [],
        "events": [],
        "exit_date": None,
        "net_pnl": None,
        "drawdown_pct": None,
    }
    pos = None
    try:
        code, price, why = entry(trial, events, group)
        result.update(symbol=code, entry_price=price, status=why)
        if not price:
            for i in trial.horizons:
                if now >= stamp(trial.days[i], "09:30"):
                    checkpoints[i] = nav_row(trial.days[i], "现金", CAPITAL)
            result.update(trades=0, win=None, net_pnl=0.0, net_return_pct=0.0, drawdown_pct=0.0)
            return result
        pos = Position.buy(trial, events, group, code, price)
        result["events"] = pos.log
        last_day = max(
            (d for d, c, ev in events if c == code and ev == "OPEN"), default=trial.days[-1]
        )
        date = datetime.fromisoformat(trial.days[-1]).date()
        later = []
        while date.isoformat() < last_day:
            date += timedelta(days=1)
            if date.weekday() < 5:
                later.append(date.isoformat())
        for index, day in enumerate(trial.days + later):
            if now < stamp(day, "09:30"):
                raise Missing(f"{day} 尚未开盘")
            if not pos.qty:
                if index in trial.horizons:
                    checkpoints[index] = nav_row(day, "已提前兑现", pos.cash)
                if index < trial.horizons[-1] and now >= stamp(day, "15:00"):
                    result["daily"].append(nav_row(day, "现金", pos.cash, shares=0))
                continue
            opening = require(events, day, code, "OPEN")
            if opening["flag"] == "CLOSED":
                continue
            halted = opening["flag"] == "HALT"
            if not halted and index:
                pos.adjust(day, opening["pre"])
            if index in trial.horizons or pos.queued or index >= 5:
                raw = execute_at(events, day, code, opening, "OPEN")
                if index in trial.horizons:
                    if raw is None:
                        checkpoints[index] = nav_row(
                            day,
                            "开盘不可售",
                            mark=round(
                                pos.equity(pos.marks[-1] if halted else opening["price"]), 2
                            ),
                        )
                    else:
                        checkpoints[index] = nav_row(
                            day,
                            "开盘净清算估值" if index < 5 else "开盘退出",
                            pos.equity(raw, True),
                        )
                if index >= 5:
                    pos.sell(day, "09:30", raw, "清仓", "五日到期")
                    if not pos.qty:
                        break
                elif pos.queued:
                    pos.sell(day, "09:30", raw, pos.queued, "隔夜挂起")
            if group == "SHADOW" and not halted and not pos.queued and pos.qty:
                if index > 0:
                    pos.morning(events, day, opening)
                if not pos.queued and pos.qty:
                    pos.tail(events, day, opening)
            if not pos.qty:
                result["daily"].append(nav_row(day, "已退出", pos.cash, shares=0))
                continue
            if not halted:
                closing = require(events, day, code, "CLOSE")
                pos.marks.append(closing["price"])
                pos.previous_amount = closing["amount"]
                pos.previous_limit_up = closing["price"] >= opening["up"] - 1e-6
            elif now < stamp(day, "15:00"):
                raise Missing(f"{day} 停牌待收盘")
            pos.nav.append(pos.equity(pos.marks[-1]))
            result["daily"].append(
                nav_row(
                    day,
                    "停牌沿用上次收盘" if halted else "收盘盯市",
                    pos.nav[-1],
                    shares=pos.qty,
                    queued=pos.queued,
                )
            )
        if pos.qty:
            result["status"] = "到期未卖出，等待下一交易日"
    except Missing as error:
        result.update(status="待核", missing=str(error))
    if pos is not None:
        result.update(shares_held=pos.qty, drawdown_pct=round(100 * drawdown(pos.nav), 6))
        if not pos.qty:
            net = pos.cash - CAPITAL
            result.update(
                status="已退出",
                exit_date=pos.log[-1]["date"],
                net_pnl=round(net, 2),
                net_return_pct=round(100 * net / CAPITAL, 6),
                trades=1,
                win=net > 0,
            )
    return result


def validate_cross_sections(events):
    for (day, code, event), row in events.items():
        if event == "OPEN":
            continue
        opening = events.get((day, code, "OPEN"))
        if not opening:
            raise ValueError(f"缺先行开盘记录 {day} {code}")
        if opening["flag"] in {"HALT", "CLOSED"}:
            raise ValueError(f"{day} {code} 停牌与分时冲突")
        if "price" in row and not opening["down"] <= row["price"] <= opening["up"]:
            raise ValueError(f"{day} {code} {event} 价格超限")
        if ("low" in row and row["low"] < opening["down"]) or (
            "high" in row and row["high"] > opening["up"]
        ):
            raise ValueError(f"{day} {code} {event} 高低超限")
        if event == "B1" and row["low"] > opening["price"]:
            raise ValueError(f"{day} {code} 首根低点高于开盘")
        tail = events.get((day, code, "TAIL"))
        if event in {"B1", "B2", "AM"} and tail and "price" in row:
            if not tail["low"] <= row.get("low", row["price"]) <= row["price"] <= tail["high"]:
                raise ValueError(f"{day} {code} 盘中区间矛盾")
        if event == "TAIL" and not row["low"] <= opening["price"] <= row["high"]:
            raise ValueError("开盘价不在 14:45 日内区间内")
        if event == "CLOSE" and tail and row["amount"] < tail["amount"]:
            raise ValueError("收盘成交额低于 14:45 累计额")


def evaluate(trial, events, now):
    # Published results never read post-cutoff rows. The CLI also rejects them at import.
    data = {
        key: row
        for key, row in events.items()
        if stamp(key[0], EARLIEST[key[2]]) <= now
        and datetime.fromisoformat(row["available_at"]) <= now
    }
    watch = []
    for code, item in trial.picks.items():
        obs = {
            "symbol": code,
            "name": item["name"],
            "close_T": item["close"],
            "structure": item["structure"],
            "ranks": item["ranks"],
            "trigger": None,
        }
        meta = trial.labels["labels"][code]
        obs.update(
            {
                k: meta[k]
                for k in ("stage_asof", "age", "stockwave", "wave_id", "industry_date")
                if k in meta
            }
        )
        try:
            obs.update(support(trial, data, code))
        except Missing as error:
            obs["missing"] = str(error)
        obs["quotes"] = [
            {
                "date": day,
                "open": data.get((day, code, "OPEN"), {}).get("price"),
                "close": data.get((day, code, "CLOSE"), {}).get("price"),
            }
            for day in trial.days
        ]
        watch.append(obs)
    accounts = {name: simulate(trial, data, name, now) for name in trial.frozen["accounts"]}
    comparisons = []
    for i in trial.horizons:
        values = {a: accounts[a]["checkpoints"][i]["value"] for a in accounts}

        def difference(a, b, values=values):
            if values[a] is None or values[b] is None:
                return None
            return round(values[a] - values[b], 2)

        comparisons.append(
            {
                "day": i,
                "date": trial.days[i],
                "S_minus_P_yuan": difference("S", "P"),
                "shadow_minus_S_yuan": difference("SHADOW", "S"),
            }
        )
    return {
        "checked_at": now.isoformat(timespec="seconds"),
        "signal_day": trial.frozen["signal_day"],
        "source_count": len({row.get("sha256") for row in data.values()}),
        "event_count": len(data),
        "watch": watch,
        "accounts": accounts,
        "comparisons": comparisons,
        "label_note": trial.labels["note"],
        "regime_T": trial.labels["market"],
    }


def publish(folder, report):
    result = folder / "result.json"
    tmp = result.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_bytes(encode(report))
    tmp.replace(result)
    summary = folder / "checkpoints.csv"
    tmp = summary.with_suffix(f".{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "组",
                "核验时间UTC+8",
                "入场后交易日",
                "日期",
                "状态",
                "可售净值_元",
                "净收益率_%",
                "不可售盯市值_元",
            ]
        )
        for group, row in report["accounts"].items():
            for i, p in row["checkpoints"].items():
                writer.writerow(
                    [
                        group,
                        report["checked_at"],
                        i,
                        p["date"],
                        p["status"],
                        p["value"],
                        p["return_pct"],
                        p.get("mark"),
                    ]
                )
    tmp.replace(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="Externally pinned frozen.json digest")
    parser.add_argument("--ingest", type=Path, help="Append only verified new events from CSV")
    parser.add_argument(
        "--publish", action="store_true", help="Update result.json and checkpoints.csv"
    )
    parser.add_argument(
        "--as-of", type=datetime.fromisoformat, help="Read-only replay clock (+08:00)"
    )
    args = parser.parse_args()
    if args.as_of and (args.ingest or args.publish):
        parser.error("--as-of is read-only")
    now = args.as_of or datetime.now(CST)
    if now.utcoffset() != timedelta(hours=8) or now > datetime.now(CST):
        parser.error("clock must use +08:00 and must not be in the future")
    folder = args.book
    trial = Trial.read(folder, args.sha256)
    cutoff = trial.frozen.get("snapshot_created_at", trial.frozen["signal_day"] + "T15:00:00+08:00")
    if now < datetime.fromisoformat(cutoff):
        parser.error("snapshot not available yet")
    events, head, count, _ = load_book(trial, folder, now, historical=bool(args.as_of))
    if args.ingest:
        additions = read_batch(trial, args.ingest, events, now, folder / "evidence")
        if additions:
            candidate = events | {event_key(row): row for row in additions}
            validate_cross_sections(candidate)
            evaluate(trial, candidate, now)
            append_block(folder, additions, head, count, now)
            events, head, count, _ = load_book(trial, folder, now)
    validate_cross_sections(events)
    report = evaluate(trial, events, now)
    report.update(book_digest=head, block_count=count, frozen_digest=trial.pin)
    if args.publish:
        publish(folder, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
