"""Four macro turning signals (docs/turning_signals_v1.md). Descriptive only: the thresholds are fixed but untested."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import requests

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
PBOC_URL = "https://quotes.sina.cn/mac/api/jsonp_v3.php/CB/MacPage_Service.get_pagedata"
HEADERS = {"User-Agent": "Mozilla/5.0"}
SYMBOLS = {"dxy": "DX-Y.NYB", "cny": "CNY=X", "hyg": "HYG", "lqd": "LQD", "ief": "IEF", "bkln": "BKLN", "bizd": "BIZD"}
ALERT_LABEL = "turning-signal"
NOTE = "判断标准是固定的，但没有经过历史检验；只描述现状，不是买卖依据。"

YEAR = 250
MONTH = 21
DXY_MA = 60
DXY_HIGH_QUIET = 20
HIKE_PRICED = 0.25
LOW_RECENT = 10
PBOC_MONTHS = 3
ALERT_STATES = {"met", "partial", "spread", "local"}

LABELS = {
    "met": "符合",
    "partial": "部分符合",
    "not_met": "未出现",
    "spread": "已扩散",
    "local": "局部",
    "calm": "没有压力",
    "unknown": "没有数据",
}


def _record(values: list[float], recent: int, sign: int) -> bool:
    """True if any of the last `recent` values was a strict 250-observation extreme on its own day (sign=1 high, -1 low)."""
    for i in range(len(values) - recent, len(values)):
        window = values[max(0, i - YEAR + 1):i]
        if window and all(sign * values[i] > sign * v for v in window):
            return True
    return False


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _fmt(value: float | None, digits: int = 2, suffix: str = "") -> str:
    return "—" if value is None else f"{value:.{digits}f}{suffix}"


def eval_dollar(dxy: list[tuple[str, float]], y2: float | None, effr: float | None) -> dict:
    """S1: the dollar index is below its 60-day mean with no 250-day high in 20 days, and the 2Y yield prices in less than one more hike."""
    if len(dxy) < YEAR or y2 is None or effr is None:
        return {"status": "unknown", "metrics": []}
    closes = [c for _, c in dxy]
    last, ma = closes[-1], _mean(closes[-DXY_MA:])
    high = max(closes[-YEAR:])
    high_date = next(d for d, c in reversed(dxy[-YEAR:]) if c == high)
    dollar_ok = last < ma and not _record(closes, DXY_HIGH_QUIET, 1)
    gap = round(y2 - effr, 4)
    fed_ok = gap <= HIKE_PRICED
    status = "met" if dollar_ok and fed_ok else "partial" if dollar_ok or fed_ok else "not_met"
    return {
        "status": status,
        "metrics": [
            {"label": "美元指数", "value": _fmt(last)},
            {"label": "60 日均值", "value": _fmt(ma)},
            {"label": "近 250 日最高", "value": f"{_fmt(high)}（{high_date}）"},
            {"label": "2 年期美债收益率 − 隔夜利率", "value": _fmt(gap, 2, " 个百分点")},
        ],
        "parts": [
            {"label": "美元跌破 60 日均值且 20 日内没有创 250 日新高", "ok": dollar_ok},
            {"label": "2 年期美债收益率比隔夜利率高出不到 0.25 个百分点", "ok": fed_ok},
        ],
    }


def eval_cny(cny: list[tuple[str, float]]) -> dict:
    """S2: the year-on-year appreciation of the yuan has narrowed three months in a row."""
    need = YEAR + 3 * MONTH + 1
    if len(cny) < need:
        return {"status": "unknown", "metrics": []}
    closes = [c for _, c in cny]

    def gain(back: int) -> float:
        end = len(closes) - 1 - back
        return -(closes[end] / closes[end - YEAR] - 1) * 100

    a = [gain(i * MONTH) for i in range(4)]
    narrowing = a[0] < a[1] < a[2] < a[3]
    status = "met" if narrowing or a[0] <= 0 else "partial" if a[0] < a[3] else "not_met"
    return {
        "status": status,
        "metrics": [
            {"label": "美元兑人民币", "value": _fmt(closes[-1], 4)},
            {"label": "同比升值", "value": _fmt(a[0], 1, "%")},
            {"label": "1 / 2 / 3 个月前的同比升值", "value": " / ".join(_fmt(x, 1, "%") for x in a[1:])},
        ],
        "parts": [
            {"label": "同比升值幅度连续三个月收窄（或已不再升值）", "ok": narrowing or a[0] <= 0},
            {"label": "同比升值幅度小于三个月前", "ok": a[0] < a[3]},
        ],
    }


def eval_pboc(rows: list[tuple[str, float, float]]) -> dict:
    """S3: total assets year-on-year growth has risen three months in a row and is positive, and claims on the central government have risen three months in a row."""
    need = 12 + PBOC_MONTHS + 1
    if len(rows) < need:
        return {"status": "unknown", "metrics": []}
    rows = sorted(rows)
    yoy = [(rows[i][1] / rows[i - 12][1] - 1) * 100 for i in range(len(rows) - PBOC_MONTHS - 1, len(rows))]
    gov = [r[2] for r in rows[-PBOC_MONTHS - 1:]]
    assets_ok = all(yoy[i] < yoy[i + 1] for i in range(PBOC_MONTHS)) and yoy[-1] > 0
    gov_ok = all(gov[i] < gov[i + 1] for i in range(PBOC_MONTHS))
    status = "met" if assets_ok and gov_ok else "partial" if assets_ok or gov_ok else "not_met"
    return {
        "status": status,
        "asof": rows[-1][0],
        "metrics": [
            {"label": f"央行总资产（{rows[-1][0]}）", "value": _fmt(rows[-1][1] / 1e4, 2, " 万亿元")},
            {"label": "总资产同比，近四个月", "value": " / ".join(_fmt(x, 1, "%") for x in yoy)},
            {"label": "对中央政府债权，近四个月", "value": " / ".join(_fmt(x / 1e4, 2) for x in gov) + " 万亿元"},
        ],
        "parts": [
            {"label": "总资产同比连续三个月加快且为正", "ok": assets_ok},
            {"label": "对中央政府债权连续三个月增加", "ok": gov_ok},
        ],
    }


def _recent_low(values: list[float]) -> bool:
    return _record(values, LOW_RECENT, -1)


def eval_credit(prices: dict[str, list[tuple[str, float]]]) -> dict:
    """S4 (read the other way): stress is 'spread' once investment-grade bonds and leveraged loans also make 250-day lows."""
    keys = ("hyg", "lqd", "ief", "bkln", "bizd")
    if any(len(prices.get(k, [])) < YEAR for k in keys):
        return {"status": "unknown", "metrics": []}
    dates = sorted(set.intersection(*(set(d for d, _ in prices[k]) for k in keys)))
    if len(dates) < YEAR:
        return {"status": "unknown", "metrics": []}
    col = {k: dict(prices[k]) for k in keys}
    hy = [col["hyg"][d] / col["ief"][d] for d in dates]
    ig = [col["lqd"][d] / col["ief"][d] for d in dates]
    loan = [col["bkln"][d] for d in dates]
    private = [col["bizd"][d] for d in dates]
    low = {"hy": _recent_low(hy), "ig": _recent_low(ig), "loan": _recent_low(loan), "private": _recent_low(private)}
    status = "spread" if low["ig"] and low["loan"] else "local" if any(low.values()) else "calm"

    def off(values: list[float]) -> str:
        return _fmt((values[-1] / min(values[-YEAR:]) - 1) * 100, 1, "%")

    return {
        "status": status,
        "metrics": [
            {"label": "高收益债相对国债，高于 250 日最低", "value": off(hy)},
            {"label": "私募信贷公司，高于 250 日最低", "value": off(private)},
            {"label": "投资级债相对国债，高于 250 日最低", "value": off(ig)},
            {"label": "杠杆贷款，高于 250 日最低", "value": off(loan)},
        ],
        "parts": [
            {"label": "高收益债相对国债近 10 日创 250 日最低", "ok": low["hy"]},
            {"label": "私募信贷公司近 10 日创 250 日最低", "ok": low["private"]},
            {"label": "投资级债相对国债近 10 日创 250 日最低", "ok": low["ig"]},
            {"label": "杠杆贷款近 10 日创 250 日最低", "ok": low["loan"]},
        ],
    }


SIGNALS = (
    ("dollar", "美元见顶、美联储停止加息", "两项都成立算符合：美元指数跌破 60 日均值且 20 日内没有创 250 日新高；2 年期美债收益率比隔夜利率高出不到 0.25 个百分点（市场不再预期加息）。"),
    ("cny", "人民币升值的同比动量放缓", "美元兑人民币的同比升值幅度连续三个月收窄，或已不再升值。"),
    ("pboc", "中国央行持续扩表", "两项都成立算符合：央行总资产同比连续三个月加快且为正；对中央政府债权连续三个月增加。按月更新。"),
    ("credit", "AI 信用压力是否扩散", "反过来看的一项：只有高收益债或私募信贷创 250 日最低是“局部”；投资级债和杠杆贷款也创 250 日最低是“已扩散”。"),
)


def parse_yahoo(payload: dict) -> list[tuple[str, float]]:
    result = payload["chart"]["result"][0]
    stamps = result.get("timestamp") or []
    ind = result["indicators"]
    values = (ind.get("adjclose") or [{}])[0].get("adjclose") or ind["quote"][0]["close"]
    out = {}
    for stamp, value in zip(stamps, values, strict=False):
        if value is not None:
            out[datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")] = float(value)
    return sorted(out.items())


def parse_pboc(text: str) -> list[tuple[str, float, float]]:
    """Sina's copy of the PBoC balance sheet: column 12 is total assets, column 6 claims on the central government (亿元)."""
    rows = []
    for month, body in re.findall(r'\["(\d{4}\.\d{1,2})",([^\]]*)\]', text):
        cells = [c.strip().strip('"') for c in body.split(",")]
        if len(cells) < 12 or cells[11] in ("", "null") or cells[5] in ("", "null"):
            continue
        year, mon = month.split(".")
        rows.append((f"{year}-{int(mon):02d}", float(cells[11]), float(cells[5])))
    return sorted(set(rows))


