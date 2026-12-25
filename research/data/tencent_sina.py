"""第二来源：腾讯不复权日线（fqkline/kline 三入口轮换、640 根分段翻页）+ 新浪比例复权因子。

做法来自 simonlin1212/a-stock-data SKILL.md V3.10（§1.2 腾讯 K 线、§1.6 新浪复权因子，MIT）；本文件为独立精简实现。
腾讯自带 qfq 是等差口径（逐次减分红，高分红老股早年会为负），不可用；指数无复权直接取 day。
qfq：前复权价 = 不复权价 ÷ factor；hfq：后复权价 = 不复权价 × factor；因子按"生效日 ≤ 交易日"取最近一条。
对账（2026-10-27）：sh000001 收盘与冻结数据 0 差；600519 与东财 qfq 缓存中位差 0.001%、p99 0.04%。
"""
from __future__ import annotations

import hashlib
import json
import time

import numpy as np
import pandas as pd
import requests

from .sources import COLS, UA, SourceError, rate_limit

HOSTS = ("https://web.ifzq.gtimg.cn", "https://proxy.finance.qq.com/ifzqgtimg", "https://ifzq.gtimg.cn")
_cooldown: dict[str, float] = {}
SEG = 640


def _tencent_segment(
    symbol: str,
    start: str,
    end: str,
    timeout: float,
    endpoint: str | None = None,
) -> tuple[list[list], str]:
    if endpoint not in (None, "fqkline", "kline"):
        raise ValueError(f"unsupported Tencent endpoint: {endpoint}")
    endpoints = (endpoint,) if endpoint else ("fqkline", "kline")
    errors = []
    for host in HOSTS:
        if _cooldown.get(host, 0) > time.monotonic():
            continue
        host_errors = []
        for name in endpoints:
            path = (
                "/appstock/app/fqkline/get"
                if name == "fqkline"
                else "/appstock/app/kline/kline"
            )
            param = f"{symbol},day,{start},{end},{SEG}"
            if name == "fqkline":
                param += ","
            rate_limit()
            try:
                response = requests.get(
                    f"{host}{path}",
                    params={"param": param},
                    headers=UA,
                    timeout=timeout,
                )
                response.raise_for_status()
                data = (response.json().get("data") or {}).get(symbol) or {}
                rows = data.get("day")
                if rows is None:
                    raise SourceError("empty json")
                return rows, f"tencent_{name}"
            except Exception as exc:  # noqa: BLE001 — 换入口
                host_errors.append(f"{name}: {type(exc).__name__}: {exc}")
        if host_errors:
            errors.append(f"{host}: {'; '.join(host_errors)}")
            _cooldown[host] = time.monotonic() + 120
    detail = "; ".join(errors) if errors else "all hosts cooling down"
    raise SourceError(f"tencent 三入口均失败: {symbol}: {detail}")


def tencent_raw(
    symbol: str,
    start: str = "1990-01-01",
    end: str | None = None,
    timeout: float = 15,
    endpoint: str | None = None,
) -> pd.DataFrame:
    """不复权日线，按 ≤640 根分段向前翻页直到起点之前无数据。"""
    end = end or str(pd.Timestamp.today().date())
    frames, cur_end = [], end
    source = "tencent_fqkline"
    while True:
        rows, segment_source = _tencent_segment(
            symbol, start, cur_end, timeout, endpoint
        )
        if segment_source == "tencent_kline":
            source = segment_source
        if not rows:
            break
        df = pd.DataFrame([[r[0], r[1], r[3], r[4], r[2], r[5], None] for r in rows], columns=COLS)
        frames.append(df)
        first = df.date.min()
        if len(rows) < SEG or first <= start:
            break
        cur_end = str((pd.Timestamp(first) - pd.Timedelta(days=1)).date())
    if not frames:
        raise SourceError(f"tencent 无数据: {symbol}")
    out = pd.concat(frames).drop_duplicates("date").sort_values("date")
    out = out[out.date >= start]
    for c in ("open", "high", "low", "close", "volume"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out = out.reset_index(drop=True)
    out.attrs["source"] = source
    return out


def sina_factors(symbol: str, kind: str = "qfq", timeout: float = 10) -> pd.DataFrame:
    """新浪 realstock {symbol}/{qfq|hfq}.js → DataFrame(date, factor)，按日期升序。"""
    rate_limit()
    r = requests.get(f"https://finance.sina.com.cn/realstock/company/{symbol}/{kind}.js",
                     headers={**UA, "Referer": "https://finance.sina.com.cn/"}, timeout=timeout)
    r.raise_for_status()
    text = r.text
    data, _ = json.JSONDecoder().raw_decode(text[text.index("{"):])
    f = pd.DataFrame([{"date": it["d"], "factor": float(it["f"])} for it in data.get("data", [])])
    if f.empty:
        raise SourceError(f"sina 复权因子为空: {symbol}")
    return f.sort_values("date").reset_index(drop=True)


def apply_factors(
    raw: pd.DataFrame, factors: pd.DataFrame, kind: str = "qfq", *, for_fit: bool = False
) -> pd.DataFrame:
    """Historical helper retains its legacy backfill. Fit paths require an as-of factor."""
    if kind not in ("hfq", "qfq"):
        raise SourceError(f"unsupported adjustment: {kind}")
    dates = pd.to_datetime(factors.date).dt.normalize()
    if for_fit:
        values = factors.factor.to_numpy(dtype=float)
        if (not len(values) or not np.isfinite(values).all() or (values <= 0).any()
                or dates.isna().any() or dates.duplicated().any() or not dates.is_monotonic_increasing):
            raise SourceError("复权因子为空、非正、非有限、重复或未按日排序")
    fd = dates.dt.strftime("%Y-%m-%d").to_numpy()
    raw_dates = pd.to_datetime(raw.date).dt.strftime("%Y-%m-%d").to_numpy()
    idx = np.searchsorted(fd, raw_dates, side="right") - 1
    if for_fit and (idx < 0).any():
        raise SourceError("复权因子未覆盖最早交易日，不以未来因子回填")
    fac = np.where(idx >= 0, factors.factor.to_numpy(dtype=float)[np.maximum(idx, 0)], np.nan)
    if np.isnan(fac).any():
        fac = pd.Series(fac).bfill().to_numpy()
    out = raw.copy()
    for c in ("open", "high", "low", "close"):
        out[c] = out[c] / fac if kind == "qfq" else out[c] * fac
    return out


def fetch_tencent_sina(market: str, six: str, is_index: bool, adjust: str = "qfq", timeout: float = 15) -> pd.DataFrame:
    from .sources import _norm

    symbol = f"{market}{six}"
    raw = tencent_raw(symbol, timeout=timeout)
    if is_index or adjust == "":
        out = _norm(raw)
    else:
        factors = sina_factors(symbol, adjust, timeout)
        out = _norm(apply_factors(raw, factors, adjust, for_fit=True))
        out.attrs["adjustment"] = adjust
        out.attrs["factor_hash"] = hashlib.sha1(factors.to_csv(index=False).encode("utf-8")).hexdigest()[:8]
    out.attrs["source"] = raw.attrs.get("source", "tencent_fqkline")
    return out
