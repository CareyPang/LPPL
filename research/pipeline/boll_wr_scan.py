"""每日盘后「布林威廉 V2」全市场扫描管线（输出 market/boll_wr_scan_latest.json）。

数据源遵循全局 `a-stock-data` 技能规范：
1. 腾讯批量行情快照 (`qt.gtimg.cn`) 过滤 ST、停牌与低流动性标的，并读取实时市值与 PE(TTM)；
2. 腾讯新版前复权日 K (`newfqkline/get`, qfq) 并发拉取近 140 根日线（最新收盘价与实盘交易价 100% 一致）；
3. 复用 `research.strategy.boll_wr_v2` 计算无未来函数指标与三组榜单：
   - ``b_selected``：今日正式触发 B背（R8a 破下轨+底背离+WRMA拐头）；
   - ``b_near``：准 B背 盯盘池（7/8 达标或 6/8 贴近下轨，按距下轨距离排序）；
   - ``t1_leaders``：大市值龙头今日触发 T1 突破（硬卡总市值≥300亿或20日均额≥10亿且非亏损）。

仅作研究筛选与复盘观察，不构成任何投资建议或买卖指令。
"""
from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

from research.strategy.boll_wr_v2 import (
    HTTP_HEADERS,
    TENCENT_HOSTS,
    compute_indicators,
    generate_entry_signals,
)

SCHEMA = "boll_wr_scan.v1"
DEFAULT_MAX_STOCKS = 600
DEFAULT_TOP_PER_BUCKET = 30
CN_TZ = timezone(timedelta(hours=8))


def _finite(v: object) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _round_or_none(v: object, digits: int = 2) -> float | None:
    x = _finite(v)
    return round(x, digits) if x is not None else None


def _symbol_for_code(code: str) -> str | None:
    c = str(code or "").strip()
    if len(c) != 6 or not c.isdigit():
        return None
    if c.startswith(("60", "68")):
        return f"sh{c}"
    if c.startswith(("00", "30")):
        return f"sz{c}"
    return None  # 腾讯日K不覆盖北交所


