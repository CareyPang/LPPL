from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import pandas as pd

from . import a500_pe

LOOKBACK_DAYS = 750
MIN_PERIODS = 500
PERCENTILE_THRESHOLD = 0.90
EVENT_GAP_DAYS = 20
EVENT_START_DATE = "2007-01-01"
FORWARD_DAYS = 250
RETURN_DAYS = (120, 250)
DEFAULT_OUT = Path("out/bottom")
ERP_SOURCE = "ak.stock_ebs_lg"
PBN_SOURCE = 'ak.stock_a_below_net_asset_statistics(symbol="全部A股")'
RULE = (
    "以 ak.stock_ebs_lg 的交易日为准，破净股占比按日期去重并向前填充；"
    "股债利差和破净股占比分别使用含当日的过去 750 个交易日滚动秩分位（至少 500 日）；"
    "两项分位均不低于 90% 时记为信号日，前 20 个交易日无信号才计为独立事件，"
    "仅统计 2007-01-01 起的事件；事件后最低取之后 1–250 个交易日沪深300收盘价的最低值，"
    "并计算第 120/250 个交易日收益；下跌日基准为沪深300较 20 个交易日前下跌且之后 250 日可用的交易日。"
)
NOTES = (
    "历史回测",
    "2011–2013 熊市中提前约一年触发，之后再跌 12–18%",
)
# A 股历次标志性底部及对应破净峰值（供破净率历史对比表从真实序列中抽取，不臆造数值）
PBN_MILESTONES: tuple[tuple[str, str, float], ...] = (
    ("2005 998点当日", "2005-06-06", 998.23),
    ("2005 历史破净峰值", "2005-07-19", 1004.08),
    ("2008 1664点当日", "2008-10-28", 1664.93),
    ("2008 阶段破净峰值", "2008-11-05", 1760.61),
    ("2013 1849点当日", "2013-06-25", 1849.65),
    ("2016 2638点当日", "2016-01-27", 2638.30),
    ("2018 阶段破净峰值", "2018-10-19", 2449.20),
    ("2019 2440点当日", "2019-01-04", 2440.91),
    ("2020 2646点当日", "2020-03-19", 2646.80),
    ("2022 2863点当日", "2022-04-27", 2863.65),
    ("2024-02 2635点当日", "2024-02-05", 2635.09),
    ("2024-02 阶段破净峰值", "2024-02-07", 2829.70),
    ("2024-09 2689点当日", "2024-09-18", 2689.70),
    ("2025-04 关税低点", "2025-04-07", 3096.58),
)
PBN_DEFINITION = (
    "乐咕乐股统计市净率 0 < PB < 1 的股票数量及占比："
    "负净资产（PB ≤ 0，资不抵债）不计入破净分子，但保留在分母总家数内；"
    "「全部A股」口径为沪深两市全部 A 股（包含 ST/*ST 股票，不含北交所）。"
)


