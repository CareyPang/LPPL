"""小盘股流动性对照表：中证1000 的相对强弱、期权隐含波动率、IM 贴水和全市场急跌家数，对照 2024 年 1–2 月。

只作描述，没有做过历史检验；口径见 docs/smallcap_liquidity_v1.md。
隐含波动率由中金所 MO 期权的结算价反推（Black 模型，远期价取自平值认购、认沽的平价关系），折算到 30 天。
用法：python -m research.data.smallcap_liquidity --date 2026-12-10 --previous prev.json --out out/market/smallcap_latest.json
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import re
from pathlib import Path

import numpy as np

from . import breadth, margin_ratio
from .nt_options import RATE, implied_vol

SCHEMA = "smallcap_liquidity_v1"
ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "data" / "smallcap" / "panel.csv"
FIELDS = ("date", "c1000", "c300", "iv", "basis", "basis_sym", "ld", "down7", "amount_yi")
START = "2022-07-22"  # MO 期权和 IM 期货上市日
IV_DAYS = 30
IV_MIN_DAYS = 7
BASIS_MIN_DAYS = 30
DOWN = -0.07
WINDOW = 20
YEAR = 250
RECENT = 20
MAX_GAP = 10
PERIODS = (
    ("calm", "2023 年 12 月（平静期）", "2023-12-01", "2023-12-29"),
    ("warn", "2024-01-08 至 01-19（大跌前两周）", "2024-01-08", "2024-01-19"),
    ("burst", "2024-01-22 至 02-05（大跌）", "2024-01-22", "2024-02-05"),
)
METRICS = (
    ("r20", "中证1000 近 20 日涨跌", "%", 1, "近 20 日涨跌"),
    ("rel20", "中证1000 比沪深300 多涨（近 20 日）", "%", 1, "比沪深300 多涨"),
    ("rel_pct", "中证1000 / 沪深300 在近 250 日的位置", "%", 0, "相对位置"),
    ("iv", "中证1000 期权隐含波动率（折算到 30 天）", "%", 1, "隐含波动率"),
    ("discount", "IM 年化贴水（离到期 30 天以上的最近合约）", "%", 1, "IM 年化贴水"),
    ("down7", "跌超 7% 的只数（沪深 A 股）", "只", 0, "跌超 7%"),
    ("ld", "跌停只数（含 ST，不含北交所）", "只", 0, "跌停"),
    ("amount_yi", "沪深 A 股成交额", "亿元", 0, "成交额"),
)
NOTE = (
    "把现在的读数和 2024 年 1–2 月小盘股急跌前后的同一批读数放在一起。只有这一次可比的事件，"
    "没有做过历史检验，不能据此判断会不会再发生。"
)


def _expiry(yymm: str) -> dt.date:
    return breadth._third_friday(2000 + int(yymm[:2]), int(yymm[2:]))


def _price(row: dict) -> float | None:
    for field in ("今结算", "今收盘"):
        value = breadth._source_number(row.get(field))
        if value is not None and value > 0:
            return value
    return None


def _records(table: list[list[str]]) -> list[dict]:
    header = [cell.strip() for cell in table[0]]
    return [
        dict(zip(header, (cell.strip() for cell in record), strict=False))
        for record in table[1:]
        if record and record[0].strip()
    ]


def month_iv(chain: dict[float, dict[str, float]], years: float) -> float | None:
    """一个到期月的平值隐含波动率：取认购、认沽价差最小的行权价，远期价由平价关系得到。"""
    pairs = [(abs(v["C"] - v["P"]), k) for k, v in chain.items() if "C" in v and "P" in v]
    if not pairs or years <= 0:
        return None
    _, strike = min(pairs)
    call, put = chain[strike]["C"], chain[strike]["P"]
    forward = strike + (call - put) * math.exp(RATE * years)
    values = [
        v
        for v in (implied_vol(call, forward, strike, years, True), implied_vol(put, forward, strike, years, False))
        if v is not None
    ]
    return sum(values) / len(values) if values else None


def mo_iv(records: list[dict], day: str) -> float | None:
    """折算到 30 天：最近月（离到期不少于 7 天）不足 30 天时，和下一个月按总方差线性插值。返回百分数。"""
    today = dt.date.fromisoformat(day)
    chains: dict[str, dict[float, dict[str, float]]] = {}
    for row in records:
        match = re.fullmatch(r"MO(\d{4})-([CP])-(\d+)", row.get("合约代码", "").upper())
        price = _price(row) if match else None
        if price is not None:
            chains.setdefault(match.group(1), {}).setdefault(float(match.group(3)), {})[match.group(2)] = price
    points = []
    for yymm in sorted(chains):
        days = (_expiry(yymm) - today).days
        if days < IV_MIN_DAYS:
            continue
        vol = month_iv(chains[yymm], days / 365)
        if vol is not None:
            points.append((days, vol))
    if not points:
        return None
    (d1, v1) = points[0]
    if d1 >= IV_DAYS or len(points) == 1:
        return round(v1 * 100, 2)
    (d2, v2) = points[1]
    total = v1 * v1 * d1 + (v2 * v2 * d2 - v1 * v1 * d1) * (IV_DAYS - d1) / (d2 - d1)
    return round(math.sqrt(total / IV_DAYS) * 100, 2) if total > 0 else None


def im_basis(records: list[dict], spot: float | None, day: str) -> tuple[float | None, str]:
    """年化基差（%，负数是贴水）：离到期不少于 30 天的最近一个 IM 合约。"""
    today = dt.date.fromisoformat(day)
    best = None
    for row in records:
        match = re.fullmatch(r"IM(\d{4})", row.get("合约代码", "").upper())
        price = _price(row) if match else None
        if price is None:
            continue
        days = (_expiry(match.group(1)) - today).days
        if days >= BASIS_MIN_DAYS and (best is None or days < best[0]):
            best = (days, price, row["合约代码"].upper())
    if best is None or not spot:
        return None, ""
    days, price, symbol = best
    return round((price / spot - 1) * 365 / days * 100, 2), symbol


def market_counts(day: str, frame) -> dict:
    """沪深 A 股（不含北交所）跌停只数（ST 按 5% 认定）、跌超 7% 的只数、成交额和两个指数收盘。

    frame 需要 market / code / prev_close / close / low / volume / amount，以及 name（含 ST 字样）或 st（布尔）。
    """
    stocks = breadth.filter_a_shares(frame)
    stocks = stocks.loc[stocks["market"].isin(("sh", "sz"))]
    if stocks.empty:
        raise RuntimeError(f"{day} 没有沪深 A 股行情")
    is_st = stocks["st"].astype(bool) if "st" in stocks else stocks["name"].astype(str).str.upper().str.contains("ST")
    limits = np.where(is_st, 0.05, np.where(stocks["code"].str[:2].isin(("30", "68")), 0.2, 0.1))
    prev_close = stocks["prev_close"].to_numpy(dtype=float)
    close = stocks["close"].to_numpy(dtype=float)
    floor = breadth._rounded_limit_prices(prev_close, limits, up=False)
    closes = {}
    for key, code in (("c1000", "000852"), ("c300", "000300")):
        hit = frame.loc[frame["market"].astype(str).str.lower().eq("sh") & frame["code"].astype(str).str.zfill(6).eq(code), "close"]
        closes[key] = float(hit.iloc[-1]) if len(hit) else None
    return {
        "ld": int((close <= floor + 0.001).sum()),
        "down7": int((close / prev_close - 1 < DOWN - 1e-9).sum()),  # 恰好 −7% 不算
        "amount_yi": round(float(stocks["amount"].sum()) / 1e8, 1),
        **closes,
    }


def day_row(day: str, session=None) -> tuple[dict, list[str]]:
    errors = []
    row = {"date": day, **market_counts(day, breadth.tdx_daily_package(day, session))}
    if not row["c1000"] or not row["c300"]:
        raise RuntimeError(f"{day} 行情包里没有中证1000 或沪深300 收盘")
    row.update(iv=None, basis=None, basis_sym="")
    try:
        ymd = day.replace("-", "")
        records = _records(breadth._cffex_csv(breadth.CFFEX_DAILY_URL.format(ym=ymd[:6], dd=ymd[6:], ymd=ymd), session))
        row["iv"] = mo_iv(records, day)
        row["basis"], row["basis_sym"] = im_basis(records, row["c1000"], day)
        if row["iv"] is None or row["basis"] is None:
            errors.append("中金所日行情里算不出隐含波动率或贴水")
    except Exception as exc:  # noqa: BLE001 — 中金所取不到时其余各行照常更新
        errors.append(f"中金所日行情：{type(exc).__name__}: {exc}")
    return row, errors


def _num(value):
    if value in (None, ""):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def load_seed(path: Path = SEED) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            row = {k: (v if k in ("date", "basis_sym") else _num(v)) for k, v in raw.items()}
            for key in ("ld", "down7"):
                row[key] = None if row[key] is None else int(row[key])
            rows.append(row)
    return rows


def derive(rows: list[dict]) -> list[dict]:
    out = []
    ratio = [r["c1000"] / r["c300"] for r in rows]
    for i, row in enumerate(rows):
        item = {k: row.get(k) for k in ("date", "iv", "ld", "down7", "amount_yi", "basis_sym")}
        item["discount"] = None if row.get("basis") is None else round(-row["basis"], 2)
        item["r20"] = item["rel20"] = item["rel_pct"] = None
        if i >= WINDOW:
            small = rows[i]["c1000"] / rows[i - WINDOW]["c1000"] - 1
            large = rows[i]["c300"] / rows[i - WINDOW]["c300"] - 1
            item["r20"], item["rel20"] = round(small * 100, 2), round((small - large) * 100, 2)
        if i >= YEAR - 1:
            window = ratio[i - YEAR + 1 : i + 1]
            item["rel_pct"] = round(sum(v < ratio[i] for v in window) / (YEAR - 1) * 100, 1)
        out.append(item)
    return out


def build(rows: list[dict], errors: list[str] | None = None) -> dict:
    rows = sorted(({k: r.get(k) for k in FIELDS} for r in rows), key=lambda r: r["date"])
    derived = derive(rows)
    latest = derived[-1]
    metrics = []
    for key, label, unit, digits, short in METRICS:
        history = [d[key] for d in derived if d[key] is not None]
        now = latest[key]
        refs = {}
        for name, _, start, end in PERIODS:
            values = [d[key] for d in derived if start <= d["date"] <= end and d[key] is not None]
            refs[name] = [min(values), max(values)] if values else None
        metrics.append(
            {
                "key": key,
                "label": label,
                "short": short,
                "unit": unit,
                "digits": digits,
                "now": now,
                "rank_pct": None if now is None or not history else round(sum(v <= now for v in history) / len(history) * 100),
                "n": len(history),
                "refs": refs,
            }
        )
    return {
        "schema": SCHEMA,
        "asof": latest["date"],
        "since": rows[0]["date"],
        "evidence": "descriptive",
        "tested": False,
        "note": NOTE,
        "source": "通达信盘后包（沪深 A 股）+ 中金所日行情",
        "periods": [{"key": k, "label": label, "start": s, "end": e} for k, label, s, e in PERIODS],
        "basis_symbol": latest["basis_sym"],
        "metrics": metrics,
        "recent": derived[-RECENT:][::-1],
        "rows": rows,
        "errors": errors or [],
    }


def update(asof: str, previous: dict | None, session=None, fetch=day_row) -> dict:
    """在上一份（没有就用仓库里的历史）后面补到 asof；中间漏掉的交易日一并补，最多 MAX_GAP 天；缺中金所读数的近期行重取。"""
    from .trading_calendar import cn_sessions

    rows = previous["rows"] if previous and previous.get("schema") == SCHEMA and previous.get("rows") else load_seed()
    rows = [r for r in rows if r["date"] < asof]
    gap = [str(d.date()) for d in cn_sessions(rows[-1]["date"], asof)]
    gap = [d for d in gap if rows[-1]["date"] < d < asof]
    if len(gap) > MAX_GAP:
        raise RuntimeError(f"{rows[-1]['date']} 之后缺 {len(gap)} 个交易日，超过 {MAX_GAP}，需要先补历史")
    # 最近 MAX_GAP 行里隐含波动率或贴水缺的（当时中金所没取到），从最早缺的那天起重取；不计入上面的上限
    for i in range(max(len(rows) - MAX_GAP, 1), len(rows)):
        if rows[i].get("iv") is None or rows[i].get("basis") is None:
            rows = rows[:i]
            break
    missing = [str(d.date()) for d in cn_sessions(rows[-1]["date"], asof)]
    missing = [d for d in missing if rows[-1]["date"] < d < asof]
    errors = []
    for day in [*missing, asof]:
        row, problems = fetch(day, session)
        rows.append(row)
        errors += [f"{day} {p}" for p in problems]
    return build(rows, errors)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--margin-out", type=Path)
    args = parser.parse_args()
    previous = json.loads(args.previous.read_text(encoding="utf-8")) if args.previous and args.previous.is_file() else None
    out = update(args.date, previous)
    # 担保比例是另一个来源、晚一天公布；取不到时沿用上一份，不影响其余各行
    margin_rows = None
    try:
        margin_rows = margin_ratio.fetch()
        out["margin"] = margin_ratio.block(margin_rows, args.date)
    except Exception as exc:  # noqa: BLE001
        out["margin"] = (previous or {}).get("margin")
        out["errors"].append(f"两融担保比例：{type(exc).__name__}: {exc}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if args.margin_out and margin_rows:
        try:
            hs300 = margin_ratio.fetch_hs300(start_date=margin_rows[0]["date"], end_date=args.date)
            panel = margin_ratio.build_panel(margin_rows, hs300, args.date)
            args.margin_out.parent.mkdir(parents=True, exist_ok=True)
            args.margin_out.write_text(json.dumps(panel, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            print(f"{args.margin_out}: {panel['asof']} series={len(panel['series'])} zone={panel['latest']['zone']}")
        except Exception as exc:  # noqa: BLE001
            print(f"margin panel skipped: {type(exc).__name__}: {exc}")
    print(f"{args.out}: {out['asof']} rows={len(out['rows'])} errors={out['errors']}")
    print("margin", {k: v for k, v in (out["margin"] or {}).items() if k not in ("recent", "note")})
    for m in out["metrics"]:
        print(m["label"], m["now"], m["rank_pct"], m["refs"])


if __name__ == "__main__":
    main()