def _yahoo(session, symbol: str) -> list[tuple[str, float]]:
    response = session.get(YAHOO_URL.format(symbol=symbol), params={"range": "2y", "interval": "1d"}, headers=HEADERS, timeout=30)
    response.raise_for_status()
    return parse_yahoo(response.json())


def _pboc(session) -> list[tuple[str, float, float]]:
    response = session.get(
        PBOC_URL,
        params={"cate": "fininfo", "event": "8", "from": 0, "num": 40, "condition": ""},
        headers={**HEADERS, "Referer": "https://finance.sina.com.cn/"},
        timeout=30,
    )
    response.raise_for_status()
    return parse_pboc(response.text)


def _macro_rates(macro: dict) -> tuple[float | None, float | None]:
    sources = macro.get("sources") or {}
    if any(not (sources.get(name) or {}).get("ok") for name in ("treasury", "nyfed")):
        return None, None
    try:
        y2 = macro["treasury"]["latest"]["curve"]["2 Yr"]
        effr = macro["rates"]["effr"]["latest"]["rate"]
        return float(y2), float(effr)
    except (KeyError, TypeError, ValueError):
        return None, None


def build(macro: dict, previous: dict | None, session=None) -> dict:
    session = session or requests.Session()
    series, errors = {}, {}
    for key, symbol in SYMBOLS.items():
        try:
            series[key] = _yahoo(session, symbol)
        except Exception as exc:  # noqa: BLE001 — each source fails on its own
            errors[key] = f"{type(exc).__name__}: {exc}"[:200]
    try:
        pboc = _pboc(session)
    except Exception as exc:  # noqa: BLE001
        pboc, errors["pboc"] = [], f"{type(exc).__name__}: {exc}"[:200]
    y2, effr = _macro_rates(macro)
    results = {
        "dollar": (eval_dollar(series.get("dxy", []), y2, effr), series.get("dxy")),
        "cny": (eval_cny(series.get("cny", [])), series.get("cny")),
        "pboc": (eval_pboc(pboc), None),
        "credit": (eval_credit(series), series.get("hyg")),
    }
    old = {s["key"]: s for s in ((previous or {}).get("signals") or []) if isinstance(s, dict)}
    signals, changes = [], []
    for key, title, rule in SIGNALS:
        result, dated = results[key]
        asof = result.get("asof") or (dated[-1][0] if dated else None)
        before = old.get(key)
        if result["status"] == "unknown" and before and before.get("status") != "unknown":
            signals.append({**before, "stale": True})
            continue
        item = {
            "key": key,
            "title": title,
            "rule": rule,
            "status": result["status"],
            "status_label": LABELS[result["status"]],
            "asof": asof,
            "stale": False,
            "metrics": result.get("metrics", []),
            "parts": result.get("parts", []),
        }
        signals.append(item)
        was = before.get("status") if before else None
        if was not in (None, "unknown", item["status"]) and (item["status"] in ALERT_STATES or was in ("met", "spread")):
            changes.append({"key": key, "title": title, "from": before.get("status_label"), "to": item["status_label"], "asof": asof})
    return {
        "asof": max((s["asof"] for s in signals if s.get("asof")), default=None),
        "generated": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "evidence": "descriptive",
        "tested": False,
        "note": NOTE,
        "signals": signals,
        "changes": changes,
        "errors": errors,
    }