def _numeric(values: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(values):
        return pd.to_numeric(values, errors="coerce")
    text = values.astype("string").str.strip().str.replace(",", "", regex=False)
    text = text.str.replace("%", "", regex=False)
    return pd.to_numeric(text, errors="coerce")


def _dated_series(
    frame: pd.DataFrame, date_column: str, value_column: str, name: str
) -> pd.Series:
    missing = [column for column in (date_column, value_column) if column not in frame]
    if missing:
        raise ValueError(f"数据缺少列: {', '.join(missing)}")
    dates = pd.to_datetime(frame[date_column], errors="coerce")
    values = _numeric(frame[value_column])
    rows = pd.DataFrame({"date": dates, name: values}).dropna(subset=["date"])
    rows = rows.sort_values("date", kind="stable").drop_duplicates("date", keep="last")
    return rows.set_index("date")[name].sort_index()


def compute_series(ebs: pd.DataFrame, pbn: pd.DataFrame) -> pd.DataFrame:
    """Align the source frames and compute past-only rolling percentiles and signals."""
    erp = _dated_series(ebs, "日期", "股债利差", "erp")
    close = _dated_series(ebs, "日期", "沪深300指数", "close").reindex(erp.index)
    pbn_ratio = _dated_series(
        pbn, "date", "below_net_asset_ratio", "pbn_ratio"
    )
    for source, values in ((ERP_SOURCE, erp), (PBN_SOURCE, pbn_ratio)):
        count = int(values.count())
        if count < MIN_PERIODS:
            raise ValueError(
                f"{source} has only {count} non-null values; requires {MIN_PERIODS}"
            )
    pbn_aligned = (
        pbn_ratio.reindex(pbn_ratio.index.union(erp.index))
        .sort_index()
        .ffill()
        .reindex(erp.index)
    )
    erp_pct = erp.rolling(LOOKBACK_DAYS, min_periods=MIN_PERIODS).rank(pct=True)
    pbn_pct = pbn_aligned.rolling(LOOKBACK_DAYS, min_periods=MIN_PERIODS).rank(
        pct=True
    )
    signal = (erp_pct >= PERCENTILE_THRESHOLD) & (
        pbn_pct >= PERCENTILE_THRESHOLD
    )
    return pd.DataFrame(
        {
            "erp": erp,
            "erp_pct": erp_pct,
            "pbn_ratio": pbn_aligned,
            "pbn_pct": pbn_pct,
            "close": close,
            "signal": signal.fillna(False).astype(bool),
        },
        index=erp.index,
    )


def _finite(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _ratio_return(base: object, target: object) -> float | None:
    start, end = _finite(base), _finite(target)
    if start is None or end is None or start <= 0:
        return None
    return end / start - 1


def _median(values: list[float]) -> float | None:
    return float(pd.Series(values, dtype="float64").median()) if values else None


def _json_safe(value: object) -> object:
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, (float,)):
        return round(value, 4) if math.isfinite(value) else None
    if hasattr(value, "item"):
        return _json_safe(value.item())
    return value


def _int_or_none(value: object) -> int | None:
    number = _finite(value)
    return int(round(number)) if number is not None else None


def build_pbn_table(pbn: pd.DataFrame, ebs: pd.DataFrame | None = None) -> dict:
    """从乐咕全历史破净序列汇总最新破净率、全历史分位、近 20 日明细与历次大底对照表。"""
    if pbn is None or pbn.empty or "date" not in pbn or "below_net_asset_ratio" not in pbn:
        return {
            "definition": PBN_DEFINITION,
            "latest": None,
            "stats": None,
            "recent_20": [],
            "milestones": [],
        }
    frame = pd.DataFrame(
        {
            "date": pd.to_datetime(pbn["date"], errors="coerce"),
            "ratio": _numeric(pbn["below_net_asset_ratio"]),
            "below_net_asset": (
                _numeric(pbn["below_net_asset"]) if "below_net_asset" in pbn else pd.NA
            ),
            "total_company": (
                _numeric(pbn["total_company"]) if "total_company" in pbn else pd.NA
            ),
        }
    ).dropna(subset=["date", "ratio"])
    if frame.empty:
        return {
            "definition": PBN_DEFINITION,
            "latest": None,
            "stats": None,
            "recent_20": [],
            "milestones": [],
        }
    frame = (
        frame.sort_values("date", kind="stable")
        .drop_duplicates("date", keep="last")
        .reset_index(drop=True)
    )
    frame["d"] = frame["date"].dt.strftime("%Y-%m-%d")

    erp_map: dict[str, float] = {}
    if ebs is not None and not ebs.empty and "日期" in ebs and "股债利差" in ebs:
        erp_series = _dated_series(ebs, "日期", "股债利差", "erp").dropna()
        erp_map = {day.date().isoformat(): float(val) for day, val in erp_series.items()}

    ratios = frame["ratio"]
    last = frame.iloc[-1]
    last_ratio = float(last["ratio"])
    last_date = last["date"]
    cut_5y = last_date - pd.DateOffset(years=5)
    sub_5y = frame.loc[frame["date"] >= cut_5y, "ratio"]
    sub_3y = ratios.tail(LOOKBACK_DAYS)
    max_idx = int(ratios.idxmax())
    max_row = frame.loc[max_idx]

    latest = {
        "date": last["d"],
        "below_net_asset": _int_or_none(last["below_net_asset"]),
        "total_company": _int_or_none(last["total_company"]),
        "ratio": _finite(last_ratio),
        "pct_all": _finite(float((ratios <= last_ratio).mean())),
        "pct_5y": _finite(float((sub_5y <= last_ratio).mean())) if len(sub_5y) else None,
        "pct_3y": _finite(float((sub_3y <= last_ratio).mean())) if len(sub_3y) else None,
        "erp": _finite(erp_map.get(last["d"])),
    }
    stats = {
        "since": frame.iloc[0]["d"],
        "n_days": int(len(frame)),
        "median": _finite(float(ratios.median())),
        "p90": _finite(float(ratios.quantile(0.90))),
        "p95": _finite(float(ratios.quantile(0.95))),
        "max_ratio": _finite(float(max_row["ratio"])),
        "max_date": max_row["d"],
    }
    recent_20 = [
        {
            "date": row["d"],
            "below_net_asset": _int_or_none(row["below_net_asset"]),
            "total_company": _int_or_none(row["total_company"]),
            "ratio": _finite(row["ratio"]),
            "erp": _finite(erp_map.get(row["d"])),
        }
        for _, row in frame.tail(20).iloc[::-1].iterrows()
    ]
    by_date = frame.set_index("d").to_dict("index")
    milestones = []
    for label, day_str, sh_point in PBN_MILESTONES:
        row = by_date.get(day_str)
        if not row:
            continue
        ratio = float(row["ratio"])
        milestones.append(
            {
                "label": label,
                "date": day_str,
                "sh_point": sh_point,
                "below_net_asset": _int_or_none(row["below_net_asset"]),
                "total_company": _int_or_none(row["total_company"]),
                "ratio": _finite(ratio),
                "pct_all": _finite(float((ratios <= ratio).mean())),
                "erp": _finite(erp_map.get(day_str)),
            }
        )
    return {
        "definition": PBN_DEFINITION,
        "latest": latest,
        "stats": stats,
        "recent_20": recent_20,
        "milestones": milestones,
    }


def extract_bond_yields(
    rates: pd.DataFrame | None, source: str = "ak.bond_zh_us_rate"
) -> dict | None:
    """提取最新中国/美国 10 年期国债收益率及中美 10Y 利差（单位：bp）。"""
    if rates is None or rates.empty:
        return None
    try:
        cn_series = _source_series(rates, ("日期", "date"), "中国国债收益率10年").dropna()
    except ValueError:
        return None
    if cn_series.empty:
        return None
    cn_date = cn_series.index[-1].date().isoformat()
    cn_val = _finite(cn_series.iloc[-1])
    if cn_val is None:
        return None
    us_val: float | None = None
    us_date: str | None = None
    if "美国国债收益率10年" in rates:
        us_series = _source_series(rates, ("日期", "date"), "美国国债收益率10年").dropna()
        if not us_series.empty:
            us_date = us_series.index[-1].date().isoformat()
            us_val = _finite(us_series.iloc[-1])
    spread_bp = round((cn_val - us_val) * 100.0, 1) if us_val is not None else None
    return {
        "date": cn_date,
        "cn_10y": round(cn_val, 4),
        "us_10y": round(us_val, 4) if us_val is not None else None,
        "us_date": us_date,
        "spread_bp": spread_bp,
        "source": source,
    }


def _fetch_bond_yields(ak) -> dict | None:
    for name in ("bond_zh_us_rate", "bond_zh_us_yield_em"):
        fetcher = getattr(ak, name, None)
        if fetcher is None:
            continue
        start = (pd.Timestamp.today() - pd.Timedelta(days=120)).strftime("%Y%m%d")
        rates = fetcher(start_date=start)
        result = extract_bond_yields(rates, source=f"ak.{name}")
        if result is not None:
            return result
    return None


def compute_bottom_signal(ebs: pd.DataFrame, pbn: pd.DataFrame) -> dict:
    series = compute_series(ebs, pbn)
    dates = series.index
    closes = series["close"].tolist()
    signals = series["signal"].tolist()
    event_indices = [
        index
        for index, (day, is_signal) in enumerate(zip(dates, signals, strict=True))
        if is_signal
        and day >= pd.Timestamp(EVENT_START_DATE)
        and not any(signals[max(0, index - EVENT_GAP_DAYS) : index])
    ]

    def outcome(index: int) -> dict:
        base = closes[index]
        future_end = min(index + FORWARD_DAYS + 1, len(closes))
        future_indices = [
            future_index
            for future_index in range(index + 1, future_end)
            if _finite(closes[future_index]) is not None
        ]
        post_min_index = (
            min(future_indices, key=lambda future_index: closes[future_index])
            if future_indices
            else None
        )
        returns = {
            f"ret_{days}": (
                _ratio_return(base, closes[index + days])
                if index + days < len(closes)
                else None
            )
            for days in RETURN_DAYS
        }
        return {
            "post_min": (
                _ratio_return(base, closes[post_min_index])
                if post_min_index is not None
                else None
            ),
            "post_min_date": (
                dates[post_min_index].date().isoformat()
                if post_min_index is not None
                else None
            ),
            "post_min_complete": index + FORWARD_DAYS < len(closes),
            **returns,
        }

    events = []
    for index in event_indices:
        row = series.iloc[index]
        events.append(
            {
                "date": dates[index].date().isoformat(),
                "erp": _finite(row["erp"]),
                "erp_pct": _finite(row["erp_pct"]),
                "pbn_ratio": _finite(row["pbn_ratio"]),
                "pbn_pct": _finite(row["pbn_pct"]),
                **outcome(index),
            }
        )

    with_250 = [event["ret_250"] for event in events if event["ret_250"] is not None]
    post_mins = [
        event["post_min"]
        for event in events
        if event["ret_250"] is not None and event["post_min"] is not None
    ]
    up_250 = sum(value > 0 for value in with_250)
    summary = {
        "n_events": len(events),
        "n_with_250d": len(with_250),
        "n_up_250": up_250,
        "share_up_250": up_250 / len(with_250) if with_250 else None,
        "median_ret_250": _median(with_250),
        "median_post_min": _median(post_mins),
    }

    baseline_returns, baseline_post_mins = [], []
    for index, day in enumerate(dates):
        if day < pd.Timestamp(EVENT_START_DATE) or index < 20 or index + 250 >= len(closes):
            continue
        down_20d = _ratio_return(closes[index - 20], closes[index])
        ret_250 = _ratio_return(closes[index], closes[index + 250])
        if down_20d is None or down_20d >= 0 or ret_250 is None:
            continue
        baseline_returns.append(ret_250)
        baseline_post_min = outcome(index)["post_min"]
        if baseline_post_min is not None:
            baseline_post_mins.append(baseline_post_min)
    baseline = {
        "n_days": len(baseline_returns),
        "share_up_250": (
            sum(value > 0 for value in baseline_returns) / len(baseline_returns)
            if baseline_returns
            else None
        ),
        "median_ret_250": _median(baseline_returns),
        "median_post_min": _median(baseline_post_mins),
    }

    latest = series.iloc[-1] if len(series) else None
    payload = {
        "asof": dates[-1].date().isoformat() if len(dates) else None,
        "rule": RULE,
        "current": {
            "date": dates[-1].date().isoformat() if len(dates) else None,
            "erp": _finite(latest["erp"]) if latest is not None else None,
            "erp_pct": _finite(latest["erp_pct"]) if latest is not None else None,
            "pbn_ratio": _finite(latest["pbn_ratio"]) if latest is not None else None,
            "pbn_pct": _finite(latest["pbn_pct"]) if latest is not None else None,
            "signal": bool(latest["signal"]) if latest is not None else False,
            "last_event_date": events[-1]["date"] if events else None,
        },
        "events": events,
        "summary": summary,
        "baseline": baseline,
        "notes": [*NOTES[:1], f"样本只有 {len(events)} 次", *NOTES[1:]],
        "sources": {
            "erp_and_close": ERP_SOURCE,
            "pbn_ratio": PBN_SOURCE,
        },
        "pbn_table": build_pbn_table(pbn, ebs),
    }
    return _json_safe(payload)


def _source_series(
    frame: pd.DataFrame, date_columns: tuple[str, ...], value_column: str
) -> pd.Series:
    date_column = next((column for column in date_columns if column in frame), None)
    if date_column is None or value_column not in frame:
        raise ValueError(f"数据缺少日期列或 {value_column}")
    values = pd.DataFrame(
        {
            "date": pd.to_datetime(frame[date_column], errors="coerce"),
            "value": _numeric(frame[value_column]),
        }
    ).dropna(subset=["date"])
    values["date"] = values["date"].dt.normalize()
    return (
        values.sort_values("date", kind="stable")
        .drop_duplicates("date", keep="last")
        .set_index("date")["value"]
        .sort_index()
    )


def _a500_payload(ak, pbn: pd.DataFrame, history: pd.DataFrame) -> dict:
    pe = pd.to_numeric(history["pe_ttm"], errors="coerce").replace(0, float("nan"))
    pe = pe.dropna()
    yield_source = "bond_zh_us_rate"
    yield_fetcher = getattr(ak, yield_source, None)
    if yield_fetcher is None:
        yield_source = "bond_zh_us_yield_em"
        yield_fetcher = getattr(ak, yield_source, None)
    if yield_fetcher is None:
        raise AttributeError("AkShare 缺少中国国债收益率数据接口")
    rates = yield_fetcher(start_date="20050101")
    y10 = _source_series(rates, ("日期", "date"), "中国国债收益率10年")
    y10 = (
        y10.reindex(y10.index.union(pe.index))
        .sort_index()
        .ffill()
        .reindex(pe.index)
    )
    index_source = "stock_zh_index_daily"
    index_fetcher = getattr(ak, index_source, None)
    if index_fetcher is None:
        index_source = "index_zh_daily_sina"
        index_fetcher = getattr(ak, index_source, None)
    if index_fetcher is None:
        raise AttributeError("AkShare 缺少中证A500指数日线数据接口")
    index = index_fetcher(symbol="sh000510")
    close = _source_series(index, ("date", "日期"), "close").reindex(pe.index)
    erp = 1.0 / pe - y10 / 100.0
    frame = pd.DataFrame(
        {
            "日期": pe.index,
            "股债利差": erp.to_numpy(),
            "沪深300指数": close.to_numpy(),
        }
    ).replace([float("inf"), float("-inf")], float("nan"))
    frame = frame.dropna(subset=["股债利差", "沪深300指数"])
    result = compute_bottom_signal(frame, pbn)
    result["rule"] = result["rule"].replace(
        "以 ak.stock_ebs_lg 的交易日为准",
        "以中证A500成分股合成滚动市盈率（1/PE_TTM − 10年国债收益率）可用日期为准",
    ).replace("沪深300", "中证A500")
    result["notes"].append("成分股按当前名单回溯，2005 年只有 179 只有数据")
    result["sources"] = {
        "erp": (
            "中证A500 成分股合成滚动市盈率（东财 RPT_VALUEANALYSIS_DET 日更；"
            f"2026-11-13 前为研究重建）与 10 年国债收益率 ak.{yield_source}"
        ),
        "close": f"ak.{index_source}(sh000510)",
        "pbn_ratio": PBN_SOURCE,
    }
    return result


def _add_a500(
    payload: dict, ak, pbn: pd.DataFrame, history_path: Path | None, output_path: Path | None
) -> dict:
    try:
        history = a500_pe.load_history(history_path)
        codes = a500_pe.constituents()
        if not codes:
            raise ValueError("未能读取中证A500成分股")
        rows, fetch_failed = a500_pe.fetch_recent_many(codes)
        updated = a500_pe.update(history, len(codes), rows)
        if output_path is not None:
            a500_pe.write_history(updated, output_path)
        result = _a500_payload(ak, pbn, updated)
        result["fetch_failed"] = int(fetch_failed)
        payload["a500"] = result
    except Exception as exc:
        payload["a500"] = None
        payload["a500_error"] = f"{type(exc).__name__}: {exc}"[:200]
    return payload


EBS_URL = "https://legulegu.com/api/stockdata/equity-bond-spread"
EBS_PAGE = "https://legulegu.com/stockdata/equity-bond-spread"


def _fetch_ebs_raw() -> pd.DataFrame:
    import requests
    from akshare.stock.valuation.stock_a_indicator import (
        get_cookie_csrf,
        get_token_lg,
    )

    response = requests.get(
        EBS_URL,
        params={"token": get_token_lg(), "code": "000300.SH"},
        timeout=30,
        **get_cookie_csrf(url=EBS_PAGE),
    )
    response.raise_for_status()
    return _ebs_frame(response.json()["data"])


def _ebs_frame(rows: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    missing = [column for column in ("date", "close", "peSpread") if column not in frame]
    if missing:
        raise ValueError(f"股债利差接口缺少字段: {', '.join(missing)}")
    return frame.rename(
        columns={"date": "日期", "close": "沪深300指数", "peSpread": "股债利差"}
    )[["日期", "沪深300指数", "股债利差"]]


def _fetch_ebs(ak) -> pd.DataFrame:
    # akshare 仍要求上游已取消的 peSpreadAverage 字段；本模块只用日期、收盘和利差三列。
    try:
        return ak.stock_ebs_lg()
    except KeyError:
        return _fetch_ebs_raw()


def fetch_live(
    a500_hist: Path | None = None,
    a500_out: Path | None = None,
    no_a500: bool = False,
) -> dict:
    import akshare as ak

    ebs = _fetch_ebs(ak)
    pbn = ak.stock_a_below_net_asset_statistics(symbol="全部A股")
    payload = compute_bottom_signal(ebs, pbn)
    try:
        payload["bond_yields"] = _fetch_bond_yields(ak)
    except Exception:
        payload["bond_yields"] = None
    if not no_a500:
        _add_a500(payload, ak, pbn, a500_hist, a500_out)
    return payload


def write_snapshot(payload: dict, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    latest = out / "bottom_signal_latest.json"
    text = json.dumps(
        _json_safe(payload), ensure_ascii=False, indent=2, allow_nan=False
    ) + "\n"
    latest.write_text(text, encoding="utf-8")
    return latest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--a500-hist", type=Path)
    parser.add_argument("--no-a500", action="store_true")
    args = parser.parse_args(argv)
    result = fetch_live(
        a500_hist=args.a500_hist,
        a500_out=args.out / "a500_pe_hist.csv",
        no_a500=args.no_a500,
    )
    latest = write_snapshot(result, args.out)
    a500 = result.get("a500")
    print(
        json.dumps(
            {
                "latest": str(latest),
                "asof": result["asof"],
                "event_dates": [event["date"] for event in result["events"]],
                "summary": result["summary"],
                "a500": (
                    {
                        "asof": a500["asof"],
                        "event_dates": [event["date"] for event in a500["events"]],
                        "summary": a500["summary"],
                        "current": a500["current"],
                        "baseline": a500["baseline"],
                    }
                    if a500
                    else None
                ),
                "a500_error": result.get("a500_error"),
            },
            ensure_ascii=False,
            allow_nan=False,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