def evaluate_candidate(
    code: str,
    name: str,
    df: pd.DataFrame,
    meta: dict | None = None,
) -> dict | None:
    """对单只股票最新交易日进行 R8a / 准B背 / T1 实时体检（纯函数，便于离线单测）。"""
    if df is None or len(df) < 65:
        return None
    ind = compute_indicators(df)
    i = len(ind) - 1
    c = _finite(ind["close"].iloc[i])
    o = _finite(ind["open"].iloc[i])
    lower = _finite(ind["lower"].iloc[i])
    mid = _finite(ind["mid"].iloc[i])
    upper = _finite(ind["upper"].iloc[i])
    bollb = _finite(ind["bollb"].iloc[i])
    wrma = _finite(ind["wrma"].iloc[i])
    prev_wrma = _finite(ind["wrma"].iloc[i - 1])
    md = _finite(ind["md"].iloc[i])
    prev_md = _finite(ind["md"].iloc[i - 1])
    atr14 = _finite(ind["atr14"].iloc[i])
    ma60 = _finite(ind["ma60"].iloc[i])
    if c is None or o is None or lower is None or bollb is None or wrma is None or prev_wrma is None:
        return None

    sig_r8a = bool(generate_entry_signals(ind, "r8a")[i])
    sig_t1 = bool(generate_entry_signals(ind, "t1")[i])
    rec_po8 = bool(ind["po"].iloc[max(0, i - 7) : i + 1].any())
    low_prev = _finite(ind["close"].shift(5).rolling(25, min_periods=15).min().iloc[i])
    min_c5 = _finite(ind["close"].rolling(5, min_periods=3).min().iloc[i])
    near_low = bool(low_prev is not None and min_c5 is not None and min_c5 <= low_prev * 1.01)
    div_bull = bool(ind["div_bull"].iloc[i])

    checks = [
        ("近8日破下轨", rec_po8),
        ("30日低位区", near_low),
        ("底背离成立", div_bull),
        ("昨WRMA>0.72", prev_wrma > 0.72),
        ("WRMA拐头向下", wrma < prev_wrma),
        ("MD柱体改善", md is not None and prev_md is not None and md > prev_md),
        ("站回下轨低位带", c > lower and bollb < 0.45),
        ("收阳确认", c > o),
    ]
    met_count = sum(1 for _, ok in checks if ok)
    missing = [label for label, ok in checks if not ok]
    dist_lower = (lower / c - 1.0) if c > 0 else None

    m = meta or {}
    # 若传入的 K 线为后复权 (HFQ) 而快照携带真实交易价，按比例折算所有展示价位至当前前复权实盘价（比例指标 BOLLB/WRMA/信号严格不变）
    snap_price = _finite(m.get("price"))
    px_scale = 1.0
    if snap_price is not None and snap_price > 0 and c > 0 and abs(c / snap_price - 1.0) > 0.12:
        px_scale = snap_price / c

    market_cap_yi = _finite(m.get("market_cap_yi"))
    pe_ttm = _finite(m.get("pe_ttm"))
    pct = _finite(m.get("pct"))
    if pct is None and i >= 1 and ind["close"].iloc[i - 1] > 0:
        pct = (c / float(ind["close"].iloc[i - 1]) - 1.0) * 100.0
    avg_amt_yi = _finite(m.get("amount_yi"))
    vol_ma20 = _finite(ind["vol_ma20"].iloc[i])
    if avg_amt_yi is None and vol_ma20 is not None and vol_ma20 > 0:
        avg_amt_yi = (vol_ma20 * 100.0 * c * px_scale) / 1e8

    loss_making = pe_ttm is not None and pe_ttm < 0
    atr_pct = (atr14 / c) if (atr14 is not None and c > 0) else None
    dist_ma60 = (c / ma60 - 1.0) if (ma60 is not None and ma60 > 0) else None
    deep_oversold = bool(dist_ma60 is not None and dist_ma60 <= -0.12)
    oversold_score = (
        (-min(0.0, max(-0.40, dist_ma60 if dist_ma60 is not None else 0.0))) * 2.0
        + wrma
        + min(0.09, max(0.02, atr_pct if atr_pct is not None else 0.04)) * 8.0
    )
    large_cap = (
        market_cap_yi >= 300.0
        if market_cap_yi is not None
        else (avg_amt_yi is not None and avg_amt_yi >= 10.0)
    )
    if loss_making or (atr_pct is not None and atr_pct >= 0.055):
        tier = "C"
    elif large_cap:
        tier = "A"
    else:
        tier = "B"

    t1_allowed = tier == "A" and not loss_making
    risk_tags = []
    if loss_making:
        risk_tags.append("亏损股(PE<0)")
    if deep_oversold:
        risk_tags.append("深跌超卖(MA60下>12%)")
    if atr_pct is not None and atr_pct >= 0.055:
        risk_tags.append("高波动")
    if tier == "A":
        risk_tags.append("大市值龙头")
    elif tier == "B":
        risk_tags.append("中小盘")

    c_disp = c * px_scale
    lower_disp = lower * px_scale
    mid_disp = mid * px_scale if mid is not None else None
    upper_disp = upper * px_scale if upper is not None else None
    ma60_disp = ma60 * px_scale if ma60 is not None else None
    atr14_disp = atr14 * px_scale if atr14 is not None else None

    return {
        "code": str(code),
        "name": str(name or code),
        "asof": str(ind["date"].iloc[i])[:10],
        "close": _round_or_none(c_disp, 2),
        "pct": _round_or_none(pct, 2),
        "market_cap_yi": _round_or_none(market_cap_yi, 1),
        "pe_ttm": _round_or_none(pe_ttm, 1),
        "amount_yi": _round_or_none(avg_amt_yi, 2),
        "bollb": _round_or_none(bollb, 2),
        "wrma": _round_or_none(wrma, 2),
        "md": _round_or_none(md, 3),
        "lower": _round_or_none(lower_disp, 2),
        "mid": _round_or_none(mid_disp, 2),
        "upper": _round_or_none(upper_disp, 2),
        "ma60": _round_or_none(ma60_disp, 2),
        "atr14": _round_or_none(atr14_disp, 2),
        "init_stop_25": _round_or_none(max(0.0, c_disp - 2.5 * atr14_disp), 2) if atr14_disp is not None else None,
        "dist_lower_pct": _round_or_none(dist_lower * 100.0, 2) if dist_lower is not None else None,
        "dist_ma60_pct": _round_or_none(dist_ma60 * 100.0, 2) if dist_ma60 is not None else None,
        "deep_oversold": deep_oversold,
        "oversold_score": _round_or_none(oversold_score, 4),
        "met_count": met_count,
        "missing": missing,
        "tier": tier,
        "risk_tags": risk_tags,
        "loss_making": loss_making,
        "sig_r8a": sig_r8a,
        "sig_t1": bool(sig_t1 and t1_allowed),
    }


