"""四种短线买点的每日选股留存（short_term_styles_v2）。

规则与回测见 docs/preregistration_short_term_styles_v2.md、reports/short_term_styles/README.md。
每天收盘后按同一规则选出当天的股票，追加到留存账本；之后只回填买入价和 1、3、5 日结果，
已有的选股记录不删不改。选出的股票是“按规则选出的记录”，不是买入建议。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from research.data import breadth
from research.eval import short_term_styles as styles

SCHEMA = "style_picks_v1"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE = ROOT / "data" / "cache" / "styles"
RESULT = ROOT / "reports" / "short_term_styles" / "result.json"
IND_HISTORY = ROOT / "data" / "market" / "sw_industry_history.csv"
IND_CODES = ROOT / "data" / "market" / "sw_industry_codes.csv"
# 每日复盘要求此前 120 日，且要再往前 20 日算全市场涨幅；多留的是给中途停牌的余量
KEEP_DAYS, BACKFILL = 170, 165
BAR_COLS = [
    "date",
    "market",
    "code",
    "name",
    "prev_close",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
]
LEDGER_COLS = [
    "signal_date",
    "rule",
    "version",
    "code",
    "name",
    "entry",
    "entry_date",
    "entry_price",
    "status",
    "r1",
    "r3",
    "r5",
    "recorded",
]
OUTCOMES = (1, 3, 5)
RULES = {
    "A": {
        "name": "打板接力",
        "signal": "昨天涨停，今天再次触及涨停价，且不是一字板",
        "entry": "当天涨停价",
        "exit": "次日收盘",
        "main": 1,
        "flag": "sig_a",
        "source": "流传的“二板定龙头”“只做追高、打板”说法",
    },
    "B": {
        "name": "回调低吸",
        "signal": "行业内成交额前 3、20 日均额不低于 10 亿元的股票，20 日内涨过 30% 且有过涨停，见高点后第一次回到 10 日均线",
        "entry": "次日开盘价",
        "exit": "持有 5 个交易日后收盘",
        "main": 5,
        "flag": "sig_b",
        "source": "第三方对交易猿 2021 年实盘帖的归纳",
    },
    "C": {
        "name": "断板博弈",
        "signal": "连续涨停至少 2 天后，今天没有涨停也没有跌停",
        "entry": "次日开盘价",
        "exit": "再下一日收盘",
        "main": 1,
        "flag": "sig_c",
        "source": "“龙头首阴”“断板反包”讲法里断板后低吸的一种",
    },
    "D": {
        "name": "反包确认",
        "signal": "连续涨停至少 2 天后断板，两天内重新涨停并收复最后一个涨停日的收盘价",
        "entry": "次日开盘价",
        "exit": "再下一日收盘",
        "main": 1,
        "flag": "sig_d",
        "source": "“断板反包”讲法里等反包确认后再进的一种",
    },
}


def _stocks(records: pd.DataFrame) -> pd.DataFrame:
    frame = breadth.filter_a_shares(records)
    for column in ("open", "high"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.loc[
        frame["market"].isin(["sh", "sz"])
        & frame["open"].gt(0)
        & frame["high"].gt(0)
        & frame["low"].gt(0)
    ]
    return frame[BAR_COLS]


def _fetch(day: str, retries: int) -> pd.DataFrame:
    error: Exception | None = None
    for _ in range(retries):
        try:
            return _stocks(breadth.tdx_daily_package(day))
        except Exception as exc:  # 当天的包未发布或下载失败
            error = exc
    raise RuntimeError(f"failed to fetch TDX package for {day}: {error}") from error


def collect(
    asof: str, cache_dir: Path = DEFAULT_CACHE, workers: int = 3, retries: int = 3
) -> pd.DataFrame:
    cache_dir = Path(cache_dir)
    path = cache_dir / "bars.parquet"
    cached = pd.read_parquet(path) if path.is_file() else pd.DataFrame(columns=BAR_COLS)
    cached = cached.loc[cached["date"] <= asof]
    calendar = [d.date().isoformat() for d in breadth._trading_dates(asof)]
    if not calendar or calendar[-1] != asof:
        raise RuntimeError(f"{asof} is not the latest closed trading date in the calendar")
    have = set(cached["date"].unique())
    missing = [d for d in calendar[-BACKFILL:] if d not in have]
    parts = [cached]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        parts += list(pool.map(lambda d: _fetch(d, retries), missing))
    bars = pd.concat([p for p in parts if len(p)], ignore_index=True)
    bars = bars.drop_duplicates(["date", "market", "code"], keep="last")
    keep = sorted(bars["date"].unique())[-KEEP_DAYS:]
    bars = (
        bars.loc[bars["date"] >= keep[0]]
        .sort_values(["date", "market", "code"])
        .reset_index(drop=True)
    )
    if bars["date"].max() != asof or set(calendar[-BACKFILL:]) - set(bars["date"].unique()):
        raise RuntimeError("daily bar cache is incomplete")
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".parquet", delete=False) as stream:
        temporary = stream.name
    bars.to_parquet(temporary)
    os.replace(temporary, path)
    return bars


def _frames(bars: pd.DataFrame) -> list[pd.DataFrame]:
    d = pd.DataFrame(
        {
            "date": bars["date"],
            "code": bars["market"] + "." + bars["code"],
            "open": bars["open"],
            "high": bars["high"],
            "low": bars["low"],
            "close": bars["close"],
            "preclose": bars["prev_close"],
            "volume": bars["volume"],
            "amount": bars["amount"],
            "tradestatus": 1,
            "isST": bars["name"].str.upper().str.contains("ST").astype(int),
        }
    )
    return [g for _, g in d.groupby("code", sort=True)]


def select(bars: pd.DataFrame, industry: pd.DataFrame, asof: str) -> pd.DataFrame:
    """asof 当天按四条规则选出的股票；bars 须含 asof 之前足够长的日线。"""
    rows = styles.signals_from_frames(_frames(bars))
    rows = rows[(rows.date == asof) & rows.eligible].copy()
    rows["six"] = rows.code.str[-6:]
    valid = industry.loc[industry["start"] <= asof].groupby("code").tail(1).set_index("code")
    rows["l2"] = rows.six.map(valid["ind"].astype(str).str[:4])
    rows["industry"] = rows.six.map(valid["l2"]) if "l2" in valid else None
    rows = styles.add_capacity(rows)
    names = bars[bars.date == asof].set_index("code")["name"]
    rows["stock_name"] = rows.six.map(names)
    return rows


def _row(r: Any) -> dict[str, Any]:
    return {
        "code": r.six,
        "name": r.stock_name,
        "industry": r.industry if isinstance(r.industry, str) else None,
        "close": round(float(r.close), 2),
        "pct": round(float(r.ret) * 100, 2),
        "streak": int(r.streak),
        "prev_streak": int(r.prev_streak),
        "sealed": bool(r.limit),
        "limit_price": round(float(r.limit_price), 2),
    }


def outcomes(bars: pd.DataFrame, code: str, signal_date: str, rule: str) -> dict[str, Any]:
    """按回测同一口径回填：A 当天涨停价买入，其余次日开盘买入；r_k 为买入日后第 k 个交易日收盘。"""
    g = bars[bars.code == code].sort_values("date").reset_index(drop=True)
    hit = g.index[g.date == signal_date]
    if not len(hit):
        return {}
    i = int(hit[0])
    days = sorted(bars.date.unique())
    pos = {d: k for k, d in enumerate(days)}
    adj = np.cumprod((g.close / g.prev_close).to_numpy(float))
    scale = adj / g.close.to_numpy(float)
    if rule == "A":
        up, _ = styles.limit_prices(g.prev_close[i], styles.limit_pct(f"x.{code}", signal_date))
        e, price = i, up
    else:
        e = i + 1
        if pos[signal_date] + 1 >= len(days):
            return {}
        if e >= len(g) or pos[g.date[e]] != pos[signal_date] + 1:
            return {"status": "次日停牌"}
        up, _ = styles.limit_prices(g.prev_close[e], styles.limit_pct(f"x.{code}", g.date[e]))
        price = float(g.open[e])
        if price >= up - styles.EPS:
            return {"status": "开盘涨停买不到", "entry_date": g.date[e]}
    out: dict[str, Any] = {
        "status": "已买入",
        "entry_date": g.date[e],
        "entry_price": round(float(price), 2),
    }
    for k in OUTCOMES:
        if e + k < len(g) and pos[g.date[e + k]] - pos[g.date[e]] <= k + 10:
            out[f"r{k}"] = round(float(adj[e + k] / (price * scale[e]) - 1), 5)
    return out


def update_ledger(
    ledger: pd.DataFrame,
    picks: pd.DataFrame,
    bars: pd.DataFrame,
    asof: str,
    recorded: str | None = None,
) -> pd.DataFrame:
    """追加当天的选股（已有的 信号日+规则+版本+代码 不重复写入），再回填还没有结果的行。"""
    ledger = ledger.reindex(columns=LEDGER_COLS).astype(object)
    have = set(zip(ledger.signal_date, ledger.rule, ledger.version, ledger.code, strict=True))
    new = []
    for key, rule in RULES.items():
        for r in picks[picks[rule["flag"]]].itertuples():
            if (asof, key, styles.VERSION, r.six) not in have:
                new.append(
                    {
                        "signal_date": asof,
                        "rule": key,
                        "version": styles.VERSION,
                        "code": r.six,
                        "name": r.stock_name,
                        "entry": rule["entry"],
                        # 写入账本的那次任务的日期；晚于信号日即事后补记
                        "recorded": recorded or asof,
                    }
                )
    if new:
        ledger = pd.concat(
            [ledger, pd.DataFrame(new, columns=LEDGER_COLS).astype(object)], ignore_index=True
        )
    first = bars.date.min()
    for idx in ledger.index:
        row = ledger.loc[idx]
        if row.signal_date < first or (
            pd.notna(row.r5) or row.status in ("次日停牌", "开盘涨停买不到")
        ):
            continue
        for name, value in outcomes(bars, row.code, row.signal_date, row.rule).items():
            if pd.isna(ledger.at[idx, name]):
                ledger.at[idx, name] = value
    return ledger.sort_values(["signal_date", "rule", "code"]).reset_index(drop=True)


def missed_sessions(
    ledger: pd.DataFrame, bars: pd.DataFrame, asof: str, cap: int = 20
) -> list[str]:
    """账本最后一个信号日之后、asof 之前没有记录的交易日（某天任务没跑成时补记）；空账本不回补。"""
    if ledger.empty:
        return []
    last = str(ledger.signal_date.max())
    days = sorted(d for d in bars.date.unique() if last < d < asof)
    return days[-cap:]


def ledger_stats(ledger: pd.DataFrame, key: str) -> dict[str, Any]:
    rule = RULES[key]
    rows = ledger[(ledger.rule == key) & (ledger.version == styles.VERSION)]
    col = f"r{rule['main']}"
    done = pd.to_numeric(rows.loc[rows.status == "已买入", col], errors="coerce").dropna()
    return {
        "since": rows.signal_date.min() if len(rows) else None,
        "picked": int(len(rows)),
        "late": int(
            (
                rows.recorded.fillna(rows.signal_date).astype(str) > rows.signal_date.astype(str)
            ).sum()
        ),
        "unbuyable": int(rows.status.isin(["次日停牌", "开盘涨停买不到"]).sum()),
        "completed": int(len(done)),
        "win_rate_net": round(float((done - styles.COST > 0).mean()), 4) if len(done) else None,
        "mean_net": round(float((done - styles.COST).mean()), 5) if len(done) else None,
    }


def _backtest(result: dict[str, Any], key: str) -> dict[str, Any]:
    t = result["tests"][key]
    return {
        "range": result["range"],
        "verdict": t["verdict"],
        "passed": t["verdict"] == "可以参与",
        "trades": t["trades"],
        "days": t["excess"]["n"],
        "win_rate_net": round(t["win_rate_net"], 4),
        "excess_mean": round(t["excess"]["point"], 5),
        "excess_ci": [round(x, 5) for x in t["excess"]["ci"]],
        "net_mean": round(t["net"]["point"], 5),
        "net_segments": [round(x, 5) for x in t["net"]["segments"]],
    }


def _load(path: Path | None) -> dict[str, Any]:
    if not path or not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if np.isfinite(out) else None


def context(market: dict[str, Any], lhb: dict[str, Any], asof: str) -> dict[str, Any]:
    """当天盘后已发布的涨停原因、封板和龙虎榜数据，按股票整理；日期对不上的一律不用。

    只是把数据源给出的事实摆出来，不打分：这些量和之后涨跌的关系没有检验过。
    """
    pools = market.get("limit_pools") or {}
    if market.get("asof") != asof or str(pools.get("date", "")) != asof.replace("-", ""):
        pools = {}
    sealed = pools.get("zt_rows") or []
    tags: dict[str, list[str]] = {}
    by_industry: dict[str, int] = {}
    for row in sealed:
        for tag in dict.fromkeys(t.strip() for t in str(row.get("reason") or "").split("+")):
            if tag:
                tags.setdefault(tag, []).append(str(row.get("name") or row.get("code")))
        if row.get("industry"):
            by_industry[row["industry"]] = by_industry.get(row["industry"], 0) + 1
    ratios = [
        r["seal_fund"] / r["amount"]
        for r in sealed
        if _num(r.get("seal_fund")) is not None and (_num(r.get("amount")) or 0) > 0
    ]
    by_list: dict[tuple[str, str], dict[str, Any]] = {}
    if lhb.get("asof") == asof:
        for seat in lhb.get("seats") or []:
            for trade in seat.get("trades") or []:
                amount = _num(trade.get("amount"))
                if amount is None or trade.get("side") not in ("in", "out"):
                    continue
                which = "multi" if trade.get("list") == "multi" else "single"
                item = by_list.setdefault(
                    (str(trade.get("code")), which),
                    {"list": which, "buy": 0.0, "sell": 0.0, "inst_net": 0.0, "named": []},
                )
                sign = 1 if trade["side"] == "in" else -1
                item["buy" if sign > 0 else "sell"] += amount
                if seat.get("kind") == "institution":
                    item["inst_net"] += sign * amount
                elif seat.get("alias"):
                    item["named"].append(
                        {"alias": seat["alias"], "side": trade["side"], "amount": round(amount)}
                    )
    # 同一只股票可能同时上当日榜和多日榜，两张榜的时间段重叠，不能相加：有当日榜就只用当日榜。
    seats = {code: item for (code, which), item in by_list.items() if which == "multi"}
    seats.update({code: item for (code, which), item in by_list.items() if which == "single"})
    board = (market.get("hot") if market.get("asof") == asof else None) or {}
    sources = market.get("sources") or {}
    fetched = next(
        (
            (sources.get(key) or {}).get("fetched_at")
            for key in ("hot_ths", "hot_eastmoney")
            if (sources.get(key) or {}).get("fetched_at")
        ),
        None,
    )
    try:
        hot_at = (
            datetime.fromisoformat(str(fetched or market.get("generated_at")))
            .astimezone(ZoneInfo("Asia/Shanghai"))
            .strftime("%Y-%m-%d %H:%M")
        )
    except ValueError:
        hot_at = None
    hot = {
        key: {str(r.get("code")): r.get("rank") for r in board.get(key) or []}
        for key in ("ths", "eastmoney")
    }
    stocks: dict[str, dict[str, Any]] = {}
    for pool, rows in (("涨停", sealed), ("炸板", pools.get("zb_rows") or [])):
        for row in rows:
            amount, fund = _num(row.get("amount")), _num(row.get("seal_fund"))
            own = [t.strip() for t in str(row.get("reason") or "").split("+") if t.strip()]
            stocks[str(row.get("code"))] = {
                "pool": pool,
                "reason": own,
                "themes": sorted(
                    (
                        {
                            "tag": t,
                            "n": len(tags.get(t, [])),
                            "peers": [n for n in tags.get(t, []) if n != row.get("name")][:6],
                        }
                        for t in dict.fromkeys(own)
                    ),
                    key=lambda x: -x["n"],
                ),
                "industry": row.get("industry"),
                "industry_sealed": by_industry.get(row.get("industry"), 0),
                "days": row.get("zt_days"),
                "boards": row.get("zt_ct"),
                "first_seal": row.get("first_seal"),
                "last_seal": row.get("last_seal"),
                "break_times": row.get("break_times"),
                "seal_fund": fund,
                "seal_ratio": round(fund / amount, 4) if fund is not None and amount else None,
                "amount": amount,
                "turnover": _num(row.get("turnover")),
            }
    for code, item in seats.items():
        item["named"].sort(key=lambda x: -x["amount"])
        stocks.setdefault(code, {})["lhb"] = {
            "list": item["list"],
            "buy": round(item["buy"]),
            "sell": round(item["sell"]),
            "net": round(item["buy"] - item["sell"]),
            "inst_net": round(item["inst_net"]),
            "named": item["named"][:8],
        }
    for key, ranks in hot.items():
        for code, rank in ranks.items():
            if rank is not None:
                stocks.setdefault(code, {})[f"hot_{key}"] = int(rank)
                # 人气榜是采集那一刻的名次，不是收盘时点的，带上采集时间。
                stocks[code]["hot_at"] = hot_at
    day = None
    if pools:
        day = {
            "sealed": len(sealed),
            "broken": len(pools.get("zb_rows") or []),
            "break_rate": _num(pools.get("break_rate")),
            "seal_ratio_median": round(float(np.median(ratios)), 4) if ratios else None,
            "themes": [
                {"tag": t, "n": len(v), "names": v[:8]}
                for t, v in sorted(tags.items(), key=lambda kv: -len(kv[1]))[:12]
                if len(v) >= 2
            ],
            "lhb": lhb.get("asof") == asof,
        }
    return {"day": day, "stocks": stocks}


def build(
    picks: pd.DataFrame,
    ledger: pd.DataFrame,
    result: dict[str, Any],
    asof: str,
    ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ctx = ctx or {"day": None, "stocks": {}}
    rules = []
    for key, rule in RULES.items():
        chosen = picks[picks[rule["flag"]]].sort_values(["prev_streak", "amt20"], ascending=False)
        recent = ledger[(ledger.rule == key) & (ledger.signal_date < asof)].tail(40)
        rules.append(
            {
                "key": key,
                **{k: rule[k] for k in ("name", "signal", "entry", "exit", "main", "source")},
                "backtest": _backtest(result, key),
                "forward": ledger_stats(ledger, key),
                "picks": [
                    {**_row(r), "context": ctx["stocks"].get(r.six)} for r in chosen.itertuples()
                ],
                "recent": json.loads(
                    recent.astype(object).where(recent.notna(), None).to_json(orient="records")
                ),
            }
        )
    return {
        "schema": SCHEMA,
        "version": styles.VERSION,
        "asof": asof,
        "evidence_level": "failed_validation",
        "cost": styles.COST,
        "note": "按规则选出的记录，不是买入建议。四条规则的历史检验都没有通过“可以参与”的门槛。"
        "规则只用日线，封板时间、封单和分时承接不在其中。",
        "context_note": "涨停原因是东方财富给出的归类，不是因果证明；封单、龙虎榜等只是当天的事实，"
        "和之后涨跌的关系没有检验过。",
        "day": ctx["day"],
        "rules": rules,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asof", required=True)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--previous", type=Path, help="上一份留存账本；不存在时从空账本开始")
    parser.add_argument("--out", type=Path, default=Path("out/styles"))
    parser.add_argument(
        "--market", type=Path, help="当天的 market_latest.json，取涨停原因和封板数据"
    )
    parser.add_argument("--lhb", type=Path, help="当天的 lhb_seats_latest.json，取龙虎榜席位")
    args = parser.parse_args(argv)
    bars = collect(args.asof, args.cache_dir)
    industry = pd.read_csv(IND_HISTORY, dtype=str).merge(
        pd.read_csv(IND_CODES, dtype=str), on="ind", how="left"
    )
    industry = industry.sort_values(["code", "start"])
    picks = select(bars, industry, args.asof)
    previous = (
        pd.read_csv(args.previous, dtype=str)
        if args.previous and args.previous.is_file()
        else pd.DataFrame(columns=LEDGER_COLS)
    )
    for column in ("entry_price", "r1", "r3", "r5"):
        previous[column] = pd.to_numeric(previous[column], errors="coerce")
    # 写入日期取实际运行的上海日期：第二天才补跑的也算补记
    today = max(args.asof, datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d"))
    ledger = previous
    for day in missed_sessions(previous, bars, args.asof):
        earlier = bars[bars.date <= day]
        ledger = update_ledger(ledger, select(earlier, industry, day), earlier, day, today)
        print(f"补记 {day}")
    ledger = update_ledger(ledger, picks, bars, args.asof, today)
    payload = build(
        picks,
        ledger,
        json.loads(RESULT.read_text(encoding="utf-8")),
        args.asof,
        context(_load(args.market), _load(args.lhb), args.asof),
    )
    args.out.mkdir(parents=True, exist_ok=True)
    ledger.to_csv(args.out / "style_picks_ledger.csv", index=False)
    (args.out / "style_picks_latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"{args.asof}: " + " ".join(f"{r['key']}={len(r['picks'])}" for r in payload["rules"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
