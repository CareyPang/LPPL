"""每日分笔存档：收盘后限速取腾讯分笔，逐股算一行当日汇总（描述统计）。

腾讯分笔只保留最近一个交易日，所以历史只能逐日累积。当天取不到的股票记为缺失，
不用其他日期的数据补。口径见 docs/preregistration_microstructure_v1.md。
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import time
from collections import Counter
from io import BytesIO
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .constituent_download import download
from .market_base import UA
from .trading_calendar import cn_sessions

TICK_URL = "https://stock.gtimg.cn/data/index.php"
QT_URL = "https://qt.gtimg.cn/q="
CSI300_URL = (
    "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/"
    "autofile/cons/000300cons.xls"
)
SESSION_END = "15:00:59"
OPEN = "09:30:00"
CLOSE_AUCTION = "15:00:00"
MAX_PAGES = 300
LARGE = 1_000_000.0  # 单笔成交额不低于 100 万元记为大单
MEDIUM = 200_000.0  # 20 万至 100 万元记为中单，其余为小单
VPIN_BUCKETS = 50
ENTROPY_WORD = 3
SUMMARY_COLUMNS = (
    "date", "code", "n_ticks", "amount", "buy_amount", "sell_amount", "neutral_amount",
    "net_amount", "large_net", "medium_net", "small_net", "vpin", "entropy_bits", "complete",
)


def session() -> requests.Session:
    s = requests.Session()
    adapter = HTTPAdapter(max_retries=Retry(
        total=3, connect=3, backoff_factor=0.6, respect_retry_after_header=False,
        status_forcelist=[429, 500, 502, 503, 504], allowed_methods=["GET"]))
    s.mount("https://", adapter)
    s.headers["User-Agent"] = UA
    return s


def symbol_of(code: str) -> str:
    digits = re.sub(r"\D", "", str(code))[-6:]
    if len(digits) != 6:
        raise ValueError(f"代码 {code!r} 不是 6 位")
    if digits[0] in "569":
        return "sh" + digits
    if digits[0] in "0123":
        return "sz" + digits
    raise ValueError(f"{code} 不在沪深个股或 ETF 号段内")


def snapshot(s: requests.Session, symbol: str) -> tuple[str, str, float]:
    """行情快照 → (交易日, 时刻 HHMMSS, 当日成交额 元)。"""
    text = s.get(QT_URL + symbol, timeout=(5, 15)).content.decode("gbk", "replace")
    match = re.search(rf'v_{symbol}="([^"]*)"', text)
    if not match:
        raise RuntimeError(f"行情快照没有 {symbol}")
    fields = match.group(1).split("~")
    if len(fields) < 36 or not re.fullmatch(r"\d{14}", fields[30]):
        raise RuntimeError(f"行情快照 {symbol} 字段不符")
    parts = fields[35].split("/")
    if len(parts) != 3:
        raise RuntimeError(f"行情快照 {symbol} 成交额字段不符")
    stamp = fields[30]
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}", stamp[8:], float(parts[2])


def parse_page(symbol: str, page: int, text: str) -> list[dict] | None:
    text = text.strip()
    if not text:
        return None
    match = re.fullmatch(rf'v_detail_data_{symbol}=\[(\d+),"([^"]*)"\];?', text)
    if not match or int(match.group(1)) != page:
        raise RuntimeError(f"分笔 {symbol} 第 {page} 页格式不符")
    if not match.group(2):
        return None
    rows = []
    for item in match.group(2).split("|"):
        parts = item.split("/")
        if len(parts) != 7 or parts[6] not in ("B", "S", "M"):
            raise RuntimeError(f"分笔 {symbol} 第 {page} 页记录格式不符")
        rows.append({"seq": int(parts[0]), "time": parts[1], "price": float(parts[2]),
                     "volume": float(parts[4]), "amount": float(parts[5]), "side": parts[6]})
    return rows


def fetch_ticks(s: requests.Session, code: str, page_pause: float = 0.1) -> tuple[str, list[dict]]:
    """最近一个交易日连续竞价段的全部分笔。成交额与快照对不上、序号缺失都抛 RuntimeError。"""
    symbol = symbol_of(code)
    day, _, amount = snapshot(s, symbol)
    if amount == 0:
        raise ValueError(f"{symbol} 在 {day} 没有成交")
    rows: list[dict] = []
    for page in range(MAX_PAGES):
        response = s.get(TICK_URL, params={"appn": "detail", "action": "data", "c": symbol, "p": page},
                         timeout=(5, 15))
        records = parse_page(symbol, page, response.content.decode("gbk", "replace"))
        if records is None:
            break
        for record in records:
            if record["time"] > SESSION_END:
                continue
            if rows and record["seq"] != rows[-1]["seq"] + 1:
                raise RuntimeError(f"分笔 {symbol} 序号不连续（第 {page} 页）")
            rows.append(record)
        time.sleep(page_pause)
    else:
        raise RuntimeError(f"分笔 {symbol} 超过 {MAX_PAGES} 页")
    day_after, _, amount_after = snapshot(s, symbol)
    if day_after != day or amount_after != amount:
        raise RuntimeError(f"{symbol} 取数期间行情仍在变化，收盘后再取")
    total = sum(r["amount"] for r in rows)
    if abs(total - amount) > amount * 0.001 + 1000:
        raise RuntimeError(f"分笔 {symbol} 成交额合计 {total:.0f} 与快照 {amount:.0f} 对不上")
    return day, rows


def vpin(rows: list[dict], buckets: int = VPIN_BUCKETS) -> float | None:
    """把全天成交量等分成 buckets 个桶，取每桶 |主动买 − 主动卖| / 桶容量 的平均。

    方向用分笔自带的主动买卖标记，中性笔买卖各记一半；一笔跨桶时按量拆分。
    """
    total = sum(r["volume"] for r in rows)
    if total <= 0 or len(rows) < buckets:
        return None
    size = total / buckets
    imbalances, buy, sell, filled = [], 0.0, 0.0, 0.0
    for row in rows:
        left = row["volume"]
        share = {"B": 1.0, "S": 0.0}.get(row["side"], 0.5)
        while left > 1e-12:
            take = min(left, size - filled)
            buy += take * share
            sell += take * (1 - share)
            filled += take
            left -= take
            if filled >= size - 1e-9:
                imbalances.append(abs(buy - sell) / size)
                buy = sell = filled = 0.0
    imbalances = imbalances[:buckets]
    return sum(imbalances) / len(imbalances) if imbalances else None


def direction_entropy(rows: list[dict], word: int = ENTROPY_WORD) -> float | None:
    """主动买卖方向序列里长度为 word 的片段的香农熵（比特）。上限为 word，越接近上限越接近随机。"""
    signs = [r["side"] for r in rows if r["side"] in ("B", "S")]
    if len(signs) < 20 * 2 ** word:
        return None
    counts = Counter("".join(signs[i:i + word]) for i in range(len(signs) - word + 1))
    n = sum(counts.values())
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def neutralize_auctions(rows: list[dict]) -> list[dict]:
    """集合竞价撮合的那一笔（开盘 09:30 之前、收盘 15:00:00 起）没有主动方，方向一律记中性。"""
    return [dict(r, side="M") if r["time"] < OPEN or r["time"] >= CLOSE_AUCTION else r for r in rows]


def summarize(day: str, code: str, rows: list[dict]) -> dict:
    rows = neutralize_auctions(rows)

    def net(low: float, high: float) -> float:
        picked = [r for r in rows if low <= r["amount"] < high]
        return (sum(r["amount"] for r in picked if r["side"] == "B")
                - sum(r["amount"] for r in picked if r["side"] == "S"))

    buy = sum(r["amount"] for r in rows if r["side"] == "B")
    sell = sum(r["amount"] for r in rows if r["side"] == "S")
    neutral = sum(r["amount"] for r in rows if r["side"] == "M")
    v, h = vpin(rows), direction_entropy(rows)
    return {
        "date": day, "code": symbol_of(code), "n_ticks": len(rows),
        "amount": round(buy + sell + neutral, 2), "buy_amount": round(buy, 2),
        "sell_amount": round(sell, 2), "neutral_amount": round(neutral, 2),
        "net_amount": round(buy - sell, 2),
        "large_net": round(net(LARGE, math.inf), 2), "medium_net": round(net(MEDIUM, LARGE), 2),
        "small_net": round(net(0.0, MEDIUM), 2),
        "vpin": None if v is None else round(v, 4),
        "entropy_bits": None if h is None else round(h, 4),
        "complete": True,
    }


def csi300() -> list[str]:
    frame = pd.read_excel(BytesIO(download(CSI300_URL, UA)), dtype=str)
    codes = [str(v).strip().zfill(6) for v in frame.iloc[:, 4].tolist() if re.fullmatch(r"\d{1,6}", str(v).strip())]
    codes = list(dict.fromkeys(codes))
    if len(codes) < 250:
        raise ValueError(f"沪深300 成分文件只读到 {len(codes)} 只")
    return codes


def collect(codes: list[str], expected_day: str, out: Path, pause: float = 1.5,
            budget_seconds: float = 4.5 * 3600, retries: int = 1) -> dict:
    """逐只限速取数。交易日不是 expected_day 的结果不收；超出时间预算后剩下的记为缺失。"""
    raw_dir = out / "raw" / expected_day
    raw_dir.mkdir(parents=True, exist_ok=True)
    s, started, summaries, missing = session(), time.monotonic(), [], {}
    for code in codes:
        if time.monotonic() - started > budget_seconds:
            missing[code] = "超出时间预算，未取"
            continue
        error = ""
        for attempt in range(retries + 1):
            try:
                day, rows = fetch_ticks(s, code)
                if day != expected_day:
                    raise ValueError(f"源头交易日是 {day}，不是 {expected_day}")
                summaries.append(summarize(day, code, rows))
                with gzip.open(raw_dir / f"{symbol_of(code)}.json.gz", "wt", encoding="utf-8") as fh:
                    json.dump(rows, fh, separators=(",", ":"))
                error = ""
                break
            except ValueError as exc:  # 停牌、日期不符：重试无用
                error = str(exc)
                break
            except (RuntimeError, requests.RequestException) as exc:
                error = str(exc)
                time.sleep(5 * (attempt + 1))
        if error:
            missing[code] = error
        time.sleep(pause)
    result = {"date": expected_day, "requested": len(codes), "collected": len(summaries),
              "missing": missing, "summaries": summaries}
    (out / f"ticks_{expected_day}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def merge_history(history: pd.DataFrame | None, summaries: list[dict]) -> pd.DataFrame:
    """把当日汇总并进历史；同一 (date, code) 已有记录时保留已有的，不覆盖。"""
    fresh = pd.DataFrame(summaries, columns=list(SUMMARY_COLUMNS))
    if history is None or history.empty:
        merged = fresh
    else:
        merged = pd.concat([history[list(SUMMARY_COLUMNS)], fresh], ignore_index=True)
    merged = merged.drop_duplicates(["date", "code"], keep="first")
    return merged.sort_values(["date", "code"]).reset_index(drop=True)


def archive_window(day: str, now: pd.Timestamp | None = None) -> str | None:
    """A live intraday source rolls over before the close-based calendar does."""
    current = pd.Timestamp.now(tz="Asia/Shanghai") if now is None else pd.Timestamp(now)
    local = (current.tz_localize("Asia/Shanghai") if current.tzinfo is None
             else current.tz_convert("Asia/Shanghai"))
    today = local.tz_localize(None).normalize()
    sessions = cn_sessions(today - pd.Timedelta(days=31), today)
    minutes = local.hour * 60 + local.minute
    if today in sessions and 9 * 60 + 15 <= minutes < 15 * 60 + 30:
        return f"{local:%Y-%m-%d %H:%M} 盘中不采集。分笔已换日，不能回填 {day}"
    closed = sessions if minutes >= 15 * 60 + 30 else sessions[sessions < today]
    if closed.empty or str(closed[-1].date()) != day:
        return f"分笔源与目标日 {day} 不匹配，保留旧档"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, help="最近一个已收盘交易日 YYYY-MM-DD")
    parser.add_argument("--out", type=Path, default=Path("out/ticks"))
    parser.add_argument("--history", type=Path, help="已有的历史汇总 CSV（可不存在）")
    parser.add_argument("--codes", help="逗号分隔的代码；缺省为沪深300 成分股")
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--pause", type=float, default=1.5)
    parser.add_argument("--budget-minutes", type=float, default=270)
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 300:
        parser.error("--limit must be between 1 and 300")
    if reason := archive_window(args.date):
        print(f"::warning::{reason}")
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(summary).open("a", encoding="utf-8") as handle:
                handle.write(f"### 本轮跳过，未写入行情\n\n{reason}\n")
        return 0
    codes = [c for c in args.codes.split(",") if c] if args.codes else csi300()
    codes = codes[: args.limit]
    args.out.mkdir(parents=True, exist_ok=True)
    history = pd.read_csv(args.history, dtype={"code": str}) if args.history and args.history.exists() else None
    if history is not None:
        done = set(history.loc[history["date"] == args.date, "code"])
        codes = [c for c in codes if symbol_of(c) not in done]  # 已存过的不重取（休市日或重跑）
        if not codes:
            print(f"{args.date}: 已全部存过，不重取")
            return 0
    result = collect(codes, args.date, args.out, args.pause, args.budget_minutes * 60)
    if result["collected"]:
        merge_history(history, result["summaries"]).to_csv(args.out / "tick_daily.csv", index=False)
    print(f"{args.date}: 取到 {result['collected']} / {result['requested']}，缺 {len(result['missing'])}")
    return 0 if result["collected"] else 1  # 一只都没取到算失败，不发布


if __name__ == "__main__":
    raise SystemExit(main())
