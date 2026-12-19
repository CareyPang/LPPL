"""A 股日线数据源与统一请求限速。"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from collections.abc import Callable
from typing import Any

import pandas as pd
import requests

COLS = ["date", "open", "high", "low", "close", "volume", "amount"]
SINA_DAILY_URL = (
    "https://quotes.sina.cn/cn/api/jsonp_v2.php/var=/"
    "CN_MarketDataService.getKLineData"
)
UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/124 Safari/537.36"
    )
}


class SourceError(RuntimeError):
    pass


_rate_lock = threading.Lock()
_ak_lock = threading.Lock()
_last_request: float | None = None


def rate_limit() -> None:
    """Wait between outbound requests; CP_MIN_INTERVAL overrides the 1.5s default."""
    global _last_request
    interval = max(0.0, float(os.environ.get("CP_MIN_INTERVAL", "1.5")))
    delay = interval + random.uniform(0.0, 0.5)
    with _rate_lock:
        now = time.monotonic()
        if _last_request is not None:
            wait = max(0.0, delay - (now - _last_request))
            if wait:
                time.sleep(wait)
        _last_request = time.monotonic()


def parse_code(code: str) -> tuple[str, str, bool]:
    """Parse stock/index symbols into (market, code6, is_index)."""
    c = code.strip().lower()
    m = re.fullmatch(r"(sh|sz|bj)?(\d{6})", c)
    if not m:
        raise ValueError(f"无法识别代码: {code}")
    pre, six = m.group(1), m.group(2)
    if pre:
        is_index = (pre == "sh" and six.startswith("000")) or (
            pre == "sz" and six.startswith("399")
        )
        return pre, six, is_index
    if six.startswith("399"):
        return "sz", six, True
    if six in INDEX_HINT:
        return "sh", six, True
    if six[0] == "6":
        return "sh", six, False
    if six[0] in "03":
        return "sz", six, False
    if six[0] in "489":
        return "bj", six, False
    raise ValueError(f"不支持的市场/代码: {code}")


INDEX_HINT = {"000001", "000016", "000300", "000688", "000905", "000852"}


def _norm(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.normalize()
    for col in COLS[1:]:
        if col not in out:
            out[col] = float("nan")
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out[COLS].dropna(subset=["close"]).sort_values("date").drop_duplicates("date")
    return out.reset_index(drop=True)


def _rename_ak_columns(df: pd.DataFrame) -> pd.DataFrame:
    names = {
        "日期": "date",
        "开盘": "open",
        "最高": "high",
        "最低": "low",
        "收盘": "close",
        "成交量": "volume",
        "成交额": "amount",
        "date": "date",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "volume": "volume",
        "amount": "amount",
    }
    return df.rename(
        columns=lambda col: names.get(str(col).strip().lower(), names.get(str(col).strip(), col))
    )


class _LimitedRequests:
    def __init__(self, original: Any, timeout: float):
        self._original = original
        self._timeout = timeout

    def get(self, *args: Any, **kwargs: Any) -> Any:
        rate_limit()
        timeout = kwargs.get("timeout")
        if isinstance(timeout, tuple):
            kwargs["timeout"] = tuple(
                min(value, self._timeout) if value else self._timeout for value in timeout
            )
        else:
            kwargs["timeout"] = min(timeout, self._timeout) if timeout else self._timeout
        return self._original.get(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original, name)


def _ak_call(
    function: Callable[..., pd.DataFrame], request_timeout: float, **kwargs: Any
) -> pd.DataFrame:
    """Call AkShare with request-level throttling and a bounded HTTP timeout."""
    namespace = function.__globals__
    with _ak_lock:
        original = namespace.get("requests")
        if original is not None and hasattr(original, "get"):
            namespace["requests"] = _LimitedRequests(original, request_timeout)
        try:
            return function(**kwargs)
        finally:
            if original is not None and hasattr(original, "get"):
                namespace["requests"] = original


def _ak_source(
    function: Callable[..., pd.DataFrame],
    name: str,
    request_timeout: float,
    **kwargs: Any,
):
    df = _ak_call(function, request_timeout, **kwargs)
    if df is None or df.empty:
        raise SourceError(f"{name} 无数据")
    return _norm(_rename_ak_columns(df))


def fetch_eastmoney(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    """东方财富 push2his K 线。"""
    secid = f"{1 if market == 'sh' else 0}.{six}"
    fqt = {"": 0, "qfq": 1, "hfq": 2}[adjust if not is_index else ""]
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57",
        "klt": 101,
        "fqt": fqt,
        "beg": "19900101",
        "end": "20500101",
        "lmt": 100000,
    }
    rate_limit()
    response = requests.get(url, params=params, headers=UA, timeout=min(timeout, 15))
    response.raise_for_status()
    klines = (response.json().get("data") or {}).get("klines")
    if not klines:
        raise SourceError(f"eastmoney 无数据: {secid}")
    rows = [line.split(",") for line in klines]
    df = pd.DataFrame(
        rows, columns=["date", "open", "close", "high", "low", "volume", "amount"]
    )
    return _norm(df)


def fetch_tencent(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    """腾讯 ifzq 日线，按年分段拉取（接口单次上限约 640 条）。"""
    symbol = f"{market}{six}"
    fq = "" if is_index else {"": "", "qfq": "qfq", "hfq": "hfq"}[adjust]
    key = f"{fq}day" if fq else "day"
    frames = []
    year = 1990
    end_year = pd.Timestamp.today().year
    while year <= end_year:
        end_year_for_request = min(year + 1, end_year)
        param = f"{symbol},day,{year}-01-01,{end_year_for_request}-12-31,640,{fq}"
        url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        rate_limit()
        response = requests.get(
            url, params={"param": param}, headers=UA, timeout=min(timeout, 15)
        )
        response.raise_for_status()
        data = (response.json().get("data") or {}).get(symbol) or {}
        # A raw "day" segment mixed into qfqday/hfqday creates a fictitious jump.
        if fq and not data.get(key) and data.get("day"):
            raise SourceError(f"tencent 仅返回未复权数据: {symbol} {year} {key}")
        rows = data.get(key) or []
        if rows:
            parsed = [
                [row[0], row[1], row[3], row[4], row[2], row[5], None] for row in rows
            ]
            frames.append(
                pd.DataFrame(
                    parsed,
                    columns=["date", "open", "high", "low", "close", "volume", "amount"],
                )
            )
        year = end_year_for_request + 1
    if not frames:
        raise SourceError(f"tencent 无数据: {symbol}")
    return _norm(pd.concat(frames))


def sina_raw_daily(
    sym: str, datalen: int = 1023, timeout: float = 15
) -> pd.DataFrame:
    """新浪原始日线；到达 datalen 上限时标记可能被截断的历史。"""
    if (
        not isinstance(datalen, int)
        or isinstance(datalen, bool)
        or not 1 <= datalen <= 1023
    ):
        raise ValueError("datalen must be an integer between 1 and 1023")
    market, six, _ = parse_code(sym)
    symbol = f"{market}{six}"
    rate_limit()
    response = requests.get(
        SINA_DAILY_URL,
        params={"symbol": symbol, "scale": 240, "ma": "no", "datalen": datalen},
        headers={**UA, "Referer": "https://finance.sina.com.cn/"},
        timeout=min(timeout, 15),
    )
    response.raise_for_status()
    text = response.text.lstrip("\ufeff").strip()
    if text.startswith("/*"):
        comment_end = text.find("*/")
        if comment_end < 0:
            raise SourceError(f"sina 日线响应缺少注释结束符: {symbol}")
        text = text[comment_end + 2 :].strip()
    match = re.fullmatch(r"var\s*=\s*(\(.*\))\s*;?", text, flags=re.DOTALL)
    if match is None:
        raise SourceError(f"sina 日线响应格式无法解析: {symbol}")
    try:
        rows = json.loads(match.group(1)[1:-1])
    except json.JSONDecodeError as exc:
        raise SourceError(f"sina 日线 JSON 无法解析: {symbol}") from exc
    required = {"day", "open", "high", "low", "close", "volume"}
    if not isinstance(rows, list) or not rows:
        raise SourceError(f"sina 无日线数据: {symbol}")
    if any(not isinstance(row, dict) or not required.issubset(row) for row in rows):
        raise SourceError(f"sina 日线字段不完整: {symbol}")
    frame = _norm(
        pd.DataFrame(
            [
                {
                    "date": row["day"],
                    "open": row["open"],
                    "high": row["high"],
                    "low": row["low"],
                    "close": row["close"],
                    "volume": row["volume"],
                    "amount": None,
                }
                for row in rows
            ],
            columns=COLS,
        )
    )
    if frame.empty:
        raise SourceError(f"sina 无有效日线数据: {symbol}")
    frame.attrs["source"] = "sina"
    frame.attrs["history_truncated"] = len(rows) >= datalen
    frame.attrs["history_earliest_date"] = frame["date"].iloc[0].date().isoformat()
    return frame


def fetch_ak_em_index(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    import akshare as ak

    return _ak_source(
        ak.stock_zh_index_daily_em,
        "ak_em_index",
        timeout,
        symbol=f"{market}{six}",
    )


def fetch_ak_tx_index(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    import akshare as ak

    return _ak_source(
        ak.stock_zh_index_daily_tx,
        "ak_tx_index",
        timeout,
        symbol=f"{market}{six}",
    )


def fetch_ak_sina_index(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    import akshare as ak

    return _ak_source(
        ak.stock_zh_index_daily,
        "ak_sina_index",
        timeout,
        symbol=f"{market}{six}",
    )


def fetch_ak_csindex_index(
    market: str,
    six: str,
    is_index: bool,
    adjust: str = "",
    timeout: float = 15,
    start: str = "20050101",
    end: str | None = None,
) -> pd.DataFrame:
    """中证指数公司指数日线（含开高低收）。"""
    if not is_index:
        raise ValueError("中证指数日线只接受指数代码")
    import akshare as ak

    return _ak_source(
        ak.stock_zh_index_hist_csindex,
        "ak_csindex_index",
        timeout,
        symbol=six,
        start_date=start.replace("-", ""),
        end_date=(end or pd.Timestamp.today().strftime("%Y%m%d")).replace("-", ""),
    )


def fetch_ak_em_stock(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    import akshare as ak

    fetcher = getattr(ak, "stock_zh_a_hist", None)
    if fetcher is None:
        version = getattr(ak, "__version__", "unknown")
        raise RuntimeError(
            f"akshare.stock_zh_a_hist unavailable in akshare {version}"
        )

    return _ak_source(
        fetcher,
        "ak_em_stock",
        timeout,
        symbol=six,
        period="daily",
        adjust=adjust,
        timeout=min(timeout, 15),
    )


def fetch_ak_sina_stock(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    import akshare as ak

    return _ak_source(
        ak.stock_zh_a_daily,
        "ak_sina_stock",
        timeout,
        symbol=f"{market}{six}",
        adjust=adjust,
    )


def fetch_ak_tx_stock(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    import akshare as ak

    return _ak_source(
        ak.stock_zh_a_hist_tx,
        "ak_tx_stock",
        timeout,
        symbol=f"{market}{six}",
        adjust=adjust,
        timeout=min(timeout, 15),
    )


def fetch_sina(
    market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15
) -> pd.DataFrame:
    """兼容旧来源名的新浪 AkShare 来源。"""
    if is_index:
        return fetch_ak_sina_index(market, six, is_index, adjust, timeout)
    return fetch_ak_sina_stock(market, six, is_index, adjust, timeout)


def _tencent_sina(market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15) -> pd.DataFrame:
    from .tencent_sina import fetch_tencent_sina

    return fetch_tencent_sina(market, six, is_index, adjust, timeout)


SOURCES: dict[str, Callable[..., pd.DataFrame]] = {
    "ak_em_index": fetch_ak_em_index,
    "ak_tx_index": fetch_ak_tx_index,
    "ak_sina_index": fetch_ak_sina_index,
    "ak_csindex_index": fetch_ak_csindex_index,
    "ak_em_stock": fetch_ak_em_stock,
    "ak_sina_stock": fetch_ak_sina_stock,
    "ak_tx_stock": fetch_ak_tx_stock,
    "eastmoney": fetch_eastmoney,
    "tencent": fetch_tencent,
    "tencent_sina": _tencent_sina,
    "sina": fetch_sina,
}
# tencent_sina（腾讯不复权 + 新浪比例复权因子，见 tencent_sina.py）排第二：不触东财风控、复权口径正确；
# 旧 "tencent"（腾讯等差 qfq）降为末位，仅指数可靠。
DEFAULT_ORDER = ("ak_em_index", "tencent_sina", "ak_tx_index", "ak_sina_index", "eastmoney", "tencent")
STOCK_ORDER = ("ak_em_stock", "tencent_sina", "ak_sina_stock", "eastmoney", "ak_tx_stock", "tencent")
