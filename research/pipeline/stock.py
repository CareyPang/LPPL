"""Point-in-time LPPLS records for individual A-share stocks."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import tempfile
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

os.environ.setdefault("LPPLS_BOX", "v2")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import requests  # noqa: E402

from ..data import cache, us_stock  # noqa: E402
from ..data.sources import UA, sina_raw_daily  # noqa: E402
from ..data.tencent_sina import apply_factors, sina_factors, tencent_raw  # noqa: E402
from ..data.trading_calendar import future_calendar_metadata  # noqa: E402
from ..data.us_watchlist import US_NAMES  # noqa: E402
from ..dip.panel import build_panel  # noqa: E402
from ..eval.export_contract import (
    STOCK_MODEL_VERSION as MODEL_VERSION,
)  # noqa: E402
from ..eval.export_contract import (
    _derived,
    _history_frame,
    build_record,
)  # noqa: E402
from ..eval.label_diag import ps_tops  # noqa: E402
from ..features import lppls_scan  # noqa: E402
from ..features.lppls_rules import rules  # noqa: E402
from ..lppls import core as _core  # noqa: E402
from ..pipeline import universe  # noqa: E402
from ..pipeline.daily import fit_asof  # noqa: E402
from ..pipeline.stock_jobs import atomic_json, attach_job, cli_job  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
NAMES_PATH = ROOT / "web/mock/data/stock_names.json"
DEFAULT_START = "1990-01-01"
STOCK_EVIDENCE = "research_candidate"
STOCK_NOTE = "个股未经过样本外检验；证据等级 research_candidate，不继承指数证据"
FIT_CACHE_COLUMNS = [*lppls_scan.COLS, "asof", "data_version", "code_version"]
FIT_CACHE_KEY = ["asof", "n", "data_version", "code_version"]
STOCK_FIT_OPT = "de"
LOGGER = logging.getLogger(__name__)

_FIT_LOGP: pd.Series | None = None
_FIT_INSIDE = False


def _now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="Asia/Shanghai")


def _fit_worker_init(logp: pd.Series, inside: bool) -> None:
    global _FIT_LOGP, _FIT_INSIDE
    _FIT_LOGP = logp
    _FIT_INSIDE = inside
    _core.ALLOW_INSIDE = inside


def _fit_worker(task: tuple[pd.Timestamp, int]) -> pd.DataFrame:
    if _FIT_LOGP is None:
        raise RuntimeError("fit worker has no price series")
    asof, window = task
    return fit_asof(_FIT_LOGP, pd.Timestamp(asof), (int(window),), opt=STOCK_FIT_OPT)


def _set_allow_inside() -> bool:
    _ensure_v2_box()
    inside = bool(lppls_scan.BOXES[lppls_scan.BOX]["inside"])
    _core.ALLOW_INSIDE = inside
    return inside


def _ensure_v2_box() -> None:
    if lppls_scan.BOX != "v2":
        raise RuntimeError(
            f"stock engine requires LPPLS_BOX=v2, got {lppls_scan.BOX!r}"
        )


def _fit_pairs(
    logp: pd.Series, pairs: list[tuple[pd.Timestamp, int]], procs: int | None
) -> pd.DataFrame:
    if not pairs:
        return pd.DataFrame(columns=[*lppls_scan.COLS, "y_std"])
    inside = _set_allow_inside()
    workers = os.cpu_count() if procs is None else procs
    if workers is None:
        workers = 1
    if workers < 1:
        raise ValueError("procs must be a positive integer")
    workers = min(workers, len(pairs))
    if workers == 1:
        _fit_worker_init(logp, inside)
        frames = [_fit_worker(pair) for pair in pairs]
    else:
        with Pool(workers, initializer=_fit_worker_init, initargs=(logp, inside)) as pool:
            frames = pool.map(_fit_worker, pairs)
    result = pd.concat(frames, ignore_index=True)
    if len(result):
        result = result.sort_values(["date", "n"], kind="stable").reset_index(drop=True)
    return result


def _validate_code(code6: str) -> str:
    code = str(code6).strip()
    upper = code.upper()
    if upper.startswith("US_"):
        ticker = upper[3:]
        if re.fullmatch(r"[A-Z.]{1,6}", ticker):
            return f"US_{ticker}"
    elif re.fullmatch(r"[A-Z.]{1,6}", upper):
        return f"US_{upper}"
    if len(code) != 6 or not code.isdigit():
        raise ValueError(f"stock code must be six digits or a supported US ticker: {code6!r}")
    return code


def _symbol(code: str) -> str:
    return code if code.startswith("US_") else universe._sym(code)


def _normalise_prices(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.normalize()
    for col in ("open", "high", "low", "close", "volume", "amount"):
        if col in out:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out = (
        out.dropna(subset=["close"])
        .loc[lambda d: d.close > 0]
        .sort_values("date")
        .drop_duplicates("date", keep="last")
        .reset_index(drop=True)
    )
    return out


def _close_cutoff(now: pd.Timestamp) -> pd.Timestamp:
    current = pd.Timestamp(now)
    if current.tzinfo is None:
        current = current.tz_localize("Asia/Shanghai")
    else:
        current = current.tz_convert("Asia/Shanghai")
    cutoff = current.tz_localize(None).normalize()
    if current.hour * 60 + current.minute < 15 * 60 + 30:
        cutoff -= pd.Timedelta(days=1)
    return cutoff


def _us_close_cutoff(now: pd.Timestamp) -> pd.Timestamp:
    current = pd.Timestamp(now)
    if current.tzinfo is None:
        current = current.tz_localize("Asia/Shanghai")
    else:
        current = current.tz_convert("Asia/Shanghai")
    current = current.tz_convert("America/New_York")
    cutoff = current.tz_localize(None).normalize()
    if current.hour * 60 + current.minute < 16 * 60 + 30:
        cutoff -= pd.Timedelta(days=1)
    return cutoff


def _drop_unclosed_bars(
    frame: pd.DataFrame, now: pd.Timestamp
) -> tuple[pd.DataFrame, bool]:
    cutoff = _close_cutoff(now)
    dates = pd.to_datetime(frame["date"]).dt.normalize()
    dropped = dates > cutoff
    return frame.loc[~dropped].reset_index(drop=True), bool(dropped.any())


def _validate_source_history(
    frame: pd.DataFrame, sym: str, requested_start: str, now: pd.Timestamp
) -> None:
    prices = _normalise_prices(frame)
    prices, _ = _drop_unclosed_bars(prices, now)
    if prices.empty:
        raise RuntimeError(f"no positive closed HFQ closes available for {sym}")
    if (
        pd.Timestamp(prices.date.iloc[0]) > pd.Timestamp(requested_start)
        and len(prices) <= 60
    ):
        raise RuntimeError(
            f"{sym} has fewer than 61 bars after its in-range listing date"
        )


def _apply_stock_hfq(
    raw: pd.DataFrame, factors: pd.DataFrame, source: str
) -> pd.DataFrame:
    adjusted = apply_factors(raw, factors, "hfq", for_fit=True)
    adjusted.attrs["source"] = source
    return adjusted


US_FIT_BASIS = "multiplicative back-adjusted (splits + cash dividends)"


def load_stock(
    code6: str, start: str | None = None
) -> tuple[pd.DataFrame, str, dict]:
    now = _now()
    cutoff = _close_cutoff(now)
    code = _validate_code(code6)
    if code.startswith("US_"):
        return load_us_stock(code, start)
    sym = universe._sym(code)
    requested_start = str(pd.Timestamp(start or DEFAULT_START).date())
    try:
        factors = sina_factors(sym, "hfq")
    except Exception as exc:
        raise RuntimeError(f"cannot load Sina HFQ factors for {sym}: {exc}") from exc
    factors_csv = factors.to_csv(index=False).encode("utf-8")
    factor_hash = hashlib.sha1(factors_csv).hexdigest()[:8]
    source = "tencent_fqkline"
    sina_history = None
    try:
        raw = tencent_raw(sym, start=requested_start)
        source = raw.attrs.get("source", source)
        adjusted = _apply_stock_hfq(raw, factors, source)
        _validate_source_history(adjusted, sym, requested_start, now)
    except Exception as primary_error:
        try:
            adjusted, fallback_source = cache.download(
                sym, adjust="hfq", order=("tencent_sina",)
            )
            if fallback_source != "tencent_sina":
                raise RuntimeError(f"unexpected HFQ fallback source: {fallback_source}")
            if (adjusted.attrs.get("adjustment") != "hfq"
                    or adjusted.attrs.get("factor_hash") != factor_hash):
                raise RuntimeError("fallback HFQ factors do not match the requested vintage")
            adjusted = adjusted.loc[
                pd.to_datetime(adjusted.date) >= pd.Timestamp(requested_start)
            ]
            source = adjusted.attrs.get("source", "cache_tencent_sina_hfq")
            _validate_source_history(adjusted, sym, requested_start, now)
        except Exception as fallback_error:
            try:
                raw = sina_raw_daily(sym)
                source = raw.attrs.get("source", "sina")
                sina_history = {
                    "history_truncated": bool(raw.attrs.get("history_truncated", False)),
                    "history_earliest_date": raw.attrs.get("history_earliest_date"),
                }
                adjusted = _apply_stock_hfq(raw, factors, source)
                _validate_source_history(adjusted, sym, requested_start, now)
            except Exception as sina_error:
                if sym.startswith("bj"):
                    raise RuntimeError(
                        f"北交所历史日线暂不可得: {sym}; primary Tencent raw × Sina HFQ failed "
                        f"({type(primary_error).__name__}: {primary_error}); "
                        f"HFQ-only cache fallback failed ({type(fallback_error).__name__}: "
                        f"{fallback_error}); Sina raw × HFQ fallback failed "
                        f"({type(sina_error).__name__}: {sina_error})"
                    ) from sina_error
                raise RuntimeError(
                    f"HFQ stock data unavailable for {sym}; primary Tencent raw × Sina HFQ "
                    f"failed ({type(primary_error).__name__}: {primary_error}); "
                    f"HFQ-only cache fallback failed ({type(fallback_error).__name__}: "
                    f"{fallback_error}); Sina raw × HFQ fallback failed "
                    f"({type(sina_error).__name__}: {sina_error}); QFQ/raw fallback was not used"
                ) from sina_error

    ohlc = _normalise_prices(adjusted)
    ohlc, dropped_unclosed_bar = _drop_unclosed_bars(ohlc, now)
    if ohlc.empty:
        raise RuntimeError(
            f"no positive closed HFQ closes available for {sym} after excluding "
            "future and unclosed same-day bars"
        )
    source_first = pd.Timestamp(ohlc.date.iloc[0])
    ipo_in_range = source_first > pd.Timestamp(requested_start)
    if ipo_in_range:
        ohlc = ohlc.iloc[60:].reset_index(drop=True)
    if ohlc.empty:
        raise RuntimeError(f"{sym} has fewer than 60 bars after its in-range listing date")
    last = pd.Timestamp(ohlc.date.iloc[-1])
    version_source = "sina" if source == "sina" else "tencent_sina"
    data_version = f"vintage_{last:%Y%m%d}_{version_source}_hfq_{factor_hash}"
    meta = {
        "first_date": str(source_first.date()),
        "n_bars": int(len(ohlc)),
        "ipo_in_range": bool(ipo_in_range),
        "fit_first_date": str(pd.Timestamp(ohlc.date.iloc[0]).date()),
        "adjustment": "hfq",
        "dropped_ipo_bars": 60 if ipo_in_range else 0,
        "dropped_unclosed_bar": dropped_unclosed_bar,
        "reference_cutoff": cutoff,
        "source": source,
    }
    if sina_history is not None:
        meta.update(sina_history)
    return ohlc, data_version, meta


def load_us_stock(
    ticker: str, start: str | None = None
) -> tuple[pd.DataFrame, str, dict]:
    code = _validate_code(ticker)
    if not code.startswith("US_"):
        raise ValueError(f"not a US ticker: {ticker!r}")
    now = _now()
    cutoff = _us_close_cutoff(now)
    requested_start = str(pd.Timestamp(start or DEFAULT_START).date())
    ohlc, _, history_meta = us_stock.load_us_prices(code[3:], start=requested_start)
    ohlc = _normalise_prices(ohlc)
    ohlc = ohlc.loc[ohlc.date <= cutoff].reset_index(drop=True)
    if ohlc.empty:
        raise RuntimeError(f"no positive closed US bars available for {code}")
    version = hashlib.sha1(
        ohlc.to_csv(index=False, float_format="%.12g").encode("utf-8")
    ).hexdigest()[:16]
    last = pd.Timestamp(ohlc.date.iloc[-1])
    meta = {
        "first_date": str(pd.Timestamp(ohlc.date.iloc[0]).date()),
        "n_bars": int(len(ohlc)),
        "ipo_in_range": False,
        "dropped_ipo_bars": 0,
        "dropped_unclosed_bar": False,
        "reference_cutoff": cutoff,
        "source": "sina_us_daily+sina_qfq_factor",
        "market": "us",
        "adjustment": US_FIT_BASIS,
        **history_meta,
    }
    data_version = f"us_{code[3:]}_{last:%Y%m%d}_{version}"
    return ohlc, data_version, meta


@lru_cache(maxsize=4)
def _reference_calendar(cutoff: pd.Timestamp) -> pd.DatetimeIndex:
    raw = tencent_raw("sh000001", start=DEFAULT_START)
    prices = _normalise_prices(raw)
    cutoff = pd.Timestamp(cutoff).normalize()
    prices = prices.loc[prices["date"] <= cutoff].reset_index(drop=True)
    if prices.empty:
        raise RuntimeError("Tencent sh000001 reference calendar has no closed bars")
    return pd.DatetimeIndex(prices["date"]).normalize()


@lru_cache(maxsize=4)
def _us_reference_calendar(cutoff: pd.Timestamp) -> pd.DatetimeIndex:
    prices, _, _ = load_us_stock("US_SPY")
    cutoff = pd.Timestamp(cutoff).normalize()
    prices = prices.loc[prices["date"] <= cutoff].reset_index(drop=True)
    if prices.empty:
        raise RuntimeError("Sina SPY reference calendar has no closed bars")
    return pd.DatetimeIndex(prices["date"]).normalize()


def _trading_days_stale(
    last_bar: pd.Timestamp,
    asof: pd.Timestamp | None = None,
    cutoff: pd.Timestamp | None = None,
    market: str = "cn",
) -> tuple[int | None, str | None]:
    try:
        cutoff = (
            _close_cutoff(_now())
            if cutoff is None
            else pd.Timestamp(cutoff).normalize()
        )
        calendar = (
            _us_reference_calendar(cutoff) if market == "us" else _reference_calendar(cutoff)
        )
        if calendar.empty:
            raise RuntimeError(f"{market} reference calendar is empty")
    except Exception as exc:
        return None, (
            "参考指数交易日历获取失败，未能判断停牌或退市状态 "
            f"({type(exc).__name__}: {exc})"
        )
    upper = (
        min(pd.Timestamp(asof).normalize(), cutoff)
        if asof is not None
        else cutoff
    )
    last = pd.Timestamp(last_bar).normalize()
    gap = int(((calendar > last) & (calendar <= upper)).sum())
    return gap, None


def _variant_windows(variant: str, n_bars: int) -> tuple[int, ...]:
    if variant == "stk_lite":
        return tuple(universe.WINDOWS)
    if variant == "stk_full":
        return lppls_scan.full_windows(n_bars)
    raise ValueError(f"unknown stock variant: {variant}")


@lru_cache(maxsize=512)
def _tencent_stock_name(code6: str) -> str | None:
    symbol = universe._sym(code6)
    try:
        response = requests.get(
            f"https://qt.gtimg.cn/q={symbol}",
            headers=UA,
            timeout=5,
        )
        response.raise_for_status()
        text = response.content.decode("gbk")
        _, opening_quote, quoted_body = text.partition('"')
        body, closing_quote, _ = quoted_body.partition('"')
        if not opening_quote or not closing_quote:
            raise ValueError("malformed Tencent quote response")
        fields = body.split("~")
        if len(fields) < 2 or not fields[1].strip():
            raise ValueError("Tencent quote response has no stock name")
        return fields[1].strip()
    except Exception as exc:  # noqa: BLE001 — name lookup must not fail a stock query
        LOGGER.warning("Tencent name lookup failed for %s: %s", code6, exc)
        return None


def _name_and_st(code6: str) -> tuple[str | None, bool | None]:
    if code6.startswith("US_"):
        return US_NAMES.get(code6[3:], code6[3:]), False
    names = {}
    if NAMES_PATH.exists():
        try:
            loaded = json.loads(NAMES_PATH.read_text(encoding="utf-8"))
            names = loaded if isinstance(loaded, dict) else {}
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("Could not read stock names: %s", exc)
    name = names.get(code6) if isinstance(names, dict) else None
    if name is None:
        name = _tencent_stock_name(code6)
    if name is None:
        return None, None
    name = str(name)
    return name, "ST" in name.upper()


def _eligibility(ohlc: pd.DataFrame, st: bool | None) -> dict:
    close = ohlc["close"].astype(float)
    sample = ohlc.tail(505)
    returns = close.pct_change().reindex(sample.index)
    return_threshold = 0.045 if st is True else 0.095
    if len(sample):
        share = float(
            ((sample.high == sample.low) & (returns.abs() >= return_threshold)).sum()
            / len(sample)
        )
    else:
        share = 0.0
    degenerate = share > 0.20
    n_bars = int(len(ohlc))
    in_stats = n_bars >= 500 and not degenerate and st is not True
    if n_bars < 500:
        status = "insufficient_history"
        note = f"有效交易日 {n_bars} 少于 500，未进行拟合"
    elif degenerate and st is True:
        status = "st_degenerate"
        note = "ST 名称且一字板异常占比超过 20%；仍计算，不纳入统计"
    elif degenerate:
        status = "degenerate"
        note = "一字板异常占比超过 20%；仍计算，不纳入统计"
    elif st is True:
        status = "st"
        note = "ST 名称；仍计算，不纳入统计"
    else:
        status = "eligible"
        note = "符合统计纳入条件"
    return {
        "n_bars": n_bars,
        "status": status,
        "degenerate": bool(degenerate),
        "degenerate_share": round(share, 4),
        "st": st,
        "in_stats": bool(in_stats),
        "eligibility_note": note,
    }


def _stock_status_meta(
    ohlc: pd.DataFrame,
    st: bool | None,
    meta: dict,
    reference_asof: pd.Timestamp | None = None,
) -> dict:
    result = _eligibility(ohlc, st)
    last_bar = pd.Timestamp(ohlc.date.iloc[-1])
    if meta.get("market") == "us":
        trading_days_stale, reference_error = _trading_days_stale(
            last_bar, reference_asof, meta.get("reference_cutoff"), "us"
        )
    else:
        trading_days_stale, reference_error = _trading_days_stale(
            last_bar, reference_asof, meta.get("reference_cutoff")
        )
    result["trading_days_stale"] = trading_days_stale
    result["dropped_unclosed_bar"] = bool(meta.get("dropped_unclosed_bar", False))
    if reference_error is not None:
        result["eligibility_note"] += f"；{reference_error}"
    elif result["status"] == "eligible" and trading_days_stale:
        last_date = str(last_bar.date())
        result["in_stats"] = False
        if trading_days_stale >= 60:
            result["status"] = "delisted_or_long_suspended"
            result["eligibility_note"] = f"已退市或长期停牌，结果截至 {last_date}"
        else:
            result["status"] = "suspended"
            result["eligibility_note"] = f"停牌中，结果截至 {last_date}"
    return result


def _version() -> str:
    # Include the optimizer and local numerical dependencies in the cache key.
    # This keeps current and explicitly requested history jobs compatible while
    # preserving the main branch's v2 box and sign configuration.
    # Fingerprinting must not change the active numerical engine. Actual fit
    # execution sets its v2 mode in _fit_pairs; hash the intended configuration.
    _ensure_v2_box()
    digest = hashlib.sha256()
    paths = sorted(set(
        list((ROOT / "research/lppls").glob("*.py"))
        + list((ROOT / "research/optim").glob("*.py"))
        + list((ROOT / "research/features").glob("*.py"))
        + [
            ROOT / "research/pipeline/daily.py",
            ROOT / "research/pipeline/universe.py",
            ROOT / "research/pipeline/stock.py",
            ROOT / "pyproject.toml",
        ]
    ))
    for path in paths:
        digest.update(str(path.relative_to(ROOT)).replace("\\", "/").encode())
        digest.update(path.read_bytes())
    import scipy

    config = {
        "box": lppls_scan.BOX,
        "bounds": lppls_scan.BOXES[lppls_scan.BOX],
        "sign": lppls_scan.SIGN,
        "anchor": lppls_scan.ANCHOR,
        "windows_mode": lppls_scan.WINDOWS_MODE,
        "optimizer": STOCK_FIT_OPT,
        "allow_inside": bool(lppls_scan.BOXES[lppls_scan.BOX]["inside"]),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "pandas": pd.__version__,
    }
    digest.update(json.dumps(config, sort_keys=True).encode())
    return digest.hexdigest()


def _fit_input_version(
    logp: pd.Series, asof: pd.Timestamp, windows: tuple[int, ...]
) -> str:
    series = logp.loc[logp.index <= asof]
    available = series.to_numpy(dtype="<f8")
    windows = tuple(n for n in windows if n <= len(available))
    n = max(windows, default=len(available))
    digest = hashlib.sha256()
    digest.update(available[-n:].tobytes())
    digest.update(series.index[-n:].asi8.astype("<i8").tobytes())
    digest.update(json.dumps({"asof": str(asof), "windows": list(windows)}).encode())
    return digest.hexdigest()


def _price_frame_sha256(ohlc: pd.DataFrame) -> str:
    frame = ohlc.copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    frame = frame.sort_values("date", kind="stable").reset_index(drop=True)
    payload = frame.to_csv(index=False, float_format="%.17g").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _price_snapshot_paths(
    code: str, data_version: str, snapshot_dir: Path
) -> tuple[Path, Path]:
    path = Path(snapshot_dir) / code / "prices" / f"{data_version}.parquet"
    return path, path.with_suffix(".json")


def _seal_price_snapshot(
    code: str,
    ohlc: pd.DataFrame,
    data_version: str,
    meta: dict,
    snapshot_dir: Path,
) -> dict:
    path, metadata_path = _price_snapshot_paths(code, data_version, snapshot_dir)
    input_hash = _price_frame_sha256(ohlc)
    if path.exists() or metadata_path.exists():
        if not path.exists() or not metadata_path.exists():
            raise RuntimeError(
                f"incomplete sealed price snapshot for {code} {data_version}"
            )
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        existing_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        saved = pd.read_parquet(path)
        if (
            metadata.get("data_version") != data_version
            or metadata.get("sha256") != existing_hash
            or metadata.get("prices_sha256") != _price_frame_sha256(saved)
            or metadata.get("prices_sha256") != input_hash
        ):
            raise RuntimeError(
                f"sealed price snapshot changed for {code} {data_version}"
            )
        return {
            "path": str(path),
            "sha256": existing_hash,
            "data_version": data_version,
        }

    path.parent.mkdir(parents=True, exist_ok=True)
    ohlc.to_parquet(path, index=False)
    snapshot_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    atomic_json(
        metadata_path,
        {
            "data_version": data_version,
            "sha256": snapshot_hash,
            "prices_sha256": input_hash,
            "meta": meta,
        },
    )
    return {
        "path": str(path),
        "sha256": snapshot_hash,
        "data_version": data_version,
    }


def _load_price_snapshot(
    code: str,
    data_version: str,
    snapshot_dir: Path,
    reference: dict | None = None,
) -> tuple[pd.DataFrame, str, dict]:
    path, metadata_path = _price_snapshot_paths(code, data_version, snapshot_dir)
    if not path.exists() or not metadata_path.exists():
        raise FileNotFoundError(
            f"sealed price snapshot is missing for {code} {data_version}"
        )
    if reference is not None:
        if reference.get("data_version") != data_version:
            raise ValueError(f"current record snapshot version mismatch for {code}")
        if Path(reference.get("path", "")).resolve() != path.resolve():
            raise ValueError(f"current record snapshot path mismatch for {code}")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    snapshot_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    if (
        metadata.get("data_version") != data_version
        or metadata.get("sha256") != snapshot_hash
        or (reference is not None and reference.get("sha256") != snapshot_hash)
    ):
        raise ValueError(
            f"sealed price snapshot checksum mismatch for {code} {data_version}"
        )
    ohlc = pd.read_parquet(path)
    if metadata.get("prices_sha256") != _price_frame_sha256(ohlc):
        raise ValueError(
            f"sealed price snapshot content mismatch for {code} {data_version}"
        )
    return ohlc, data_version, metadata.get("meta", {})


def _load_latest_price_snapshot(
    code: str, snapshot_dir: Path
) -> tuple[pd.DataFrame, str, dict]:
    directory = Path(snapshot_dir) / code / "prices"
    metadata_paths = sorted(directory.glob("*.json"))
    if not metadata_paths:
        raise FileNotFoundError(f"no sealed price snapshot found for {code}")
    metadata_path = metadata_paths[-1]
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    data_version = metadata.get("data_version")
    if not data_version or metadata_path.stem != data_version:
        raise ValueError(f"invalid sealed price snapshot metadata: {metadata_path}")
    reference = {
        "path": str(metadata_path.with_suffix(".parquet")),
        "sha256": metadata.get("sha256"),
        "data_version": data_version,
    }
    return _load_price_snapshot(code, data_version, snapshot_dir, reference)


def _snapshot_through(
    snapshot: tuple[pd.DataFrame, str, dict], asof: str
) -> tuple[pd.DataFrame, str, dict]:
    ohlc, data_version, meta = snapshot
    cutoff = pd.Timestamp(asof).normalize()
    dates = pd.to_datetime(ohlc["date"]).dt.normalize()
    ohlc = ohlc.loc[dates <= cutoff].reset_index(drop=True)
    if ohlc.empty:
        raise ValueError(f"sealed price snapshot has no bars through {cutoff.date()}")
    return ohlc, data_version, meta


def _checked_stock_logp(
    code: str, ohlc: pd.DataFrame, data_version: str, meta: dict,
) -> pd.Series:
    """Validate the price contract before both current and historical cache lookups."""
    us = code.startswith("US_")
    required = US_FIT_BASIS if us else "hfq"
    basis = meta.get("adjustment")
    if "adjustment" not in meta:
        # Older sealed snapshots predate the explicit field. Only accept the
        # exact versions produced by the two known adjusted-price loaders.
        if us:
            if (meta.get("source") == "sina_us_daily+sina_qfq_factor"
                    and re.fullmatch(rf"{re.escape(code)}_\d{{8}}_[0-9a-f]{{16}}", data_version, re.I)):
                basis = US_FIT_BASIS
        elif re.fullmatch(r"vintage_\d{8}_(?:tencent_sina|sina)_hfq_[0-9a-f]{8}", data_version):
            basis = "hfq"
    if basis != required:
        raise ValueError(f"{code}: 股票拟合缺少可核验的复权口径，拒绝读取拟合缓存或计算")
    close = ohlc.close.to_numpy(dtype=float)
    if not len(close) or not np.isfinite(close).all() or (close <= 0).any():
        raise ValueError(f"{code}: 复权收盘价必须为有限正数")
    return _fit_logp(ohlc)


def _fit_logp(ohlc: pd.DataFrame) -> pd.Series:
    return pd.Series(
        np.log(ohlc.close.to_numpy(dtype=float)),
        index=pd.DatetimeIndex(ohlc.date),
        name="log_close",
    )


def _display_calendar(
    index: pd.DatetimeIndex, asof: pd.Timestamp, market: str = "cn"
) -> pd.DatetimeIndex:
    """t_c/情景分位折算日期用的日历：个股自身 bar 日期（≤ as-of）∪ 参考指数在 as-of 之后、
    今日收盘截止前已知的交易日。只影响展示日期（不含价格，无数学泄漏）；参考日历不可得时退回 bar 日期，
    `_to_cal` 对超出部分按工作日外推。"""
    base = pd.DatetimeIndex(index[index <= asof])
    try:
        cutoff = _close_cutoff(_now())
        ref = (
            _us_reference_calendar(cutoff) if market == "us" else _reference_calendar(cutoff)
        )
    except Exception:
        return base
    future = ref[ref > pd.Timestamp(asof).normalize()]
    return base.append(future) if len(future) else base


def _record(
    code6: str,
    variant: str,
    asof: pd.Timestamp,
    ohlc: pd.DataFrame,
    logp: pd.Series,
    data_version: str,
    meta: dict,
    fits: pd.DataFrame,
    trust_boot: int = 0,
    procs: int | None = None,
    reference_asof: pd.Timestamp | None = None,
) -> dict:
    sym = _symbol(code6)
    market = meta.get("market", "cn")
    derived = _derived(fits)
    rule_frame = rules(derived)
    display_calendar = _display_calendar(logp.index, asof, market)
    record = build_record(
        sym,
        str(asof.date()),
        derived,
        rule_frame,
        display_calendar,
        ohlc,
        data_version=data_version,
        market=market,
        signal_rule="standard",
    )
    record["params"] = {"optimizer": "de_lbfgsb"}
    name, st = _name_and_st(code6)
    eligibility = _stock_status_meta(ohlc, st, meta, reference_asof)
    record["model_version"] = f"{MODEL_VERSION}+{variant}"
    if name:
        record["name"] = name
    record["top"]["evidence_override"] = STOCK_EVIDENCE
    record["validation"] = []
    record["stock_meta"] = {
        "variant": variant,
        "status": eligibility["status"],
        "degenerate": eligibility["degenerate"],
        "st": eligibility["st"],
        "in_stats": eligibility["in_stats"],
        "ipo_in_range": bool(meta["ipo_in_range"]),
        "n_bars": eligibility["n_bars"],
        "degenerate_share": eligibility["degenerate_share"],
        "trading_days_stale": eligibility["trading_days_stale"],
        "dropped_unclosed_bar": eligibility["dropped_unclosed_bar"],
        "eligibility_note": eligibility["eligibility_note"],
        "source": meta.get("source", "tencent_fqkline"),
        "evidence": STOCK_EVIDENCE,
        "note": STOCK_NOTE,
    }
    if meta.get("market") == "us":
        history_meta = {
            key: meta.get(key)
            for key in ("history_start", "raw_gap", "history_note")
        }
        record.update(history_meta)
        record["stock_meta"].update(history_meta)
        record.update(
            {
                "evidence": STOCK_EVIDENCE,
                "source": "sina_us_daily+sina_qfq_factor",
                "license_note": "新浪美股数据，许可未确认，仅供个人研究",
                "adjust": US_FIT_BASIS,
                "dip": None,
                "dip_note": "美股暂无抄底事件库",
            }
        )
    if trust_boot > 0 and len(fits):
        from ..lppls.trust import trust

        record["top"]["trust"] = trust(
            logp, asof, _derived(fits), b=trust_boot, procs=procs or 1, opt=STOCK_FIT_OPT
        )
    return record


def predict(
    code6: str,
    variant: str = "stk_lite",
    asof: str | None = None,
    procs: int | None = None,
    trust_boot: int = 0,
    cache_dir: Path | None = None,
) -> dict:
    _ensure_v2_box()
    code = _validate_code(code6)
    if variant not in ("stk_lite", "stk_full"):
        raise ValueError(f"unknown stock variant: {variant}")
    ohlc, data_version, meta = load_stock(code)
    full_logp = _checked_stock_logp(code, ohlc, data_version, meta)
    cutoff = pd.Timestamp(asof).normalize() if asof is not None else full_logp.index[-1]
    available = full_logp.loc[full_logp.index <= cutoff]
    if available.empty:
        raise ValueError(f"no {code} bars on or before {cutoff.date()}")
    date = available.index[-1]
    ohlc_pit = ohlc.loc[ohlc.date <= date].reset_index(drop=True)
    eligibility = _eligibility(ohlc_pit, _name_and_st(code)[1])
    windows = _variant_windows(variant, len(available))
    if eligibility["n_bars"] < 500:
        windows = ()
    if cache_dir is None:
        # Preserve the public Python API's historical no-disk default. The CLI
        # explicitly enables the same cache used by history.
        fits = _fit_pairs(available, [(date, n) for n in windows if n <= len(available)], procs)
    else:
        fits = _cached_fits(code, variant, available, [date], windows, procs, cache_dir)[date]
    record = _record(
        code,
        variant,
        date,
        ohlc_pit,
        full_logp,
        data_version,
        meta,
        fits,
        trust_boot=trust_boot,
        procs=procs,
        reference_asof=cutoff if asof is not None else None,
    )
    ohlc_pit.attrs["sym"] = _symbol(code)
    if not code.startswith("US_"):
        record["dip"] = build_panel(ohlc_pit)
    record["data_version"] = data_version
    record["fit_code_version"] = _version()
    record["fit_input_hash"] = _fit_input_version(full_logp, date, windows)
    # Cheap input fingerprints only, not historical fits. They let publication
    # keep old frames after append-only data updates while rejecting restatements.
    record["history_input_hashes"] = {
        str(day.date()): _fit_input_version(available, day, windows)
        # A history requested midweek ends on that day; the next day's weekly
        # endpoint changes. Include every day, plus one boundary week of slack.
        for day in available.index[available.index >= date - pd.Timedelta(weeks=157)]
    }
    if cache_dir is not None:
        snapshot_ref = _seal_price_snapshot(code, ohlc, data_version, meta, cache_dir)
        snapshot_ref["asof"] = str(date.date())
        record["stock_meta"]["price_snapshot"] = snapshot_ref
    attach_job(record, {}, code, "current")
    return record


def _weekly_asofs(logp: pd.Series, weeks: int) -> list[pd.Timestamp]:
    if weeks < 0:
        raise ValueError("weeks must be non-negative")
    dates = logp.index
    iso = dates.isocalendar()
    calendar = pd.DataFrame(
        {"year": iso.year.to_numpy(), "week": iso.week.to_numpy(), "date": dates}
    )
    return (
        calendar.groupby(["year", "week"], sort=True).date.max().tail(weeks).tolist()
        if weeks
        else []
    )


def _add_y_std(fits: pd.DataFrame, logp: pd.Series) -> pd.DataFrame:
    out = fits.copy()
    if not len(out):
        out["y_std"] = pd.Series(dtype=float)
        return out
    lp = logp.to_numpy(dtype=float)
    positions = logp.index.get_indexer(pd.to_datetime(out.date))
    out["y_std"] = [
        float(lp[int(i) + 1 - int(n) : int(i) + 1].std())
        for i, n in zip(positions, out.n, strict=True)
    ]
    return out


def _cache_frame(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=FIT_CACHE_COLUMNS)
    cached = pd.read_parquet(path)
    missing = set(FIT_CACHE_COLUMNS) - set(cached.columns)
    if missing:
        raise ValueError(f"stock fit cache missing columns: {sorted(missing)}")
    return cached[FIT_CACHE_COLUMNS]


def _atomic_parquet(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".fits-", suffix=".parquet", dir=path.parent)
    os.close(fd)
    try:
        frame.to_parquet(temporary, index=False)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _cached_fits(code, variant, logp, asofs, windows, procs, cache_dir):
    code_version = _version()
    cache_path = Path(cache_dir) / code / variant / "fits.parquet"
    cached = _cache_frame(cache_path)
    input_versions = {date: _fit_input_version(logp, date, windows) for date in asofs}
    existing = {
        (pd.Timestamp(row.asof), int(row.n), str(row.data_version), str(row.code_version))
        for row in cached.itertuples()
    }
    missing = [
        (date, n) for date in asofs for n in windows
        if len(logp.loc[:date]) >= 500 and n <= len(logp.loc[:date])
        and (date, n, input_versions[date], code_version) not in existing
    ]
    new_fits = _fit_pairs(logp, missing, procs)
    if len(new_fits):
        append = new_fits[lppls_scan.COLS].copy()
        append["asof"] = pd.to_datetime(append.date).dt.normalize()
        append["data_version"] = [input_versions[pd.Timestamp(date)] for date in append.date]
        append["code_version"] = code_version
        cached = append[FIT_CACHE_COLUMNS].copy() if cached.empty else pd.concat(
            [cached, append[FIT_CACHE_COLUMNS]], ignore_index=True
        )
        cached = cached.drop_duplicates(subset=FIT_CACHE_KEY, keep="last")
        cached = cached.sort_values(["asof", "n"], kind="stable").reset_index(drop=True)
        _atomic_parquet(cached, cache_path)
    return {
        date: _add_y_std(cached.loc[
            (pd.to_datetime(cached["asof"]) == date)
            & (cached.data_version == input_versions[date])
            & (cached.code_version == code_version)
            & (cached.n.isin(windows))
            & (cached.n <= len(logp.loc[:date])), lppls_scan.COLS
        ], logp).reset_index(drop=True)
        for date in asofs
    }


def _confirmed_tops(logp: pd.Series) -> list[dict]:
    x = logp.to_numpy(dtype=float)
    indices = ps_tops(logp)
    events = []
    for i in indices:
        dd = float(np.exp(x[i + 1 : i + 127].min() - x[i]) - 1)
        events.append(
            {
                "date": str(logp.index[i].date()),
                "max_dd": round(dd, 3),
                "evidence": "after_the_fact",
            }
        )
    return events


def history(
    code6: str,
    weeks: int = 104,
    variant: str = "stk_lite",
    procs: int | None = None,
    cache_dir: Path = Path("data/stock"),
    price_snapshot: tuple[pd.DataFrame, str, dict] | None = None,
) -> dict:
    _ensure_v2_box()
    code = _validate_code(code6)
    if variant not in ("stk_lite", "stk_full"):
        raise ValueError(f"unknown stock variant: {variant}")
    ohlc, data_version, meta = (
        price_snapshot if price_snapshot is not None else load_stock(code)
    )
    logp = _checked_stock_logp(code, ohlc, data_version, meta)
    asofs = _weekly_asofs(logp, weeks)
    windows = _variant_windows(variant, len(logp))
    fits_by_date = _cached_fits(code, variant, logp, asofs, windows, procs, cache_dir)

    sym = _symbol(code)
    market = meta.get("market", "cn")
    frames = []
    for date in asofs:
        fits = fits_by_date[date]
        derived = _derived(fits)
        rule_frame = rules(derived)
        close = float(ohlc.loc[ohlc.date == date, "close"].iloc[-1])
        display_calendar = _display_calendar(logp.index, date, market)
        frame = _history_frame(
            derived,
            rule_frame,
            date,
            display_calendar,
            close,
            STOCK_EVIDENCE,
            include_scenarios=True,
            market=market,
        )
        frame["fit_input_hash"] = _fit_input_version(logp, date, windows)
        frames.append(frame)

    confirmed_tops = _confirmed_tops(logp)
    tops = [{k: v for k, v in event.items() if k != "evidence"} for event in confirmed_tops]
    record = {
        "symbol": sym,
        "future_calendar": future_calendar_metadata(logp.index, market, logp.index[-1]),
        "asof": str(logp.index[-1].date()),
        "fit_code_version": _version(),
        "model_version": f"{MODEL_VERSION}+{variant}",
        "params": {"optimizer": "de_lbfgsb"},
        "evidence": STOCK_EVIDENCE,
        "rule": "每个截止日仅用此前个股拟合生成的情景区间；个股未经过样本外检验",
        "variant": variant,
        "data_version": data_version,
        "frames": frames,
        "tops": tops,
        "confirmed_tops": confirmed_tops,
        "confirmed_tops_note": "PS-15% 标签顶，需观察未来 126 个交易日后确认；事后标签",
        "stock_meta": {
            **_stock_status_meta(ohlc, _name_and_st(code)[1], meta),
            "ipo_in_range": bool(meta["ipo_in_range"]),
        },
    }
    if meta.get("market") == "us":
        history_meta = {
            key: meta.get(key)
            for key in ("history_start", "raw_gap", "history_note")
        }
        record.update(history_meta)
        record["stock_meta"].update(history_meta)
        record.update(
            {
                "evidence": STOCK_EVIDENCE,
                "source": "sina_us_daily+sina_qfq_factor",
                "license_note": "新浪美股数据，许可未确认，仅供个人研究",
                "adjust": US_FIT_BASIS,
                "dip": None,
                "dip_note": "美股暂无抄底事件库",
            }
        )
    attach_job(record, {}, code, "history")
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate per-stock LPPLS records")
    parser.add_argument("code6")
    parser.add_argument("--variant", choices=("stk_lite", "stk_full"), default="stk_lite")
    parser.add_argument("--asof")
    parser.add_argument("--history-weeks", type=int, default=0)
    parser.add_argument("--phase", choices=("current", "history"), default=None)
    parser.add_argument("--cache-dir", type=Path, default=Path("data/stock"))
    parser.add_argument("--job-id")
    parser.add_argument("--requested-at")
    parser.add_argument("--source-sha")
    parser.add_argument("--procs", type=int)
    parser.add_argument("--trust-boot", type=int, default=0)
    parser.add_argument("--out", type=Path, default=Path("web/mock/data/stock"))
    args = parser.parse_args()
    if not 0 <= args.history_weeks <= 156:
        parser.error("history-weeks must be from 0 through 156")
    if args.phase == "current" and args.history_weeks:
        parser.error("current phase must use --history-weeks 0")
    if args.phase == "history" and (not args.history_weeks or args.asof):
        parser.error("history phase requires positive history-weeks and no --asof")
    job = cli_job(args.job_id, args.requested_at, args.source_sha)
    args.out.mkdir(parents=True, exist_ok=True)
    code = _validate_code(args.code6)
    current_record = None
    if args.phase != "history":
        record = predict(
            code, variant=args.variant, asof=args.asof, procs=args.procs,
            trust_boot=args.trust_boot, cache_dir=args.cache_dir,
        )
        attach_job(record, job, code, "current")
        current_record = record
        path = args.out / f"{code}.json"
        atomic_json(path, record)
        print(path)
    elif args.history_weeks > 0:
        current_path = args.out / f"{code}.json"
        if current_path.exists():
            current_record = json.loads(current_path.read_text(encoding="utf-8"))
    if args.history_weeks > 0:
        snapshot = None
        current_asof = current_record["asof"] if current_record is not None else None
        snapshot_ref = (
            (current_record.get("stock_meta") or {}).get("price_snapshot")
            if current_record is not None
            else None
        )
        if snapshot_ref:
            snapshot = _load_price_snapshot(
                code, current_record["data_version"], args.cache_dir, snapshot_ref
            )
        else:
            try:
                snapshot = _load_latest_price_snapshot(code, args.cache_dir)
            except FileNotFoundError:
                # Nightly batches publish current records without a sealed snapshot
                # and this runner has no cache: seal one through the current asof now.
                predict(
                    code, variant=args.variant, asof=current_asof, procs=args.procs,
                    trust_boot=args.trust_boot, cache_dir=args.cache_dir,
                )
                snapshot = _load_latest_price_snapshot(code, args.cache_dir)
        snapshot = _snapshot_through(
            snapshot,
            current_asof or str(pd.Timestamp(snapshot[0].date.iloc[-1]).date()),
        )
        history_record = history(
            code,
            weeks=args.history_weeks,
            variant=args.variant,
            procs=args.procs,
            cache_dir=args.cache_dir,
            price_snapshot=snapshot,
        )
        attach_job(history_record, job, code, "history")
        history_path = args.out / f"{code}_history.json"
        atomic_json(history_path, history_record)
        print(history_path)


if __name__ == "__main__":
    main()