def scan_universe(
    records: list[dict],
    bars_by_code: dict[str, pd.DataFrame],
    top_n: int = DEFAULT_TOP_PER_BUCKET,
) -> dict:
    """对一批股票日线执行统一扫描并按 3 组榜单排序打包。"""
    b_selected: list[dict] = []
    b_near: list[dict] = []
    t1_leaders: list[dict] = []
    asof_dates: list[str] = []
    evaluated = 0

    for rec in records:
        code = str(rec.get("code") or "").strip()
        df = bars_by_code.get(code)
        if df is None or df.empty:
            continue
        item = evaluate_candidate(code, str(rec.get("name") or code), df, meta=rec)
        if item is None:
            continue
        evaluated += 1
        asof_dates.append(item["asof"])
        if item["sig_r8a"]:
            b_selected.append(item)
        elif item["met_count"] >= 7 or (
            item["met_count"] == 6
            and "底背离成立" not in item["missing"]
            and item["dist_lower_pct"] is not None
            and item["dist_lower_pct"] >= -3.5
        ):
            b_near.append(item)
        if item["sig_t1"]:
            t1_leaders.append(item)

    # 1,829 股零幸存者十年回测纠偏：暖市大成交低波破下轨多属独立走弱(Train PF 0.76)；
    # 改为非亏损股优先 + 深跌高弹性优先(低于MA60>=12% & oversold_score，三段单笔 PF 1.26/1.43/1.20)
    b_selected.sort(
        key=lambda x: (
            1 if x["loss_making"] else 0,
            0 if x.get("deep_oversold") else 1,
            -(x.get("oversold_score") or 0.0),
            -(x["amount_yi"] or 0.0),
        )
    )
    b_near.sort(
        key=lambda x: (
            -x["met_count"],
            1 if x["loss_making"] else 0,
            abs(x["dist_lower_pct"] if x["dist_lower_pct"] is not None else 99.0),
            -(x["market_cap_yi"] or 0.0),
        )
    )
    t1_leaders.sort(
        key=lambda x: (-(x["market_cap_yi"] or 0.0), -(x["amount_yi"] or 0.0))
    )

    latest_asof = max(asof_dates) if asof_dates else None
    return {
        "schema": SCHEMA,
        "asof": latest_asof,
        "generated_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        "source": "tencent_qt + tencent_newfqkline_qfq (a-stock-data)",
        "universe_scanned": evaluated,
        "counts": {
            "b_selected": len(b_selected),
            "b_near": len(b_near),
            "t1_leaders": len(t1_leaders),
        },
        "b_selected": b_selected[:top_n],
        "b_near": b_near[:top_n],
        "t1_leaders": t1_leaders[:top_n],
        "zero_survivorship_audit": {
            "universe_n": 1829,
            "r8a_panic_pf": [1.26, 1.43, 1.20],
            "t1_val_pf": 0.33,
            "t1_holdout_pf": 1.61,
            "verdict": (
                "零幸存者全样本核验(1,829股·2017–2026)：B背(R8a)已纠偏为深跌超卖弹性优先排序，单笔仅在市场系统性恐慌+"
                "低于MA60超12%时具温和正期望(三段 PF 1.26/1.43/1.20，多槽组合回撤-37%未达独立策略门槛)；"
                "T1突破在2023–2024震荡市验证未通过(PF 0.33)，仅作趋势行情辅助体检雷达，不作独立机械买点。"
            ),
        },
        "note": (
            "按布林威廉 V2（R8a 深跌超卖底背离优先 / 准 B背 盯盘 / 大市值龙头 T1 趋势观察）盘后自动筛选，"
            "全部价位采用前复权（QFQ，与当前实盘价一致），已过滤 ST 与停牌股；零幸存者全样本检验显示单策略组合回撤偏大且 T1 震荡市未通过，仅作辅助体检雷达，不构成投资建议。"
        ),
    }


def _load_stock_list(path: Path | None) -> list[tuple[str, str]]:
    if path is None or not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("rows") if isinstance(raw, dict) else raw
    out: list[tuple[str, str]] = []
    for row in rows or []:
        if isinstance(row, list) and len(row) >= 2:
            code, name = str(row[0]).strip(), str(row[1]).strip()
        elif isinstance(row, dict):
            code, name = str(row.get("code") or "").strip(), str(row.get("name") or "").strip()
        else:
            continue
        if _symbol_for_code(code) and "ST" not in name.upper() and "退" not in name:
            out.append((code, name))
    return out


