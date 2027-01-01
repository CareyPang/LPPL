"""09:40 早盘 5 分钟分时承接/点火确认门控与每日 48 根分时归档引擎（严格 PIT，不构成买入建议）。

职责：
1. 每个交易日 09:40 后（如 09:41 / 09:51），对前一日盘后已冻结的候选标的：
   - 路线二 `pullback_young`（`LeaderLab` 强势回调早修池）：核验 `09:35`、`09:40` 两根已完成 5 分钟 K 线
     是否满足低点抬高（`low2 > low1`）及双双站回昨收与累计 `VWAP`（`strict5` / `flat` 口径），将 `09:25` 的
     「待09:40确认（禁09:25买）」升级为客观分时核验结果；
   - 首板候选 `first_board_s`（`limit_v2` `S5`）：记录前 10 分钟相对昨收涨幅、相对累计 `VWAP` 强弱、低点抬高
     及「前 10 分钟成交额占昨日全天成交额比例（`am10_amt_share`）」早盘点火强度；
   - 连板精选 `l_r9` 与龙虎榜精选 `lhb_pick`：同步采集早盘承接与全天 48 根 5 分钟 K 线用于前瞻执行对账。
2. 双源零鉴权实时采集（优先新浪 `K5` 含精确股数 `volume` 与元 `amount`；备用腾讯三域名轮换 `m5` 含科创板股/手区分）。
3. 输出 `out/intraday_5m_latest.json`、不可变追加台账 `out/intraday_5m_ledger.csv`，并在 15:05 后将当日全部跟踪标的
   的完整 48 根 5 分钟线归档至 `out/m5_archive/m5_YYYY-MM-DD.csv`，持续沉淀零缺口前瞻分时数据库。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .auction_gate import (
    bare_code,
    board_limit_pct,
    fetch_tencent_quotes,
    parse_quote_dt,
    to_prefixed,
)

CN = ZoneInfo("Asia/Shanghai")
HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://finance.sina.com.cn/",
    "Cache-Control": "no-cache",
}
SINA_K5_URL = (
    "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20kline=/CN_MarketDataService.getKLineData"
    "?symbol={symbol}&scale=5&ma=no&datalen={datalen}"
)
TENCENT_KLINE_HOSTS = (
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
    "https://web.ifzq.gtimg.cn",
)

M5_BAR_COLS = ["date", "code", "time", "open", "high", "low", "close", "volume", "amount", "source"]

LEDGER_5M_COLS = [
    "trade_date",
    "signal_asof",
    "track",
    "group_label",
    "code",
    "name",
    "regime_phase",
    "regime_blocked",
    "prev_close",
    "open",
    "open_pct",
    "low1",
    "low2",
    "c1",
    "c2",
    "vw1",
    "vw2",
    "amt2",
    "am10_ret_pct",
    "am10_vwap_pct",
    "am10_amt_share",
    "rising_low",
    "status_0940",
    "label_0940",
    "fill_0945",
    "recorded_at",
    "close_price",
    "close_pct",
    "sealed_up",
    "filled_at",
]


def parse_sina_k5(text: str, trade_date: str | None = None) -> list[dict[str, Any]]:
    """解析新浪 5 分钟 JSONP 响应，校验 OHLC 与均价 `amount / volume` 物理边界。"""
    s = str(text or "")
    start = s.find("[")
    end = s.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        arr = json.loads(s[start : end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(arr, list):
        return []

    rows: list[dict[str, Any]] = []
    seen_dt: set[str] = set()
    for rec in arr:
        if not isinstance(rec, dict):
            continue
        day_str = str(rec.get("day") or "").strip()
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})(?::\d{2})?$", day_str)
        if not m:
            continue
        d_part, hm_part = m.group(1), m.group(2)
        if trade_date and d_part != trade_date:
            continue
        key = f"{d_part} {hm_part}"
        if key in seen_dt:
            continue
        try:
            op = float(rec["open"])
            hi = float(rec["high"])
            lo = float(rec["low"])
            cl = float(rec["close"])
            vol = float(rec["volume"])
            amt = float(rec["amount"])
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (op, hi, lo, cl, vol, amt)):
            continue
        if cl <= 0 or lo <= 0 or hi < lo or op < lo - 1e-4 or op > hi + 1e-4:
            continue
        if vol > 0 and amt > 0:
            vw = amt / vol
            if not (lo - 0.05 <= vw <= hi + 0.05):
                continue
        seen_dt.add(key)
        rows.append(
            {
                "date": d_part,
                "time": hm_part,
                "open": round(op, 4),
                "high": round(hi, 4),
                "low": round(lo, 4),
                "close": round(cl, 4),
                "volume": round(vol, 2),
                "amount": round(amt, 2),
                "source": "sina",
            }
        )
    rows.sort(key=lambda r: (r["date"], r["time"]))
    return rows


def parse_tencent_m5(payload: dict[str, Any], symbol: str, trade_date: str | None = None) -> list[dict[str, Any]]:
    """解析腾讯 `mkline` 5 分钟响应（注意：688/689 科创板 volume 为股，其余板块为手 ×100；成交额按典型价近似）。"""
    if not isinstance(payload, dict):
        return []
    node = (payload.get("data") or {}).get(symbol)
    if not isinstance(node, dict) or not isinstance(node.get("m5"), list):
        return []
    c6 = bare_code(symbol)
    lot_mult = 1.0 if c6.startswith(("688", "689")) else 100.0
    rows: list[dict[str, Any]] = []
    seen_dt: set[str] = set()
    for item in node["m5"]:
        if not isinstance(item, list) or len(item) < 6:
            continue
        stamp = str(item[0] or "").strip()
        if not re.fullmatch(r"\d{12}", stamp):
            continue
        d_part = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
        hm_part = f"{stamp[8:10]}:{stamp[10:12]}"
        if trade_date and d_part != trade_date:
            continue
        key = f"{d_part} {hm_part}"
        if key in seen_dt:
            continue
        try:
            op = float(item[1])
            cl = float(item[2])
            hi = float(item[3])
            lo = float(item[4])
            vol_raw = float(item[5])
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (op, hi, lo, cl, vol_raw)) or cl <= 0 or lo <= 0 or hi < lo:
            continue
        vol_shares = vol_raw * lot_mult
        typ_px = (op + hi + lo + cl) / 4.0
        amt_est = vol_shares * typ_px
        seen_dt.add(key)
        rows.append(
            {
                "date": d_part,
                "time": hm_part,
                "open": round(op, 4),
                "high": round(hi, 4),
                "low": round(lo, 4),
                "close": round(cl, 4),
                "volume": round(vol_shares, 2),
                "amount": round(amt_est, 2),
                "source": "tencent_est",
            }
        )
    rows.sort(key=lambda r: (r["date"], r["time"]))
    return rows


def fetch_live_5m_bars(code: str, trade_date: str, datalen: int = 96, timeout: int = 6) -> list[dict[str, Any]]:
    """优先从新浪拉取指定交易日 5 分钟线（含精确成交额），失败时自动降级至腾讯三域名轮换。"""
    sym = to_prefixed(code)
    if not sym or sym.startswith("bj"):
        return []
    try:
        resp = requests.get(SINA_K5_URL.format(symbol=sym, datalen=datalen), headers=HEADERS, timeout=timeout)
        if resp.status_code == 200:
            parsed = parse_sina_k5(resp.text, trade_date=trade_date)
            if parsed:
                return parsed
    except requests.RequestException:
        pass

    for host in TENCENT_KLINE_HOSTS:
        try:
            resp = requests.get(
                f"{host}/appstock/app/kline/mkline",
                params={"param": f"{sym},m5,,{min(320, max(48, datalen))}"},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
                timeout=timeout,
            )
            if resp.status_code == 200 and resp.text.strip():
                parsed = parse_tencent_m5(resp.json(), sym, trade_date=trade_date)
                if parsed:
                    return parsed
        except (requests.RequestException, ValueError):
            continue
    return []


def summarize_day_5m_bars(bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """从单股单日已结束的 5 分钟 K 线列表提取严格因果的 09:40 确认特征与 09:50 开盘成交代理价。"""
    if not bars:
        return None
    by_hm = {str(b.get("time") or ""): b for b in bars if isinstance(b, dict)}
    b1 = by_hm.get("09:35")
    b2 = by_hm.get("09:40")
    if not b1 or not b2:
        return None
    v1, a1 = float(b1.get("volume") or 0.0), float(b1.get("amount") or 0.0)
    v2, a2 = float(b2.get("volume") or 0.0), float(b2.get("amount") or 0.0)
    if v1 <= 0 or a1 <= 0 or v2 <= 0 or a2 <= 0:
        return None

    low1, c1 = float(b1["low"]), float(b1["close"])
    low2, c2 = float(b2["low"]), float(b2["close"])
    vw1 = a1 / v1
    vol2_cum = v1 + v2
    amt2_cum = a1 + a2
    vw2 = amt2_cum / vol2_cum

    b4 = by_hm.get("09:50")
    fill_0945 = round(float(b4["open"]), 4) if (b4 and float(b4.get("open") or 0.0) > 0) else None
    b48 = by_hm.get("15:00")
    close_1500 = round(float(b48["close"]), 4) if (b48 and float(b48.get("close") or 0.0) > 0) else None

    return {
        "n_bars": len(bars),
        "source": str(b2.get("source") or "sina"),
        "open": round(float(b1["open"]), 4),
        "low1": round(low1, 4),
        "low2": round(low2, 4),
        "c1": round(c1, 4),
        "c2": round(c2, 4),
        "vw1": round(vw1, 4),
        "vw2": round(vw2, 4),
        "amt1": round(a1, 2),
        "amt2": round(amt2_cum, 2),
        "rising_low": bool(low2 > low1),
        "fill_0945": fill_0945,
        "close_1500": close_1500,
    }


def evaluate_0940_candidate(
    item: dict[str, Any],
    m5_summary: dict[str, Any] | None,
    *,
    prev_close: float | None,
    prev_amount: float | None = None,
    regime_blocked: bool = False,
    young_mode: str = "strict5",
    s_vol_share_min: float = 0.18,
) -> dict[str, Any]:
    """对单只候选标的在 09:40 两根 5 分钟线收完后做出严格无前视的分时门控判读。"""
    code = bare_code(item.get("code"))
    name = str(item.get("name") or code)
    track = str(item.get("track") or "other")
    limit_pct = board_limit_pct(code, name)
    base: dict[str, Any] = {
        "code": code,
        "name": name,
        "track": track,
        "group_label": str(item.get("group_label") or track),
        "rank": int(item.get("rank") or 0),
        "prev_close": round(float(prev_close), 4) if (prev_close and prev_close > 0) else None,
        "open": None,
        "open_pct": None,
        "low1": None,
        "low2": None,
        "c1": None,
        "c2": None,
        "vw1": None,
        "vw2": None,
        "amt2": None,
        "am10_ret_pct": None,
        "am10_vwap_pct": None,
        "am10_amt_share": None,
        "rising_low": None,
        "fill_0945": None,
        "status_0940": "waiting_0940",
        "label_0940": "待 09:40 两根 5m 收线",
        "detail_0940": "需等 09:35 与 09:40 两根 5 分钟 K 线完整收线后再核验 VWAP 承接",
    }
    if not m5_summary or not prev_close or prev_close <= 0:
        return base

    op = float(m5_summary["open"])
    low1 = float(m5_summary["low1"])
    low2 = float(m5_summary["low2"])
    c1 = float(m5_summary["c1"])
    c2 = float(m5_summary["c2"])
    vw1 = float(m5_summary["vw1"])
    vw2 = float(m5_summary["vw2"])
    amt2 = float(m5_summary["amt2"])
    rising = bool(m5_summary["rising_low"])

    open_pct = round((op / prev_close - 1.0) * 100.0, 2)
    am10_ret_pct = round((c2 / prev_close - 1.0) * 100.0, 2)
    am10_vwap_pct = round((c2 / vw2 - 1.0) * 100.0, 2) if vw2 > 0 else None
    amt_share = round(amt2 / float(prev_amount), 4) if (prev_amount and prev_amount > 0) else None

    base.update(
        open=op,
        open_pct=open_pct,
        low1=low1,
        low2=low2,
        c1=c1,
        c2=c2,
        vw1=vw1,
        vw2=vw2,
        amt2=amt2,
        am10_ret_pct=am10_ret_pct,
        am10_vwap_pct=am10_vwap_pct,
        am10_amt_share=amt_share,
        rising_low=rising,
        fill_0945=m5_summary.get("fill_0945"),
        source=m5_summary.get("source"),
    )

    if am10_ret_pct >= limit_pct - 0.25:
        base.update(
            status_0940="sealed_0940",
            label_0940="09:40 已封涨停",
            detail_0940="09:40 已封板，禁止排板追高接盘",
        )
        return base

    status = "reject_0940"
    label = "09:40 未达标"
    detail = ""

    if track == "pullback_young":
        strict_ok = (
            -4.5 <= open_pct < 0.0
            and low1 < prev_close
            and rising
            and c1 > max(prev_close, vw1) + 1e-4
            and c2 > max(prev_close, vw2) + 1e-4
        )
        flat_ok = (
            -4.0 <= open_pct <= 1.5
            and rising
            and c2 >= max(prev_close, vw2)
        )
        if strict_ok:
            status = "watch_0940"
            label = "09:40 站回VWAP观察（strict5）"
            detail = (
                "满足低开下探+低点抬高+双站回昨收与VWAP；注：单股5m无V1同伴脉冲在2025–2026 PF 1.83，"
                "但2021–2024缩量期 PF 0.77–0.91未过全周期检验，仅作前瞻观察（非买卖建议）"
            )
        elif flat_ok and young_mode in ("flat", "broad"):
            status = "watch_0940"
            label = "09:40 站回VWAP观察（flat）"
            detail = "满足[-4%,+1.5%]+低点抬高+09:40站回昨收与VWAP（2021–2024缩量期未过检验，仅作前瞻观察）"
        elif flat_ok:
            status = "watch_0940"
            label = "09:40 弱承接（仅二根站回）"
            detail = "09:40 收回昨收与 VWAP 且低点抬高，但未满足首根站回或严格低开（仅作前瞻观察）"
        else:
            reasons = []
            if not (-4.5 <= open_pct <= 1.5):
                reasons.append(f"开盘 {open_pct:+.2f}% 越出早修窗")
            if not rising:
                reasons.append("第二根低点未抬高")
            if c2 <= vw2:
                reasons.append("09:40 受制于 VWAP 下方")
            if c2 < prev_close:
                reasons.append("09:40 未收复昨收")
            status = "reject_0940"
            label = "09:40 分时转弱淘汰"
            detail = "；".join(reasons) or "未通过 09:40 分时承接核验"
    elif track == "first_board_s":
        vol_ok = amt_share is not None and amt_share >= s_vol_share_min
        vwap_ok = rising and c1 >= vw1 and c2 > vw2 * 1.001 and c2 > op * 1.01 and 2.0 <= am10_ret_pct <= 7.0
        if vwap_ok and vol_ok:
            status = "watch_0940"
            label = f"09:40 放量点火观察（10m量{amt_share * 100:.0f}%）"
            detail = (
                "满足低点抬高+双站VWAP+前10分钟爆量点火；注：2025–2026放量期胜率55.0%/PF 1.89，"
                "但2021–2024缩量期PF 0.60–1.09存在跨周期分歧，定级前瞻观察（非买卖建议）"
            )
        elif vwap_ok:
            status = "watch_0940"
            label = "09:40 站稳VWAP观察（量能一般）"
            detail = (
                "分时站上VWAP且低点抬高（2025–2026 PF 1.89，2021–2024 PF 0.74–1.09跨周期分歧，仅作前瞻观察）"
            )
        else:
            status = "reject_0940"
            label = "09:40 无点火特征"
            detail = "平开走弱、跌破 VWAP 或涨幅偏离点火观察窗"
    else:
        if c2 >= vw2 and am10_ret_pct > 0:
            status = "watch_0940"
            label = "09:40 红盘守 VWAP"
            detail = "早盘前 10 分钟站于分时均价线上方（仅作盘中承接记录）"
        else:
            status = "reject_0940"
            label = "09:40 跌破 VWAP 承压"
            detail = "早盘前 10 分钟落于分时均价线下方，警惕冲高回落"

    if regime_blocked and status in ("pass_0940", "watch_0940"):
        status = "blocked_0940"
        label = "退潮停手（禁开）"
        detail = "G1 退潮硬停手已触发，分时仅作留档观测"

    base.update(status_0940=status, label_0940=label, detail_0940=detail)
    return base


def collect_5m_targets(daily_review: dict[str, Any] | None, lhb_seats: dict[str, Any] | None) -> list[dict[str, Any]]:
    """收集当日需做 09:40 分时确认与收盘 48 根 5m 归档的核心候选池。"""
    targets: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def push(track: str, row: dict[str, Any]) -> None:
        c = bare_code(row.get("code"))
        if not c or (track, c) in seen:
            return
        seen.add((track, c))
        targets.append({**row, "code": c, "track": track})

    if isinstance(daily_review, dict):
        asof_dr = str(daily_review.get("asof") or "")
        pb = daily_review.get("pullback_watch") or {}
        for idx, p in enumerate(((pb.get("leaderlab_young") or {}).get("picks") or []), 1):
            amt_yi = p.get("amount_yi")
            prev_amt = float(amt_yi) * 1e8 if isinstance(amt_yi, int | float) and amt_yi > 0 else None
            push(
                "pullback_young",
                {
                    "code": p.get("code"),
                    "name": p.get("name") or p.get("code"),
                    "group_label": f"路线二·回调早修 #{idx}",
                    "rank": idx,
                    "signal_asof": asof_dr,
                    "prev_amount": prev_amt,
                },
            )
        for r in daily_review.get("rules") or []:
            if isinstance(r, dict) and r.get("key") == "S5":
                for idx, p in enumerate(r.get("picks") or [], 1):
                    amt_raw = p.get("amount") or p.get("amt")
                    prev_amt = float(amt_raw) if isinstance(amt_raw, int | float) and amt_raw > 0 else None
                    push(
                        "first_board_s",
                        {
                            "code": p.get("code"),
                            "name": p.get("name") or p.get("code"),
                            "group_label": f"首板候选·S5 #{idx}",
                            "rank": idx,
                            "signal_asof": asof_dr,
                            "prev_amount": prev_amt,
                        },
                    )
        r7_obj = daily_review.get("l_r7") or {}
        r7 = r7_obj.get("clean_picks") if isinstance(r7_obj.get("clean_picks"), list) else (r7_obj.get("picks") or [])
        for idx, p in enumerate(r7, 1):
            push(
                "accel_lr9",
                {
                    "code": p.get("code"),
                    "name": p.get("name") or p.get("code"),
                    "group_label": f"路线一·L-R9 #{idx}",
                    "rank": idx,
                    "signal_asof": asof_dr,
                    "prev_amount": None,
                },
            )

    if isinstance(lhb_seats, dict) and isinstance(lhb_seats.get("strategy"), dict):
        asof_lhb = str(lhb_seats.get("asof") or lhb_seats.get("trade_date") or "")
        for idx, it in enumerate(lhb_seats["strategy"].get("picks") or [], 1):
            push(
                "lhb_pick",
                {
                    "code": it.get("code"),
                    "name": it.get("name") or it.get("code"),
                    "group_label": f"龙虎榜精选 #{idx}",
                    "rank": idx,
                    "signal_asof": asof_lhb,
                    "prev_amount": None,
                },
            )
    return targets


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _load_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _save_csv(path: Path, cols: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: "" if r.get(k) is None else r.get(k, "") for k in cols})


def run_0940_snapshot(
    previous_dir: Path,
    out_dir: Path,
    *,
    now: datetime | None = None,
    quote_fetcher=fetch_tencent_quotes,
    bar_fetcher=fetch_live_5m_bars,
    force: bool = False,
) -> dict[str, Any] | None:
    """在 >= 09:40 采集并判定早盘 5 分钟门控；在 >= 15:05 回填收盘并归档完整 48 根 5 分钟线。"""
    cur = (now or datetime.now(CN)).astimezone(CN)
    today = cur.strftime("%Y-%m-%d")
    minute = cur.hour * 60 + cur.minute
    if not force and (cur.weekday() >= 5 or minute < 580):  # 09:40 = 580
        return None

    dr = _read_json(previous_dir / "daily_review_latest.json")
    lhb = _read_json(previous_dir / "lhb_seats_latest.json")
    ledger_rows = _load_csv(previous_dir / "intraday_5m_ledger.csv")

    regime = (dr or {}).get("market_regime") or {}
    regime_blocked = bool(regime.get("block_entry"))
    regime_phase = str(regime.get("phase") or "")

    raw_targets = collect_5m_targets(dr, lhb)
    targets = [t for t in raw_targets if t.get("signal_asof") and str(t["signal_asof"]) < today]
    unfilled_today = [r for r in ledger_rows if r.get("trade_date") == today and not r.get("close_pct")]

    all_codes = sorted({*(t["code"] for t in targets), *(r["code"] for r in unfilled_today if r.get("code"))})
    if not all_codes:
        return None

    quotes = quote_fetcher(all_codes)
    if not quotes:
        return None

    bars_by_code: dict[str, list[dict[str, Any]]] = {}
    summaries_by_code: dict[str, dict[str, Any] | None] = {}
    for code in all_codes:
        q = quotes.get(to_prefixed(code))
        dt = parse_quote_dt(str((q or {}).get("time") or ""))
        if not dt or dt[0] != today:
            continue
        b_list = bar_fetcher(code, today)
        if b_list:
            bars_by_code[code] = b_list
            summaries_by_code[code] = summarize_day_5m_bars(b_list)

    recorded_iso = cur.isoformat(timespec="seconds")
    evaluated: list[dict[str, Any]] = []
    for t in targets:
        code = t["code"]
        q = quotes.get(to_prefixed(code)) or {}
        dt = parse_quote_dt(str(q.get("time") or ""))
        prev_px = q.get("prev_close") if (dt and dt[0] == today) else None
        ev = evaluate_0940_candidate(
            t,
            summaries_by_code.get(code),
            prev_close=prev_px,
            prev_amount=t.get("prev_amount"),
            regime_blocked=regime_blocked,
        )
        ev["signal_asof"] = t["signal_asof"]
        evaluated.append(ev)

    existing_keys = {
        (r.get("trade_date", ""), r.get("track", ""), r.get("code", ""))
        for r in ledger_rows
    }
    changed = False
    for ev in evaluated:
        if ev["status_0940"] == "waiting_0940" or ev.get("open_pct") is None:
            continue
        key = (today, ev["track"], ev["code"])
        if key not in existing_keys:
            existing_keys.add(key)
            ledger_rows.append(
                {
                    "trade_date": today,
                    "signal_asof": ev["signal_asof"],
                    "track": ev["track"],
                    "group_label": ev["group_label"],
                    "code": ev["code"],
                    "name": ev["name"],
                    "regime_phase": regime_phase,
                    "regime_blocked": "1" if regime_blocked else "0",
                    "prev_close": f"{ev['prev_close']:.2f}" if ev.get("prev_close") else "",
                    "open": f"{ev['open']:.2f}" if ev.get("open") else "",
                    "open_pct": f"{ev['open_pct']:.2f}",
                    "low1": f"{ev['low1']:.3f}" if ev.get("low1") else "",
                    "low2": f"{ev['low2']:.3f}" if ev.get("low2") else "",
                    "c1": f"{ev['c1']:.3f}" if ev.get("c1") else "",
                    "c2": f"{ev['c2']:.3f}" if ev.get("c2") else "",
                    "vw1": f"{ev['vw1']:.4f}" if ev.get("vw1") else "",
                    "vw2": f"{ev['vw2']:.4f}" if ev.get("vw2") else "",
                    "amt2": f"{ev['amt2']:.0f}" if ev.get("amt2") else "",
                    "am10_ret_pct": f"{ev['am10_ret_pct']:.2f}" if ev.get("am10_ret_pct") is not None else "",
                    "am10_vwap_pct": f"{ev['am10_vwap_pct']:.2f}" if ev.get("am10_vwap_pct") is not None else "",
                    "am10_amt_share": f"{ev['am10_amt_share']:.4f}" if ev.get("am10_amt_share") is not None else "",
                    "rising_low": "1" if ev.get("rising_low") else "0",
                    "status_0940": ev["status_0940"],
                    "label_0940": ev["label_0940"],
                    "fill_0945": f"{ev['fill_0945']:.2f}" if ev.get("fill_0945") else "",
                    "recorded_at": recorded_iso,
                    "close_price": "",
                    "close_pct": "",
                    "sealed_up": "",
                    "filled_at": "",
                }
            )
            changed = True

    # Backfill fill_0945 (once >= 09:50) and 15:00 close / full-day 48-bar archive (once >= 15:05)
    for r in ledger_rows:
        if r.get("trade_date") != today:
            continue
        c = bare_code(r.get("code"))
        s_m5 = summaries_by_code.get(c)
        if not r.get("fill_0945") and s_m5 and s_m5.get("fill_0945"):
            r["fill_0945"] = f"{s_m5['fill_0945']:.2f}"
            changed = True
        if minute >= 905 and not r.get("close_pct"):
            q = quotes.get(to_prefixed(c)) or {}
            dt = parse_quote_dt(str(q.get("time") or ""))
            px = q.get("price")
            pre = q.get("prev_close")
            if dt and dt[0] == today and px and pre:
                cpct = round((px / pre - 1.0) * 100.0, 2)
                lim = board_limit_pct(c, r.get("name", ""))
                r["close_price"] = f"{px:.2f}"
                r["close_pct"] = f"{cpct:.2f}"
                r["sealed_up"] = "1" if cpct >= lim - 0.25 else "0"
                r["filled_at"] = recorded_iso
                changed = True

    has_live_0940 = any(ev["status_0940"] != "waiting_0940" for ev in evaluated)
    if not has_live_0940 and not changed:
        return None

    out_dir.mkdir(parents=True, exist_ok=True)
    if minute >= 905 and bars_by_code:
        archive_rows: list[dict[str, Any]] = []
        for code in sorted(bars_by_code):
            for b in bars_by_code[code]:
                archive_rows.append({**b, "code": code})
        if archive_rows:
            _save_csv(out_dir / "m5_archive" / f"m5_{today}.csv", M5_BAR_COLS, archive_rows)

    payload = {
        "schema": "intraday_5m_gate.v1",
        "trade_date": today,
        "recorded_at": recorded_iso,
        "market_regime": regime,
        "items": evaluated,
        "archived_stocks": len(bars_by_code) if minute >= 905 else 0,
        "note": "09:40 两根已完成 5 分钟 K 线承接/点火门控与每日分时归档；仅作前瞻观察，不构成买入建议。",
    }
    (out_dir / "intraday_5m_latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _save_csv(out_dir / "intraday_5m_ledger.csv", LEDGER_5M_COLS, ledger_rows)
    return payload


def main() -> None:
    ap = argparse.ArgumentParser(description="Record 09:40 5-minute intraday confirmation gate and daily m5 archive.")
    ap.add_argument("--previous", type=Path, required=True, help="Published market directory from stock-results")
    ap.add_argument("--out", type=Path, required=True, help="Output directory")
    ap.add_argument("--force", action="store_true", help="Ignore weekday / 09:40 clock gate")
    args = ap.parse_args()
    res = run_0940_snapshot(args.previous, args.out, force=args.force)
    if res:
        print(
            f"[intraday_5m_gate] saved {res['trade_date']}: "
            f"items={len(res.get('items') or [])}, archived_stocks={res.get('archived_stocks', 0)}"
        )
    else:
        print("[intraday_5m_gate] skipped (before 09:40, weekend, or no newer 5m bars)")


if __name__ == "__main__":
    main()