def alert_body(turning: dict) -> str:
    by_key = {s["key"]: s for s in turning["signals"]}
    lines = []
    for change in turning["changes"]:
        item = by_key[change["key"]]
        lines.append(f"### {change['title']}：{change['from']} → {change['to']}（{change['asof']}）")
        lines.append(item["rule"])
        lines.extend(f"- {m['label']}：{m['value']}" for m in item["metrics"])
        lines.append("")
    lines.append(NOTE)
    return "\n".join(lines)


def send_alert(turning: dict) -> bool:
    if not turning.get("changes"):
        return False
    repo = os.environ["GITHUB_REPOSITORY"]
    owner = repo.split("/")[0]
    title = "转折信号变化：" + "；".join(f"{c['title']} {c['from']}→{c['to']}" for c in turning["changes"])
    subprocess.run(["gh", "label", "create", ALERT_LABEL, "--color", "0e8a16", "--force", "--repo", repo], check=True)
    subprocess.run(
        ["gh", "issue", "create", "--repo", repo, "--title", title[:240], "--label", ALERT_LABEL,
         "--body", f"@{owner}\n\n{alert_body(turning)}"],
        check=True,
    )
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Add the four turning signals to the macro snapshot")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--alert", action="store_true")
    args = parser.parse_args()
    latest = args.out / "macro_latest.json"
    macro = json.loads(latest.read_text(encoding="utf-8"))
    previous = None
    if args.previous and args.previous.exists():
        previous = json.loads(args.previous.read_text(encoding="utf-8")).get("turning")
    macro["turning"] = build(macro, previous)
    encoded = json.dumps(macro, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    latest.write_text(encoded, encoding="utf-8")
    (args.out / f"macro_{macro['asof']}.json").write_text(encoded, encoding="utf-8")
    for item in macro["turning"]["signals"]:
        print(f"{item['key']}: {item['status_label']} asof={item['asof']} stale={item['stale']}")
    print(f"changes={json.dumps(macro['turning']['changes'], ensure_ascii=False)} errors={macro['turning']['errors']}")
    if args.alert:
        print(f"alert_sent={send_alert(macro['turning'])}")


if __name__ == "__main__":
    main()