def _fetch_tencent_snapshot(codes: list[tuple[str, str]]) -> list[dict]:
    sess = requests.Session()
    sess.headers.update(HTTP_HEADERS)
    name_map = dict(codes)
    symbols = [sym for c, _ in codes if (sym := _symbol_for_code(c))]
    results: list[dict] = []
    chunk_size = 60
    for idx in range(0, len(symbols), chunk_size):
        batch = symbols[idx : idx + chunk_size]
        try:
            resp = sess.get(f"https://qt.gtimg.cn/q={','.join(batch)}", timeout=12)
            resp.encoding = "gbk"
            text = resp.text
        except Exception:
            continue
        for line in text.splitlines():
            if '="' not in line:
                continue
            head, body = line.split('="', 1)
            sym = head.replace("v_", "").strip()
            code = sym[2:]
            fields = body.rstrip('";').split("~")
            if len(fields) < 46:
                continue
            name = fields[1].strip() or name_map.get(code, code)
            if "ST" in name.upper() or "退" in name:
                continue
            price = _finite(fields[3])
            amt_wan = _finite(fields[37])  # 成交额（万元）
            if price is None or price <= 0 or amt_wan is None or amt_wan <= 0:
                continue
            results.append(
                {
                    "code": code,
                    "symbol": sym,
                    "name": name,
                    "price": price,
                    "pct": _finite(fields[32]),
                    "pe_ttm": _finite(fields[39]),
                    "market_cap_yi": _finite(fields[45]),
                    "amount_yi": amt_wan / 10000.0,
                }
            )
    results.sort(key=lambda r: -(r.get("amount_yi") or 0.0))
    return results


def _fetch_recent_qfq(symbol: str, days: int = 160) -> pd.DataFrame:
    end = datetime.now(CN_TZ).date()
    start = end - timedelta(days=days)
    param = f"{symbol},day,{start.isoformat()},{end.isoformat()},160,qfq"
    sess = requests.Session()
    sess.headers.update(HTTP_HEADERS)
    node = None
    for host in TENCENT_HOSTS:
        try:
            resp = sess.get(f"{host}/appstock/app/newfqkline/get", params={"param": param}, timeout=10)
            data = resp.json().get("data")
            if isinstance(data, dict) and symbol in data:
                node = data[symbol]
                break
        except Exception:
            continue
    if not isinstance(node, dict):
        return pd.DataFrame()
    items = node.get("qfqday") if "qfqday" in node else node.get("day")
    rows = []
    for it in items or []:
        try:
            day = str(it[0])[:10]
            o, c, h, low, v = float(it[1]), float(it[2]), float(it[3]), float(it[4]), float(it[5])
            if c > 0 and o > 0:
                rows.append({"date": day, "open": o, "high": h, "low": low, "close": c, "volume": v})
        except (TypeError, ValueError, IndexError):
            continue
    return pd.DataFrame(rows) if rows else pd.DataFrame()


_fetch_recent_hfq = _fetch_recent_qfq


def run_live_scan(
    stock_list_path: Path | None,
    max_stocks: int = DEFAULT_MAX_STOCKS,
    workers: int = 8,
) -> dict:
    codes = _load_stock_list(stock_list_path)
    if not codes:
        raise RuntimeError("未能读取有效 A 股代码列表，请传入 --stock-list")
    snap = _fetch_tencent_snapshot(codes)
    active = snap[:max_stocks]
    bars_by_code: dict[str, pd.DataFrame] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_fetch_recent_qfq, rec["symbol"]): rec["code"] for rec in active}
        for f in as_completed(futs):
            code = futs[f]
            try:
                df = f.result()
                if not df.empty:
                    bars_by_code[code] = df
            except Exception:
                continue
    return scan_universe(active, bars_by_code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="布林威廉 V2 每日盘后全市场扫描")
    parser.add_argument("--stock-list", type=Path, required=True, help="market/stock_list.json 路径")
    parser.add_argument("--out", type=Path, default=Path("out/market"))
    parser.add_argument("--max-stocks", type=int, default=DEFAULT_MAX_STOCKS)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)

    payload = run_live_scan(args.stock_list, max_stocks=args.max_stocks, workers=args.workers)
    args.out.mkdir(parents=True, exist_ok=True)
    out_file = args.out / "boll_wr_scan_latest.json"
    out_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "file": str(out_file),
                "asof": payload["asof"],
                "scanned": payload["universe_scanned"],
                "counts": payload["counts"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
