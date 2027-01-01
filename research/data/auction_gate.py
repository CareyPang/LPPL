"""龙头 + 龙虎榜 09:25 集合竞价门控自动留档与 15:06 收盘回填（严格 PIT，不构成买入建议）。

职责：
1. 每个交易日 09:25 之后（09:26 / 09:28 由 event_forecast.yml 触发），读取 stock-results
   已发布的 market/daily_review_latest.json（龙头路线一 L-R7/Z2 + 路线二 LeaderLab 早修/D·H）
   与 market/lhb_seats_latest.json（龙虎榜纯买精选 + 绿灯锁仓 + 橙红灯风控），经腾讯实时接口
   批量拉取次日 09:25 开盘价并按与前端 auction-gate.js 完全一致的规则判定门控状态。
2. 严格校验 quote_date > signal_asof，避免把信号日当日旧开盘价混作次日集合竞价。
3. 写入 out/auction_gate_latest.json（前端离线/兜底读取）与不可变追加台账 out/auction_gate_ledger.csv；
   15:00 后再次运行时自动回填当日记录的收盘价、收盘涨跌幅与是否封涨停。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

CN = ZoneInfo("Asia/Shanghai")
TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q={codes}"
HEADERS = {"User-Agent": "Mozilla/5.0"}

LEDGER_COLS = [
    "trade_date",
    "signal_asof",
    "scope",
    "group_key",
    "group_label",
    "rule",
    "code",
    "name",
    "regime_phase",
    "regime_blocked",
    "open",
    "prev_close",
    "open_pct",
    "status",
    "label",
    "win_status",
    "win_label",
    "recorded_at",
    "close_price",
    "close_pct",
    "sealed_up",
    "filled_at",
]


def bare_code(code: Any) -> str:
    m = re.search(r"(?:^(?:sh|sz|bj))?(\d{6})$", str(code or "").strip().lower())
    return m.group(1) if m else ""


def to_prefixed(code: Any) -> str:
    raw = str(code or "").strip().lower()
    if re.fullmatch(r"(?:sh|sz|bj)\d{6}", raw):
        return raw
    c = bare_code(raw)
    if not c:
        return ""
    if c.startswith(("6", "90", "11")):
        return f"sh{c}"
    if c.startswith(("0", "3", "2", "12")):
        return f"sz{c}"
    if c.startswith(("4", "8", "92")):
        return f"bj{c}"
    return ""


def board_limit_pct(code: str, name: str = "") -> float:
    if "ST" in str(name or "").upper():
        return 5.0
    c = bare_code(code)
    if c.startswith(("30", "68", "11", "12")):
        return 20.0
    if c.startswith(("43", "83", "87", "92")):
        return 30.0
    return 10.0


def parse_quote_dt(time_str: str) -> tuple[str, int] | None:
    s = str(time_str or "").strip()
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(?:\d{2})?", s)
    if not m:
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::\d{2})?", s)
    if not m:
        return None
    hh, mm = int(m.group(4)), int(m.group(5))
    if hh > 23 or mm > 59:
        return None
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}", hh * 60 + mm


def _opt_float(fields: list[str], idx: int) -> float | None:
    if idx >= len(fields):
        return None
    raw = str(fields[idx] or "").strip()
    if not raw:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if val == val else None


def parse_tencent_quotes(text: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r'v_([A-Za-z0-9.]+)="([^"]*)"', str(text or "")):
        pref = m.group(1).lower()
        fields = m.group(2).split("~")
        if len(fields) < 35:
            continue
        try:
            price = float(fields[3])
            prev_close = float(fields[4])
            open_px = float(fields[5])
            pct = float(fields[32]) if fields[32] != "" else None
        except (ValueError, TypeError):
            continue
        if price <= 0 or prev_close <= 0:
            continue

        c6 = bare_code(pref)
        lot_shares = 1.0 if c6.startswith(("688", "689")) else 100.0  # L1 五档手数在腾讯 qt 中统一为手(100股)
        book_lot_shares = 100.0
        bids: list[list[float]] = []
        asks: list[list[float]] = []
        for lv in range(5):
            bp = _opt_float(fields, 9 + lv * 2)
            bv = _opt_float(fields, 10 + lv * 2)
            if bp is not None and bp > 0 and bv is not None and bv > 0:
                bids.append([round(bp, 2), round(bv, 2)])
            ap = _opt_float(fields, 19 + lv * 2)
            av = _opt_float(fields, 20 + lv * 2)
            if ap is not None and ap > 0 and av is not None and av > 0:
                asks.append([round(ap, 2), round(av, 2)])

        # 成交额(元)：优先读 f[35] "最新价/成交量/成交额(元)" 精确值，回退 f[37] 成交额(万元)*10000
        amount_yuan: float | None = None
        if len(fields) > 35 and "/" in str(fields[35] or ""):
            parts35 = str(fields[35]).split("/")
            if len(parts35) >= 3:
                try:
                    amt35 = float(parts35[2])
                    if amt35 >= 0:
                        amount_yuan = amt35
                except ValueError:
                    pass
        if amount_yuan is None:
            amt_wan = _opt_float(fields, 37)
            if amt_wan is not None and amt_wan >= 0:
                amount_yuan = amt_wan * 10000.0

        bid_depth = sum(p * v * book_lot_shares for p, v in bids)
        ask_depth = sum(p * v * book_lot_shares for p, v in asks)
        tot_depth = bid_depth + ask_depth
        imbalance = round((bid_depth - ask_depth) / tot_depth, 4) if tot_depth > 0 else 0.0
        spread_bps: float | None = None
        if bids and asks and asks[0][0] >= bids[0][0] and bids[0][0] > 0:
            mid = 0.5 * (asks[0][0] + bids[0][0])
            spread_bps = round((asks[0][0] - bids[0][0]) / mid * 10000.0, 2)

        vol_lots = _opt_float(fields, 6)
        out[pref] = {
            "price": price,
            "prev_close": prev_close,
            "open": open_px if open_px > 0 else None,
            "high": _opt_float(fields, 33),
            "low": _opt_float(fields, 34),
            "pct": pct,
            "time": str(fields[30] or ""),
            "volume_lots": vol_lots,
            "volume_shares": round(vol_lots * lot_shares, 2) if (vol_lots is not None and vol_lots >= 0) else None,
            "outer_lots": _opt_float(fields, 7),
            "inner_lots": _opt_float(fields, 8),
            "amount_yuan": round(amount_yuan, 2) if amount_yuan is not None else None,
            "turnover_pct": _opt_float(fields, 38),
            "amplitude_pct": _opt_float(fields, 43),
            "float_mcap_yi": _opt_float(fields, 44),
            "limit_up": _opt_float(fields, 47),
            "limit_down": _opt_float(fields, 48),
            "vol_ratio": _opt_float(fields, 49),
            "bids": bids,
            "asks": asks,
            "bid1_px": bids[0][0] if bids else None,
            "bid1_lots": bids[0][1] if bids else 0.0,
            "ask1_px": asks[0][0] if asks else None,
            "ask1_lots": asks[0][1] if asks else 0.0,
            "bid_depth_yuan": round(bid_depth, 2),
            "ask_depth_yuan": round(ask_depth, 2),
            "spread_bps": spread_bps,
            "book_imbalance": imbalance,
        }
    return out


def fetch_tencent_quotes(codes: list[str], timeout: int = 12) -> dict[str, dict[str, Any]]:
    prefs = sorted({to_prefixed(c) for c in codes if to_prefixed(c)})
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(prefs), 50):
        chunk = prefs[i : i + 50]
        url = TENCENT_QUOTE_URL.format(codes=",".join(chunk))
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        out.update(parse_tencent_quotes(resp.content.decode("gbk", errors="ignore")))
    return out


def evaluate_item(
    item: dict[str, Any],
    quote: dict[str, Any] | None,
    *,
    signal_asof: str,
    regime_blocked: bool,
    accel_mode: str = "x2",
) -> dict[str, Any]:
    limit_pct = board_limit_pct(item["code"], item.get("name", ""))
    res: dict[str, Any] = {
        "code": bare_code(item["code"]),
        "name": item.get("name") or bare_code(item["code"]),
        "rule": item["rule"],
        "group_key": item["group_key"],
        "group_label": item["group_label"],
        "rank": item.get("rank", 0),
        "quote_date": None,
        "quote_time": None,
        "open": None,
        "prev_close": None,
        "price": None,
        "open_pct": None,
        "live_pct": None,
        "status": "missing",
        "label": "暂无实时行情",
    }
    if not quote:
        return res
    dt = parse_quote_dt(str(quote.get("time") or ""))
    prev_close = quote.get("prev_close")
    open_px = quote.get("open")
    price = quote.get("price")
    live_pct = quote.get("pct")
    res["quote_date"] = dt[0] if dt else None
    res["quote_time"] = str(quote.get("time") or "")
    res["prev_close"] = prev_close
    res["open"] = open_px
    res["price"] = price
    res["live_pct"] = round(float(live_pct), 2) if live_pct is not None else None

    if signal_asof and dt and dt[0] <= signal_asof:
        res.update(status="waiting", label="待次日 09:25")
        return res
    if dt and dt[1] < 565:
        if open_px and prev_close:
            res["open_pct"] = round((open_px / prev_close - 1.0) * 100.0, 2)
        res.update(status="pre", label="预竞价未锁定")
        return res
    if not open_px or not prev_close:
        res.update(status="waiting", label="开盘价未出")
        return res

    open_pct = round((open_px / prev_close - 1.0) * 100.0, 2)
    res["open_pct"] = open_pct
    is_oneword = open_pct >= limit_pct - 0.25
    is_limit_dn = open_pct <= -(limit_pct - 0.25)

    rule = item["rule"]
    if rule == "lhb_risk":
        if is_limit_dn or open_pct <= -5.0:
            res.update(status="risk_down", label="核按钮低开（警示）")
        elif open_pct < 0:
            res.update(status="risk_down", label="低开承压")
        else:
            res.update(status="risk_up", label="一字开盘" if is_oneword else "红开观察")
        return res

    if is_oneword:
        res.update(status="oneword", label="一字买不到")
        return res
    if is_limit_dn:
        res.update(status="reject", label="跌停核按钮")
        return res

    status, label = "reject", "未通过"
    if rule == "accel":
        if accel_mode == "win":
            is_first = item.get("rank") == 1 and item.get("group_key") == "l_r7"
            if 3.0 <= open_pct < 8.0:
                status = "pass" if is_first else "watch"
                label = "竞价通过（+3%~+8%）" if is_first else "竞价在区间（非第1名）"
            elif open_pct >= 8.0:
                status, label = "overheat", "高开过热（≥+8%）"
            else:
                status = "reject"
                label = "低开淘汰" if open_pct < 0 else "竞价偏弱（<+3%）"
        else:
            if 2.0 <= open_pct < 6.0:
                status = "watch" if item.get("group_key") == "z2" else "pass"
                label = "Z2 区间观察（+2%~+6%）" if item.get("group_key") == "z2" else "竞价通过（L-R8 +2%~+6%）"
            elif open_pct >= 6.0:
                status, label = "overheat", "高开过热（≥+6%）"
            else:
                status = "reject"
                label = "低开淘汰" if open_pct < 0 else "竞价偏弱（<+2%）"
    elif rule == "pullback_young":
        if -4.5 <= open_pct < 0.0:
            status, label = "watch", "待09:40确认（禁09:25买）"
        elif 0.0 <= open_pct <= 1.5:
            status, label = "watch", "放宽观察（0%~+1.5%）"
        elif open_pct < -4.5:
            status, label = "reject", "核按钮低开（<-4.5%）"
        else:
            status, label = "overheat", "高开淘汰（>+1.5%）"
    elif rule == "pullback_dh":
        if -4.5 <= open_pct <= 1.5:
            status, label = "watch", "早盘观察（-4.5%~+1.5%）"
        elif open_pct < -4.5:
            status, label = "reject", "低开过深（<-4.5%）"
        else:
            status, label = "overheat", "高开淘汰（>+1.5%）"
    elif rule in ("lhb_pick", "lhb_green"):
        ct_mode = item.get("caitian_mode") if rule == "lhb_pick" else None
        if ct_mode == "caitian_m2":
            if -2.0 <= open_pct <= 6.5:
                status, label = "pass", "竞价通过（彩田主升 -2%~+6.5%）"
            elif open_pct > 6.5:
                status, label = "overheat", "高开过热（>+6.5%）"
            else:
                status, label = "reject", "深低开淘汰（<-2%）"
        elif ct_mode == "caitian_m13":
            if -6.0 <= open_pct <= 3.5:
                status, label = "pass", "竞价通过（彩田低平开 -6%~+3.5%）"
            elif open_pct > 3.5:
                status, label = "overheat", "非板高开防透支（>+3.5%）"
            else:
                status, label = "reject", "核按钮过深（<-6%）"
        else:
            if 2.0 <= open_pct < 7.0:
                status, label = "pass", "竞价通过（+2%~+7%）"
            elif open_pct >= 7.0:
                status, label = "overheat", "高开过热（≥+7%）"
            else:
                status = "reject"
                label = "低开禁吸" if open_pct < 0 else "竞价偏弱（<+2%）"

    if regime_blocked and status in ("pass", "watch"):
        status, label = "blocked", "退潮停手（禁开）"

    res.update(status=status, label=label)
    return res


def collect_leaders(daily_review: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(daily_review, dict):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def push(row: dict[str, Any]) -> None:
        c = bare_code(row.get("code"))
        if not c:
            return
        track_key = "accel" if row["rule"] == "accel" else "pullback"
        k = f"{track_key}:{c}"
        if k in seen:
            return
        seen.add(k)
        out.append({**row, "code": c})

    r7_obj = daily_review.get("l_r7") or {}
    r7 = r7_obj.get("clean_picks") if isinstance(r7_obj.get("clean_picks"), list) else (r7_obj.get("picks") or [])
    for idx, p in enumerate(r7, 1):
        push({
            "code": p.get("code"),
            "name": p.get("name") or p.get("code"),
            "rule": "accel",
            "group_key": "l_r7",
            "group_label": f"路线一·L-R7 #{idx}",
            "rank": idx,
        })
    for r in daily_review.get("rules") or []:
        if isinstance(r, dict) and r.get("key") == "Z2":
            for p in r.get("picks") or []:
                push({
                    "code": p.get("code"),
                    "name": p.get("name") or p.get("code"),
                    "rule": "accel",
                    "group_key": "z2",
                    "group_label": "路线一·Z2 对照",
                    "rank": 0,
                })
    pb = daily_review.get("pullback_watch") or {}
    for idx, p in enumerate(((pb.get("leaderlab_young") or {}).get("picks") or []), 1):
        push({
            "code": p.get("code"),
            "name": p.get("name") or p.get("code"),
            "rule": "pullback_young",
            "group_key": "young",
            "group_label": f"路线二·回调早修 #{idx}",
            "rank": idx,
        })
    dh = pb.get("dh") or {}
    for key, label in (("D", "路线二·D反包"), ("H", "路线二·H辨识度")):
        for s in (dh.get(key) or [])[:5]:
            push({
                "code": s.get("code"),
                "name": s.get("name") or s.get("code"),
                "rule": "pullback_dh",
                "group_key": f"dh_{key.lower()}",
                "group_label": label,
                "rank": 0,
            })
    return out


def collect_lhb(lhb_seats: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(lhb_seats, dict):
        return []
    st = lhb_seats.get("strategy")
    if not isinstance(st, dict):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def push(row: dict[str, Any]) -> None:
        c = bare_code(row.get("code"))
        if not c or c in seen:
            return
        seen.add(c)
        out.append({**row, "code": c})

    for idx, it in enumerate(st.get("picks") or [], 1):
        g_lbl = (
            "★ 彩田合体"
            if it.get("caitian_combo")
            else ("★ 彩田单核" if it.get("track") == "彩田系单核重仓主导" else f"纯买精选 #{idx}")
        )
        push({
            "code": it.get("code"),
            "name": it.get("name") or it.get("code"),
            "rule": "lhb_pick",
            "group_key": "lhb_pick",
            "group_label": g_lbl,
            "caitian_mode": it.get("caitian_mode"),
            "rank": idx,
        })
    for it in (st.get("hold_green") or [])[:12]:
        push({
            "code": it.get("code"),
            "name": it.get("name") or it.get("code"),
            "rule": "lhb_green",
            "group_key": "lhb_green",
            "group_label": "绿灯锁仓",
            "rank": 0,
        })
    if not out:
        for it in (st.get("caution_orange") or [])[:6]:
            push({
                "code": it.get("code"),
                "name": it.get("name") or it.get("code"),
                "rule": "lhb_risk",
                "group_key": "lhb_orange",
                "group_label": "橙灯·彩田清仓" if it.get("caitian_exit") else "橙灯谨慎",
                "rank": 0,
            })
        for it in (st.get("escape_red") or [])[:4]:
            push({
                "code": it.get("code"),
                "name": it.get("name") or it.get("code"),
                "rule": "lhb_risk",
                "group_key": "lhb_red",
                "group_label": "红灯避雷",
                "rank": 0,
            })
    return out


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _load_ledger(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _save_ledger(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in LEDGER_COLS})


def _is_trading_day(day_str: str) -> bool:
    try:
        import exchange_calendars as xcals  # type: ignore

        cal = xcals.get_calendar("XSHG")
        return bool(cal.is_session(day_str))
    except Exception:
        dt = datetime.strptime(day_str, "%Y-%m-%d")
        return dt.weekday() < 5


def _forward_stats(rows: list[dict[str, str]]) -> dict[str, Any]:
    judged = [r for r in rows if r.get("close_pct") not in ("", None) and r.get("status") == "pass"]
    by_scope: dict[str, dict[str, Any]] = {}
    for scope in ("leaders", "lhb"):
        sub = [r for r in judged if r.get("scope") == scope]
        if not sub:
            by_scope[scope] = {"judged": 0, "sealed_up": 0, "mean_close_pct": None}
            continue
        vals = [float(r["close_pct"]) for r in sub]
        sealed = sum(1 for r in sub if r.get("sealed_up") == "1")
        by_scope[scope] = {
            "judged": len(sub),
            "sealed_up": sealed,
            "mean_close_pct": round(sum(vals) / len(vals), 2),
        }
    return by_scope


def run_snapshot(
    previous_dir: Path,
    out_dir: Path,
    *,
    now: datetime | None = None,
    quote_fetcher=fetch_tencent_quotes,
    force: bool = False,
) -> dict[str, Any] | None:
    cur = (now or datetime.now(CN)).astimezone(CN)
    today = cur.strftime("%Y-%m-%d")
    minute = cur.hour * 60 + cur.minute
    if not force and (not _is_trading_day(today) or minute < 565):
        return None

    dr = _read_json(previous_dir / "daily_review_latest.json")
    lhb = _read_json(previous_dir / "lhb_seats_latest.json")
    prev_latest = _read_json(previous_dir / "auction_gate_latest.json")
    ledger_rows = _load_ledger(previous_dir / "auction_gate_ledger.csv")

    leaders_asof = str((dr or {}).get("asof") or "")
    lhb_asof = str((lhb or {}).get("asof") or (lhb or {}).get("trade_date") or "")
    regime = (dr or {}).get("market_regime") or {}
    regime_blocked = bool(regime.get("block_entry"))
    regime_phase = str(regime.get("phase") or "")

    leader_items = collect_leaders(dr) if leaders_asof and leaders_asof < today else []
    lhb_items = collect_lhb(lhb) if lhb_asof and lhb_asof < today else []

    # Also collect today's unfilled ledger codes for >= 15:00 close backfill
    unfilled_today = [r for r in ledger_rows if r.get("trade_date") == today and not r.get("close_pct")]
    all_codes = (
        [x["code"] for x in leader_items]
        + [x["code"] for x in lhb_items]
        + [r["code"] for r in unfilled_today if r.get("code")]
    )
    if not all_codes:
        return None

    quotes = quote_fetcher(all_codes)
    if not quotes:
        return None

    recorded_iso = cur.isoformat(timespec="seconds")
    leaders_eval = []
    for it in leader_items:
        q = quotes.get(to_prefixed(it["code"]))
        ev = evaluate_item(it, q, signal_asof=leaders_asof, regime_blocked=regime_blocked, accel_mode="x2")
        if it["rule"] == "accel":
            ev_win = evaluate_item(it, q, signal_asof=leaders_asof, regime_blocked=regime_blocked, accel_mode="win")
            ev["win_status"] = ev_win["status"]
            ev["win_label"] = ev_win["label"]
        else:
            ev["win_status"] = ev["status"]
            ev["win_label"] = ev["label"]
        leaders_eval.append(ev)

    lhb_eval = [
        evaluate_item(it, quotes.get(to_prefixed(it["code"])), signal_asof=lhb_asof, regime_blocked=regime_blocked)
        for it in lhb_items
    ]

    # Append immutable 09:25 rows for today (only locked live quotes where quote_date == today)
    existing_keys = {
        (r.get("trade_date", ""), r.get("scope", ""), r.get("group_key", ""), r.get("code", ""))
        for r in ledger_rows
    }
    changed = False
    for scope, sig_asof, rows in (("leaders", leaders_asof, leaders_eval), ("lhb", lhb_asof, lhb_eval)):
        for r in rows:
            if r.get("quote_date") != today or r.get("open_pct") is None:
                continue
            key = (today, scope, r["group_key"], r["code"])
            if key in existing_keys:
                continue
            existing_keys.add(key)
            ledger_rows.append({
                "trade_date": today,
                "signal_asof": sig_asof,
                "scope": scope,
                "group_key": r["group_key"],
                "group_label": r["group_label"],
                "rule": r["rule"],
                "code": r["code"],
                "name": r["name"],
                "regime_phase": regime_phase,
                "regime_blocked": "1" if regime_blocked else "0",
                "open": f"{r['open']:.2f}" if r.get("open") is not None else "",
                "prev_close": f"{r['prev_close']:.2f}" if r.get("prev_close") is not None else "",
                "open_pct": f"{r['open_pct']:.2f}",
                "status": r["status"],
                "label": r["label"],
                "win_status": r.get("win_status", r["status"]),
                "win_label": r.get("win_label", r["label"]),
                "recorded_at": recorded_iso,
                "close_price": "",
                "close_pct": "",
                "sealed_up": "",
                "filled_at": "",
            })
            changed = True

    # Backfill close results at >= 15:00
    if minute >= 900:
        for r in ledger_rows:
            if r.get("trade_date") != today or r.get("close_pct"):
                continue
            q = quotes.get(to_prefixed(r.get("code")))
            if not q:
                continue
            dt = parse_quote_dt(str(q.get("time") or ""))
            if not dt or dt[0] != today:
                continue
            px = q.get("price")
            pre = q.get("prev_close")
            if not px or not pre:
                continue
            cpct = round((px / pre - 1.0) * 100.0, 2)
            lim = board_limit_pct(r.get("code", ""), r.get("name", ""))
            r["close_price"] = f"{px:.2f}"
            r["close_pct"] = f"{cpct:.2f}"
            r["sealed_up"] = "1" if cpct >= lim - 0.25 else "0"
            r["filled_at"] = recorded_iso
            changed = True

    # Only publish latest JSON if we captured today's locked quotes OR updated close backfill
    has_today_live = any(r.get("quote_date") == today and r.get("open_pct") is not None for r in leaders_eval + lhb_eval)
    if not has_today_live and not changed:
        return None

    payload: dict[str, Any]
    if has_today_live:
        payload = {
            "schema": "auction_gate.v1",
            "trade_date": today,
            "recorded_at": recorded_iso,
            "source": "tencent",
            "leaders_asof": leaders_asof,
            "lhb_asof": lhb_asof,
            "market_regime": regime,
            "leaders": leaders_eval,
            "lhb": lhb_eval,
            "forward_stats": _forward_stats(ledger_rows),
            "note": "09:25 集合竞价门控留档，严格校验 quote_date > signal_asof；仅作前瞻观察，不构成买入建议。",
        }
    elif prev_latest and prev_latest.get("trade_date") == today:
        payload = {**prev_latest, "forward_stats": _forward_stats(ledger_rows), "filled_at": recorded_iso}
    else:
        return None

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "auction_gate_latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _save_ledger(out_dir / "auction_gate_ledger.csv", ledger_rows)
    return payload


def main() -> None:
    ap = argparse.ArgumentParser(description="Record 09:25 auction gate snapshot for leaders & LHB.")
    ap.add_argument("--previous", type=Path, required=True, help="Published market directory from stock-results")
    ap.add_argument("--out", type=Path, required=True, help="Output directory")
    ap.add_argument("--force", action="store_true", help="Ignore trading-day / 09:25 clock gate")
    args = ap.parse_args()
    res = run_snapshot(args.previous, args.out, force=args.force)
    if res:
        print(
            f"[auction_gate] saved {res['trade_date']}: "
            f"leaders={len(res.get('leaders') or [])}, lhb={len(res.get('lhb') or [])}"
        )
    else:
        print("[auction_gate] skipped (before 09:25, non-trading day, or no newer quotes)")


if __name__ == "__main__":
    main()
