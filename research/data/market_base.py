from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import re
import statistics
import tempfile
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .margin import CACHE as MARGIN_CACHE
from .margin import SZSE_RENAME, fetch_sse, fetch_szse, load_margin
from .valuation import CACHE as VALUATION_CACHE

EM_BOARD_URL = "https://push2delay.eastmoney.com/api/qt/clist/get"
EM_BOARD_FALLBACK_URL = "https://push2.eastmoney.com/api/qt/clist/get"
EM_BOARD_STRENGTH_URL = "https://push2.eastmoney.com/api/qt/clist/get"
EM_BOARD_STRENGTH_FALLBACK_URL = "https://push2delay.eastmoney.com/api/qt/clist/get"
EM_HISTORY_URL = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
EM_HISTORY_REFERENCE_BK = "BK0475"
EM_POOL_URL = "https://push2ex.eastmoney.com"
EM_ULIST_URL = "https://push2delay.eastmoney.com/api/qt/ulist.np/get"
EM_HOT_RANK_URL = "https://emappdata.eastmoney.com/stockrank/getAllCurrentList"
EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EM_FAST_NEWS_URL = "https://np-weblist.eastmoney.com/comm/web/getFastNewsList"
THS_HARDEN_URL = "http://zx.10jqka.com.cn/event/api/getharden"
THS_HOT_URL = "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock"
CLS_ROLL_URL = "https://www.cls.cn/v1/roll/get_roll_list"
SINA_BOARD_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "MoneyFlow.ssl_bkzj_bk"
)
SINA_CONCEPT_BOARD_URL = "https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php"
SINA_BOARD_HOST = "vip.stock.finance.sina.com.cn"
HKEX_URL = "https://www.hkex.com.hk/chi/csm/DailyStat/data_tab_daily_{date}c.js"
CSINDEX_URL = (
    "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/"
    "autofile/indicator/{code}indicator.xls"
)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36"
BOARD_FS = {"industry": "m:90+t:2", "concept": "m:90+t:3", "region": "m:90+t:1"}
PERIODS = {
    "today": {
        "fid": "f62",
        "change": "f3",
        "main": "f62",
        "main_pct": "f184",
        "leader": "f204",
        "fields": ("f12", "f14", "f3", "f62", "f184", "f204", "f66", "f72", "f78", "f84"),
    },
    "5d": {
        "fid": "f164",
        "change": "f109",
        "main": "f164",
        "main_pct": "f165",
        "leader": "f257",
        "fields": ("f12", "f14", "f109", "f164", "f165", "f257"),
    },
    "10d": {
        "fid": "f174",
        "change": "f160",
        "main": "f174",
        "main_pct": "f175",
        "fields": ("f12", "f14", "f160", "f174", "f175"),
    },
}
BOARD_COLUMNS = (
    "code",
    "name",
    "pct_chg",
    "main_net",
    "main_pct",
    "super_net",
    "large_net",
    "medium_net",
    "small_net",
    "pct_5d",
    "main_net_5d",
    "main_pct_5d",
    "pct_10d",
    "main_net_10d",
    "main_pct_10d",
)
INDEX_CODES = ("000300", "000905", "000016", "000852")
INDEX_FIELDS = {
    "市盈率1（总股本）P/E1": "pe1",
    "市盈率2（计算用股本）P/E2": "pe2",
    "股息率1（总股本）D/P1": "dy1",
    "股息率2（计算用股本）D/P2": "dy2",
}
LEGUGU_INDEX_NAMES = {
    "000300": "沪深300",
    "000905": "中证500",
    "000016": "上证50",
    "000852": "中证1000",
}
INDEX_VALUATION_CACHE = VALUATION_CACHE / "csindex"
PE_PCT_SOURCE = "legulegu 月度历史"
LIMIT_POOLS = (
    ("zt", "getTopicZTPool", "fbt:asc"),
    ("zb", "getTopicZBPool", "fbt:asc"),
    ("dt", "getTopicDTPool", "fund:asc"),
)
LIMIT_UT = "7eea3edcaed734bea9cbfc24409ed989"
DESCRIPTIVE_NOTE = "只作市场背景，不进入 LPPLS 报警或任何模型。"


class EMBlocked(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()  # noqa: UP017


def _number(value):
    if value is None or str(value).strip() in ("", "-", "--", "None", "nan"):
        return None
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"非数值字段: {value!r}") from exc
    return number if pd.notna(number) else None


def _int(value, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"字段 {field} 不是整数: {value!r}") from exc


class EMClient:
    def __init__(self, session=None, sleep=time.sleep, jitter=random.uniform):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": UA})
        self.sleep = sleep
        self.jitter = jitter
        self.last_call = None
        self.last_url = ""

    def _request_once(self, url, params=None, headers=None, timeout=15):
        if self.last_call is not None:
            elapsed = time.monotonic() - self.last_call
            delay = max(0.0, 0.6 - elapsed) + self.jitter(0.0, 0.4)
            self.sleep(delay)
        try:
            response = self.session.get(
                url,
                params=params,
                headers=headers,
                timeout=timeout,
                allow_redirects=True,
            )
        finally:
            self.last_call = time.monotonic()
        if response.status_code == 403:
            raise EMBlocked(f"Eastmoney returned HTTP 403 for {url}")
        response.raise_for_status()
        self.last_url = response.url
        return response

    def get(self, url, params=None, headers=None, fallback_url=None):
        retry_url = fallback_url or url
        try:
            return self._request_once(url, params, headers)
        except EMBlocked:
            raise
        except Exception as first:
            self.sleep(3.0)
            try:
                return self._request_once(retry_url, params, headers)
            except EMBlocked:
                raise
            except Exception as second:
                raise RuntimeError(
                    f"Eastmoney request failed after one retry: {type(first).__name__}; "
                    f"{type(second).__name__}: {second}"
                ) from second

    def get_json(self, url, params=None, headers=None, fallback_url=None):
        response = self.get(url, params, headers, fallback_url)
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Eastmoney response is not a JSON object")
        return payload

    def post_json(self, url, body, headers=None):
        if self.last_call is not None:
            elapsed = time.monotonic() - self.last_call
            delay = max(0.0, 0.6 - elapsed) + self.jitter(0.0, 0.4)
            self.sleep(delay)
        try:
            response = self.session.post(
                url,
                json=body,
                headers=headers,
                timeout=15,
                allow_redirects=True,
            )
        finally:
            self.last_call = time.monotonic()
        if response.status_code == 403:
            raise EMBlocked(f"Eastmoney returned HTTP 403 for {url}")
        response.raise_for_status()
        self.last_url = response.url
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Eastmoney response is not a JSON object")
        return payload

    @property
    def url_host(self):
        return urlparse(self.last_url).hostname or "unknown"


def _parse_board_page(payload: dict, period: str) -> tuple[list[dict], int]:
    if period not in PERIODS:
        raise ValueError(f"unknown board-flow period: {period}")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("diff"), list):
        raise RuntimeError("Eastmoney board response lacks data.diff")
    if "total" not in data:
        raise RuntimeError("Eastmoney board response lacks data.total")
    total = _int(data["total"], "data.total")
    fields = PERIODS[period]["fields"]
    rows = []
    for item in data["diff"]:
        if not isinstance(item, dict):
            raise RuntimeError("Eastmoney board row is not an object")
        missing = set(fields) - set(item)
        if missing:
            raise RuntimeError("Eastmoney board fields missing: " + ", ".join(sorted(missing)))
        row = {"code": str(item["f12"]), "name": str(item["f14"])}
        if period == "today":
            row.update(
                pct_chg=_number(item["f3"]),
                main_net=_number(item["f62"]),
                main_pct=_number(item["f184"]),
                super_net=_number(item["f66"]),
                large_net=_number(item["f72"]),
                medium_net=_number(item["f78"]),
                small_net=_number(item["f84"]),
            )
        elif period == "5d":
            row.update(
                pct_5d=_number(item["f109"]),
                main_net_5d=_number(item["f164"]),
                main_pct_5d=_number(item["f165"]),
            )
        else:
            row.update(
                pct_10d=_number(item["f160"]),
                main_net_10d=_number(item["f174"]),
                main_pct_10d=_number(item["f175"]),
            )
        rows.append(row)
    return rows, total


def _fetch_board_period_from_url(
    kind: str,
    period: str,
    client: EMClient,
    url: str,
    fallback_url: str | None = None,
) -> list[dict]:
    params = {
        "pz": "200",
        "po": "1",
        "np": "1",
        "fltt": "2",
        "invt": "2",
        "fid": PERIODS[period]["fid"],
        "fs": BOARD_FS[kind],
        "fields": ",".join(PERIODS[period]["fields"]),
    }
    rows = []
    expected_total = None
    page = 1
    while True:
        payload = client.get_json(
            url,
            {**params, "pn": str(page)},
            fallback_url=fallback_url,
        )
        page_rows, total = _parse_board_page(payload, period)
        if expected_total is None:
            expected_total = total
        elif total != expected_total:
            raise RuntimeError(f"Eastmoney board total changed during pagination: {total}")
        rows.extend(page_rows)
        if len(rows) >= expected_total:
            break
        if not page_rows:
            raise RuntimeError("Eastmoney board pagination ended before data.total")
        page += 1
    if len(rows) != expected_total:
        raise RuntimeError(f"Eastmoney board returned {len(rows)} rows; expected {expected_total}")
    codes = [row["code"] for row in rows]
    if len(codes) != len(set(codes)):
        raise RuntimeError("Eastmoney board response contains duplicate codes")
    return rows


def _fetch_board_period(
    kind: str,
    period: str,
    client: EMClient,
    urls: tuple[str, ...] | None = None,
) -> list[dict]:
    if urls is None:
        return _fetch_board_period_from_url(
            kind, period, client, EM_BOARD_URL, fallback_url=EM_BOARD_FALLBACK_URL
        )
    errors = []
    for url in urls:
        try:
            return _fetch_board_period_from_url(kind, period, client, url)
        except Exception as exc:  # noqa: BLE001 — try the next Eastmoney host
            errors.append(f"{urlparse(url).hostname}: {_error(exc)}")
    raise RuntimeError("Eastmoney board hosts failed: " + "; ".join(errors))


def board_flow_snapshot(
    kind: str,
    client: EMClient | None = None,
    urls: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    if kind not in BOARD_FS:
        raise ValueError(f"kind must be one of {tuple(BOARD_FS)}")
    client = client or EMClient()
    merged = {}
    order = []
    for period in ("today", "5d", "10d"):
        for row in _fetch_board_period(kind, period, client, urls=urls):
            code = row["code"]
            if code not in merged:
                merged[code] = {"code": code, "name": row["name"]}
                order.append(code)
            merged[code].update(row)
    frame = pd.DataFrame([merged[code] for code in order], columns=BOARD_COLUMNS)
    frame = frame.astype(object).where(pd.notna(frame), None)
    frame.attrs["url_host"] = client.url_host
    return frame


def _parse_sina_board_flow(payload: object) -> pd.DataFrame:
    if not isinstance(payload, list) or not payload:
        raise RuntimeError("Sina board-flow response must be a non-empty array")
    rows = []
    required = {"category", "name", "avg_changeratio", "netamount", "ratioamount"}
    for item in payload:
        if not isinstance(item, dict):
            raise RuntimeError("Sina board-flow row is not an object")
        missing = required - set(item)
        if missing:
            raise RuntimeError("Sina board-flow fields missing: " + ", ".join(sorted(missing)))
        pct_chg = _number(item["avg_changeratio"])
        main_pct = _number(item["ratioamount"])
        rows.append(
            {
                "code": str(item["category"]),
                "name": str(item["name"]),
                "pct_chg": pct_chg * 100 if pct_chg is not None else None,
                "main_net": _number(item["netamount"]),
                "main_pct": main_pct * 100 if main_pct is not None else None,
                "super_net": None,
                "large_net": None,
                "medium_net": None,
                "small_net": None,
                "pct_5d": None,
                "main_net_5d": None,
                "main_pct_5d": None,
                "pct_10d": None,
                "main_net_10d": None,
                "main_pct_10d": None,
            }
        )
    frame = pd.DataFrame(rows, columns=BOARD_COLUMNS)
    frame = frame.astype(object).where(pd.notna(frame), None)
    frame.attrs["url_host"] = SINA_BOARD_HOST
    return frame


def sina_board_flow_snapshot(kind: str, session=None) -> pd.DataFrame:
    if kind not in ("industry", "concept"):
        raise ValueError("Sina board flow is available for industry and concept only")
    session = session or requests.Session()
    params = {
        "page": 1,
        "num": 200,
        "sort": "netamount",
        "asc": 0,
        "fenlei": 0 if kind == "industry" else 1,
    }
    errors = []
    for attempt in range(2):
        try:
            response = session.get(
                SINA_BOARD_URL,
                params=params,
                headers={
                    "User-Agent": UA,
                    "Referer": "https://finance.sina.com.cn/",
                },
                timeout=15,
                allow_redirects=True,
            )
            response.raise_for_status()
            return _parse_sina_board_flow(response.json())
        except Exception as exc:  # noqa: BLE001 — retry once on Sina failures
            errors.append(exc)
            if attempt == 0:
                time.sleep(3.0)
    raise RuntimeError(
        f"Sina {kind} board-flow request failed after one retry: "
        + "; ".join(f"{type(error).__name__}: {error}" for error in errors)
    ) from errors[-1]


SINA_NODE_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "Market_Center.getHQNodeData"
)
SINA_STOCK_FLOW_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "MoneyFlow.ssl_bkzj_ssggzj"
)
SINA_REGIONS = {
    "110000": "北京", "120000": "天津", "130000": "河北", "140000": "山西", "150000": "内蒙古",
    "210000": "辽宁", "220000": "吉林", "230000": "黑龙江", "310000": "上海", "320000": "江苏",
    "330000": "浙江", "340000": "安徽", "350000": "福建", "360000": "江西", "370000": "山东",
    "410000": "河南", "420000": "湖北", "430000": "湖南", "440000": "广东", "450000": "广西",
    "460000": "海南", "500000": "重庆", "510000": "四川", "520000": "贵州", "530000": "云南",
    "540000": "西藏", "610000": "陕西", "620000": "甘肃", "630000": "青海", "640000": "宁夏",
    "650000": "新疆",
}
SINA_PAGE_PAUSE = 0.2
SINA_PAGE_RETRIES = 3
SINA_DIST_KEYS = (
    "zt", "gt10", "7_10", "3_7", "0_3", "flat",
    "m0_3", "m3_7", "m7_10", "lt10", "dt",
)


def _sina_pages(session, url: str, params: dict, page_size: int) -> list[dict]:
    rows: list[dict] = []
    for page in range(1, 200):
        payload = None
        for attempt in range(SINA_PAGE_RETRIES):
            try:
                response = session.get(
                    url,
                    params={**params, "page": page, "num": page_size},
                    headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn/"},
                    timeout=20,
                    allow_redirects=True,
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, list):
                    raise RuntimeError(
                        f"Sina {url.rsplit('/', 1)[-1]} page {page} is not an array"
                    )
                break
            except Exception:
                if attempt == SINA_PAGE_RETRIES - 1:
                    raise
                time.sleep(SINA_PAGE_PAUSE * (attempt + 1) * 5)
        rows.extend(item for item in payload if isinstance(item, dict))
        if len(payload) < page_size:
            break
        time.sleep(SINA_PAGE_PAUSE)
    return rows


def _normalize_limit_code(value) -> str:
    code = str(value or "").strip().lower()
    if code.startswith(("sh", "sz", "bj")):
        code = code[2:]
    return code.zfill(6) if code.isdigit() else code


def _sina_breadth_dist(
    rows: list[dict],
    zt_codes: set[str] | None = None,
    dt_codes: set[str] | None = None,
) -> dict:
    limit_sets_available = zt_codes is not None and dt_codes is not None
    buckets = dict.fromkeys(SINA_DIST_KEYS, 0)
    count = 0
    for row in rows:
        if "changepercent" not in row:
            raise RuntimeError("Sina hs_a row lacks changepercent")
        pct = _number(row["changepercent"])
        if pct is None:
            continue
        count += 1
        code = _normalize_limit_code(row.get("code"))
        if limit_sets_available and code in zt_codes:
            key = "zt"
        elif limit_sets_available and code in dt_codes:
            key = "dt"
        elif pct > 10:
            key = "gt10"
        elif pct > 7:
            key = "7_10"
        elif pct > 3:
            key = "3_7"
        elif pct > 0:
            key = "0_3"
        elif pct == 0:
            key = "flat"
        elif pct >= -3:
            key = "m0_3"
        elif pct >= -7:
            key = "m3_7"
        elif pct >= -10:
            key = "m7_10"
        else:
            key = "lt10"
        buckets[key] += 1
    return {
        "dist": buckets,
        "dist_n": count,
        "dist_source": "sina hs_a",
        "dist_limit_sets": limit_sets_available,
    }


def sina_region_flow_snapshot(session=None) -> pd.DataFrame:
    """地域板块回退：新浪 diyu_<省码> 成分 × 新浪全市场个股资金流聚合（只有当日）。"""
    session = session or requests.Session()
    flows = {}
    for item in _sina_pages(
        session,
        SINA_STOCK_FLOW_URL,
        {"sort": "netamount", "asc": 0, "bankuai": "", "shichang": ""},
        1000,
    ):
        symbol = str(item.get("symbol") or "")
        if symbol:
            flows[symbol] = item
    if not flows:
        raise RuntimeError("Sina stock money-flow list is empty")
    rows = []
    missing = []
    for region_code, region_name in SINA_REGIONS.items():
        members = _sina_pages(
            session,
            SINA_NODE_URL,
            {"sort": "symbol", "asc": 1, "node": f"diyu_{region_code}"},
            100,
        )
        pct, net, amount, matched = [], 0.0, 0.0, 0
        for member in members:
            flow = flows.get(str(member.get("symbol") or ""))
            if flow is None:
                continue
            change = _number(flow.get("changeratio"))
            turnover = _number(flow.get("amount"))
            net_amount = _number(flow.get("netamount"))
            if change is None or turnover is None or net_amount is None:
                continue
            matched += 1
            pct.append(change)
            net += net_amount
            amount += turnover
        if not matched:
            missing.append(region_name)
            continue
        rows.append(
            {
                "code": f"diyu_{region_code}",
                "name": region_name,
                "pct_chg": sum(pct) / len(pct) * 100,
                "main_net": net,
                "main_pct": net / amount * 100 if amount else None,
                **{column: None for column in BOARD_COLUMNS[5:]},
            }
        )
    if missing:
        raise RuntimeError(
            "Sina region boards matched no money-flow rows for: " + ", ".join(missing)
        )
    frame = pd.DataFrame(rows, columns=BOARD_COLUMNS)
    frame.attrs["url_host"] = SINA_BOARD_HOST
    return frame


def _parse_board_history(payload: dict) -> pd.DataFrame:
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("klines"), list):
        raise RuntimeError("Eastmoney board-history response lacks data.klines")
    if not data["klines"]:
        raise RuntimeError("Eastmoney board-history response contains no rows")
    rows = []
    for line in data["klines"]:
        parts = str(line).split(",")
        if len(parts) != 7:
            raise RuntimeError(f"Eastmoney board-history row has {len(parts)} fields; expected 7")
        try:
            stamp = pd.Timestamp(parts[0])
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"invalid board-history date: {parts[0]!r}") from exc
        rows.append(
            {
                "date": stamp.date().isoformat(),
                "main_net": _number(parts[1]),
                "small_net": _number(parts[2]),
                "medium_net": _number(parts[3]),
                "large_net": _number(parts[4]),
                "super_net": _number(parts[5]),
            }
        )
    frame = pd.DataFrame(
        rows, columns=("date", "main_net", "small_net", "medium_net", "large_net", "super_net")
    )
    if frame["date"].duplicated().any():
        raise RuntimeError("Eastmoney board-history response contains duplicate dates")
    return frame.sort_values("date").reset_index(drop=True)


def _verify_history_order(snapshot: dict, history: pd.DataFrame, asof: str) -> list[str]:
    if history.empty or history.iloc[-1]["date"] != asof:
        raise RuntimeError("board-history latest row does not match the snapshot as-of date")
    latest = history.iloc[-1]
    pairs = (
        ("main_net", "main_net"),
        ("small_net", "small_net"),
        ("medium_net", "medium_net"),
        ("large_net", "large_net"),
        ("super_net", "super_net"),
    )
    matched = []
    for field, snapshot_field in pairs:
        historic = _number(latest[field])
        current = _number(snapshot[snapshot_field])
        if historic is None or current is None:
            continue
        if not math.isclose(historic, current, rel_tol=1e-5, abs_tol=1.0):
            raise RuntimeError(
                f"board-history {field}={historic} does not match snapshot "
                f"{snapshot_field}={current} on {asof}"
            )
        matched.append(field)
    if len(matched) != 5:
        raise RuntimeError(
            f"board-history column order verification matched {len(matched)}/5 flow fields"
        )
    return matched


def board_flow_history(bk: str, client: EMClient | None = None) -> pd.DataFrame:
    if not re.fullmatch(r"BK\d{4}", str(bk)):
        raise ValueError(f"invalid Eastmoney board code: {bk!r}")
    client = client or EMClient()
    payload = client.get_json(
        EM_HISTORY_URL,
        {
            "secid": f"90.{bk}",
            "fields1": "f1,f2,f3,f7",
            "fields2": "f51,f52,f53,f54,f55,f56,f57",
            "lmt": "0",
            "klt": "101",
        },
    )
    frame = _parse_board_history(payload)
    frame.attrs["url_host"] = client.url_host
    frame.attrs["board_code"] = bk
    return frame


def _parse_pool(payload: dict, date_value: str) -> list[dict]:
    if "data" not in payload:
        raise RuntimeError("Eastmoney limit-pool response lacks data")
    data = payload["data"]
    if data is None:
        raise RuntimeError(f"Eastmoney limit-pool data=null for {date_value}")
    if not isinstance(data, dict) or not isinstance(data.get("pool"), list):
        raise RuntimeError("Eastmoney limit-pool response lacks data.pool")
    if any(not isinstance(row, dict) for row in data["pool"]):
        raise RuntimeError("Eastmoney limit-pool row is not an object")
    return data["pool"]


def _fmt_limit_time(value) -> str | None:
    if value is None:
        return None
    digits = str(value).zfill(6)
    if not digits.isdigit() or len(digits) != 6:
        raise RuntimeError(f"invalid limit time: {value!r}")
    return f"{digits[:2]}:{digits[2:4]}:{digits[4:]}"


def _limit_display_row(row: dict, pool: str) -> dict:
    required = {"c", "n"}
    time_field = "lbt" if pool == "dt" else "fbt"
    required.add(time_field)
    if pool == "zt":
        required.add("lbc")
    missing = required - set(row)
    if missing:
        raise RuntimeError("Eastmoney limit-pool fields missing: " + ", ".join(sorted(missing)))
    if pool == "zt":
        streak = _int(row["lbc"], "lbc")
    elif pool == "dt":
        streak = _int(row["days"], "days") if row.get("days") is not None else None
    else:
        streak = None
        zttj = row.get("zttj")
        if isinstance(zttj, dict) and zttj.get("ct") is not None:
            streak = _int(zttj["ct"], "zttj.ct")
    return {
        "code": str(row["c"]),
        "name": str(row["n"]),
        "streak": streak,
        "limit_time": _fmt_limit_time(row[time_field]),
    }


SW_INDUSTRY_CODES_PATH = Path(__file__).resolve().parents[2] / "data" / "market" / "sw_industry_codes.csv"


@lru_cache(maxsize=1)
def _sw_industry_prefix_map() -> tuple[frozenset[str], dict[str, str]]:
    """从申万行业表构建 4 字截断前缀到全称的唯一映射（修复东财 hybk 4 字截断）。"""
    names: set[str] = set()
    if SW_INDUSTRY_CODES_PATH.is_file():
        with SW_INDUSTRY_CODES_PATH.open("r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                raw = (row.get("l2") or "").strip().rstrip("ⅡⅢ")
                if raw:
                    names.add(raw)
    exact = frozenset(names)
    buckets: dict[str, list[str]] = {}
    for name in sorted(exact):
        if len(name) > 4:
            buckets.setdefault(name[:4], []).append(name)
    unique_prefixes = {k: v[0] for k, v in buckets.items() if len(v) == 1 and k not in exact}
    return exact, unique_prefixes


def _normalize_industry(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 4:
        exact, unique_prefixes = _sw_industry_prefix_map()
        if text not in exact and text in unique_prefixes:
            return unique_prefixes[text]
    return text


def _limit_zt_row(row: dict) -> dict:
    required = {"c", "n", "lbc", "fbt", "lbt", "fund", "zbc", "hybk", "zdp", "amount", "hs"}
    missing = required - set(row)
    if missing:
        raise RuntimeError("Eastmoney ZT fields missing: " + ", ".join(sorted(missing)))
    return {
        "code": str(row["c"]),
        "name": str(row["n"]),
        "streak": _int(row["lbc"], "lbc"),
        "first_seal": _fmt_limit_time(row["fbt"]),
        "last_seal": _fmt_limit_time(row["lbt"]),
        "seal_fund": _number(row["fund"]),
        "break_times": _int(row["zbc"], "zbc"),
        "industry": _normalize_industry(row["hybk"]),
        "pct": _number(row["zdp"]),
        "amount": _number(row["amount"]),
        "turnover": _number(row["hs"]),
        "reason": None,
        **_limit_zttj_fields(row),
    }


def _limit_zttj_fields(row: dict) -> dict:
    zttj = row.get("zttj")
    if not isinstance(zttj, dict):
        zttj = {}
    return {
        "zt_days": _int(zttj["days"], "zttj.days") if zttj.get("days") is not None else None,
        "zt_ct": _int(zttj["ct"], "zttj.ct") if zttj.get("ct") is not None else None,
    }


def _limit_zb_row(row: dict) -> dict:
    return {
        "code": str(row["c"]),
        "name": str(row["n"]),
        "pct": _number(row.get("zdp")),
        "first_seal": _fmt_limit_time(row.get("fbt")),
        "break_times": _int(row["zbc"], "zbc") if row.get("zbc") is not None else None,
        "amount": _number(row.get("amount")),
        "turnover": _number(row.get("hs")),
        "amplitude": _number(row.get("zf")),
        "industry": _normalize_industry(row.get("hybk")),
        **_limit_zttj_fields(row),
    }


def _limit_dt_row(row: dict) -> dict:
    return {
        "code": str(row["c"]),
        "name": str(row["n"]),
        "pct": _number(row.get("zdp")),
        "last_seal": _fmt_limit_time(row.get("lbt")),
        "seal_fund": _number(row.get("fund")),
        "board_amount": _number(row.get("fba")),
        "days": _int(row["days"], "days") if row.get("days") is not None else None,
        "open_times": _int(row["oc"], "oc") if row.get("oc") is not None else None,
        "amount": _number(row.get("amount")),
        "turnover": _number(row.get("hs")),
        "industry": _normalize_industry(row.get("hybk")),
    }


def _yesterday_pool_row(row: dict) -> dict:
    required = {"c", "n", "p", "zdp", "hs", "yfbt", "ylbc", "hybk"}
    missing = required - set(row)
    if missing:
        raise RuntimeError("Eastmoney yesterday-ZT fields missing: " + ", ".join(sorted(missing)))
    raw_price = _number(row["p"])
    # 东财涨停/昨涨停接口价格字段 p 单位为厘（0.001 元），转为元保留 3 位小数。
    close = round(raw_price / 1000.0, 3) if raw_price is not None else None
    return {
        "code": str(row["c"]),
        "name": str(row["n"]),
        "close": close,
        "pct": _number(row["zdp"]),
        "turnover": _number(row["hs"]),
        "first_seal": _fmt_limit_time(row["yfbt"]),
        "level": _int(row["ylbc"], "ylbc"),
        "industry": _normalize_industry(row["hybk"]),
    }


def _promotion_summary(yesterday_rows: list[dict], today_rows: list[dict]) -> tuple[dict, dict]:
    previous = [_yesterday_pool_row(row) for row in yesterday_rows]
    today = [_limit_zt_row(row) for row in today_rows]
    today_by_code = {row["code"]: row for row in today}
    pct_values = [row["pct"] for row in previous if row["pct"] is not None]
    sentiment = {
        "yzt_n": len(pct_values),
        "yzt_mean_pct": statistics.mean(pct_values) if pct_values else None,
        "yzt_median_pct": statistics.median(pct_values) if pct_values else None,
        "yzt_up_share": (
            sum(value > 0 for value in pct_values) / len(pct_values) if pct_values else None
        ),
    }
    levels: dict[int, list[dict]] = {}
    for row in previous:
        levels.setdefault(row["level"], []).append(row)
    promotion_rows = []
    total_previous = 0
    total_up = 0
    grouped: dict[str, dict[str, int]] = {}
    for level, rows in sorted(levels.items()):
        key = "5+" if level >= 5 else str(level)
        counts = grouped.setdefault(key, {"n_prev": 0, "n_up": 0})
        counts["n_prev"] += len(rows)
        counts["n_up"] += sum(
            today_by_code.get(row["code"], {}).get("streak") == row["level"] + 1
            for row in rows
        )
        total_previous += len(rows)
        total_up += sum(
            today_by_code.get(row["code"], {}).get("streak") == row["level"] + 1
            for row in rows
        )
    for key, counts in grouped.items():
        promotion_rows.append({"k": key, **counts})
    return sentiment, {
        "levels": promotion_rows,
        "n_prev_total": total_previous,
        "n_up_total": total_up,
        "rate": total_up / total_previous if total_previous else None,
    }


def limit_pools(date_value: str, client: EMClient | None = None) -> dict:
    compact_date = date_value.replace("-", "")
    if not re.fullmatch(r"\d{8}", compact_date):
        raise ValueError(f"date must be YYYY-MM-DD or YYYYMMDD: {date_value!r}")
    client = client or EMClient()
    pools = {}
    for kind, endpoint, sort in LIMIT_POOLS:
        url = f"{EM_POOL_URL}/{endpoint}"
        params = {
            "ut": LIMIT_UT,
            "dpt": "wz.ztzt",
            "Pageindex": 0,
            "pagesize": 10000,
            "sort": sort,
            "date": compact_date,
        }
        payload = client.get_json(
            url, params, headers={"Referer": "https://quote.eastmoney.com/"}
        )
        pools[kind] = _parse_pool(payload, compact_date)
    yesterday_payload = client.get_json(
        f"{EM_POOL_URL}/getYesterdayZTPool",
        {
            "ut": LIMIT_UT,
            "dpt": "wz.ztzt",
            "Pageindex": 0,
            "pagesize": 10000,
            "sort": "zs:desc",
            "date": compact_date,
        },
        headers={"Referer": "https://quote.eastmoney.com/"},
    )
    yesterday_rows = _parse_pool(yesterday_payload, compact_date)
    zt, zb, dt = (pools[k] for k in ("zt", "zb", "dt"))
    zt_rows = [_limit_zt_row(row) for row in zt]
    sentiment, promotion = _promotion_summary(yesterday_rows, zt)
    streak_dist: dict[str, int] = {}
    for row in zt:
        streak = _int(row["lbc"], "lbc")
        key = str(streak)
        streak_dist[key] = streak_dist.get(key, 0) + 1
    total = len(zt) + len(zb)
    return {
        "date": compact_date,
        "zt": len(zt),
        "zb": len(zb),
        "dt": len(dt),
        "break_rate": len(zb) / total if total else None,
        "max_streak": max((int(row["lbc"]) for row in zt), default=0),
        "streak_dist": dict(sorted(streak_dist.items(), key=lambda item: int(item[0]))),
        "top20": {
            kind: [_limit_display_row(row, kind) for row in pool[:20]]
            for kind, pool in pools.items()
        },
        "zt_rows": zt_rows,
        "zb_rows": [_limit_zb_row(row) for row in zb],
        "dt_rows": [_limit_dt_row(row) for row in dt],
        "yesterday_rows": [_yesterday_pool_row(row) for row in yesterday_rows],
        "sentiment": sentiment,
        "promotion": promotion,
    }


def _row_list(value, field: str) -> list[dict]:
    if isinstance(value, dict):
        rows = list(value.values())
    elif isinstance(value, list):
        rows = value
    else:
        raise RuntimeError(f"{field} must be a list or object")
    if any(not isinstance(row, dict) for row in rows):
        raise RuntimeError(f"{field} contains a non-object row")
    return rows


def _payload_diff(payload: dict, source: str) -> list[dict]:
    data = payload.get("data")
    if not isinstance(data, dict) or "diff" not in data:
        raise RuntimeError(f"{source} response lacks data.diff")
    return _row_list(data["diff"], f"{source} data.diff")


def _parse_breadth(payload: dict) -> dict:
    rows = _payload_diff(payload, "Eastmoney breadth")
    required = {"f12", "f14", "f104", "f105", "f106", "f6"}
    indices = []
    for row in rows:
        missing = required - set(row)
        if missing:
            raise RuntimeError("Eastmoney breadth fields missing: " + ", ".join(sorted(missing)))
        indices.append(
            {
                "code": str(row["f12"]),
                "name": str(row["f14"]),
                "up": _int(row["f104"], "f104"),
                "down": _int(row["f105"], "f105"),
                "flat": _int(row["f106"], "f106"),
                "amount_yuan": _number(row["f6"]),
            }
        )
        if indices[-1]["amount_yuan"] is None:
            raise RuntimeError("Eastmoney breadth f6 is not numeric")
    if len(indices) != 2:
        raise RuntimeError(f"Eastmoney breadth returned {len(indices)} index rows; expected 2")
    return {
        "up": sum(row["up"] for row in indices),
        "down": sum(row["down"] for row in indices),
        "flat": sum(row["flat"] for row in indices),
        "amount_yuan": sum(row["amount_yuan"] or 0 for row in indices),
        "indices": indices,
        "snapshot_at": _now(),
        "note": "这是实时快照，仅在收盘后同日运行时有效。" + DESCRIPTIVE_NOTE,
    }


def _split_theme_reason(reason: str) -> list[str]:
    if not isinstance(reason, str):
        raise RuntimeError("THS theme reason is not a string")
    return [
        tag
        for raw in reason.split("+")
        if (tag := raw.strip().strip(" \t\r\n“”\"'"))
    ]


def _theme_tags(rows: list[dict]) -> list[dict]:
    tag_codes: dict[str, set[str]] = {}
    for row in rows:
        missing = {"code", "reason"} - set(row)
        if missing:
            raise RuntimeError("THS theme tag fields missing: " + ", ".join(sorted(missing)))
        for tag in _split_theme_reason(row["reason"]):
            tag_codes.setdefault(tag, set()).add(str(row["code"]))
    tags = [
        {"tag": tag, "n": len(codes), "codes": sorted(codes)}
        for tag, codes in tag_codes.items()
    ]
    tags.sort(key=lambda row: (-row["n"], row["tag"]))
    return tags[:30]


def _parse_themes(payload: dict) -> dict:
    if "data" not in payload or not isinstance(payload["data"], list):
        raise RuntimeError("THS harden response lacks data array")
    if payload.get("errocode") not in (None, 0, "0"):
        raise RuntimeError(f"THS harden error: {payload.get('errormsg', '')}")
    rows = []
    for item in payload["data"]:
        if not isinstance(item, dict):
            raise RuntimeError("THS harden row is not an object")
        required = {"name", "code", "reason"}
        missing = required - set(item)
        if missing:
            raise RuntimeError("THS harden fields missing: " + ", ".join(sorted(missing)))
        code = str(item["code"])
        row = {
            "code": code,
            "name": str(item["name"]),
            "reason": item["reason"],
            "pct": _number(item.get("zhangfu")),
            "turnover": _number(item.get("huanshou")),
            "amount": _number(item.get("chengjiaoe")),
        }
        rows.append(row)
    return {"harden_rows": rows, "tags": _theme_tags(payload["data"])}


def _rank_board_strength(
    rows: list[dict],
    zt_codes: set[str] | None,
    tag_codes: dict[str, set[str]] | None,
):
    for row in rows:
        row["zt_n"] = (
            len(zt_codes & tag_codes.get(row["name"], set()))
            if tag_codes is not None and zt_codes is not None
            else None
        )
    rows.sort(
        key=lambda row: (
            row["zt_n"] is None,
            -(row["zt_n"] or 0),
            -(row["pct"] if row["pct"] is not None else float("-inf")),
        )
    )
    return rows[:30]


def _parse_board_strength(payload: dict, zt_codes: set[str] | None, tag_codes: dict[str, set[str]] | None):
    rows = _payload_diff(payload, "Eastmoney concept boards")
    required = {"f12", "f14", "f3", "f6", "f104", "f105", "f128", "f136", "f140"}
    output = []
    for item in rows:
        missing = required - set(item)
        if missing:
            raise RuntimeError("Eastmoney concept fields missing: " + ", ".join(sorted(missing)))
        name = str(item["f14"])
        if name.startswith("昨日"):
            continue
        up = _int(item["f104"], "f104")
        down = _int(item["f105"], "f105")
        output.append(
            {
                "code": str(item["f12"]),
                "name": name,
                "pct": _number(item["f3"]),
                "amount": _number(item["f6"]),
                "up": up,
                "down": down,
                "up_share": up / (up + down) if up + down else None,
                "leader_name": str(item["f128"]) if item["f128"] is not None else None,
                "leader_code": str(item["f140"]) if item["f140"] is not None else None,
                "leader_pct": _number(item["f136"]),
            }
        )
    return _rank_board_strength(output, zt_codes, tag_codes)


def _parse_sina_concept_boards(
    text: str,
    zt_codes: set[str] | None,
    tag_codes: dict[str, set[str]] | None,
) -> list[dict]:
    match = re.search(
        r"^\s*var\s+S_Finance_bankuai_class\s*=\s*(\{.*\})\s*;?\s*$",
        text.lstrip("\ufeff"),
        re.DOTALL,
    )
    if not match:
        raise RuntimeError("Sina concept-board response lacks S_Finance_bankuai_class")
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise RuntimeError("Sina concept-board response is not valid JSON") from exc
    if not isinstance(payload, dict) or not payload:
        raise RuntimeError("Sina concept-board response is empty")

    output = []
    for key, value in payload.items():
        if not isinstance(value, str):
            raise RuntimeError("Sina concept-board row is not a string")
        fields = value.split(",")
        if len(fields) < 8:
            raise RuntimeError("Sina concept-board row lacks required fields")
        code, name = fields[0].strip() or str(key), fields[1].strip()
        if not code or not name:
            raise RuntimeError("Sina concept-board row lacks code/name")
        if name.startswith("昨日"):
            continue
        output.append(
            {
                "code": code,
                "name": name,
                "pct": _number(fields[5]),
                "amount": _number(fields[7]),
                "up": None,
                "down": None,
                "up_share": None,
                "leader_code": fields[8].strip() or None if len(fields) > 8 else None,
                "leader_pct": _number(fields[9]) if len(fields) > 9 else None,
                "leader_name": fields[12].strip() or None if len(fields) > 12 else None,
            }
        )
    return _rank_board_strength(output, zt_codes, tag_codes)


def _parse_ths_hot(payload: dict) -> list[dict]:
    data = payload.get("data")
    if not isinstance(data, dict) or "stock_list" not in data:
        raise RuntimeError("THS hot response lacks data.stock_list")
    rows = _row_list(data["stock_list"], "THS hot stock_list")
    output = []
    for item in rows[:50]:
        required = {"order", "code", "name", "rate", "rise_and_fall", "hot_rank_chg"}
        missing = required - set(item)
        if missing:
            raise RuntimeError("THS hot fields missing: " + ", ".join(sorted(missing)))
        tag = item.get("tag")
        if tag is not None and not isinstance(tag, dict):
            raise RuntimeError("THS hot tag must be an object when present")
        concepts = (tag or {}).get("concept_tag", [])
        if not isinstance(concepts, list):
            raise RuntimeError("THS hot tag.concept_tag must be an array")
        output.append(
            {
                "rank": _int(item["order"], "order"),
                "code": str(item["code"]),
                "name": str(item["name"]),
                "heat": _number(item["rate"]),
                "pct": _number(item["rise_and_fall"]),
                "rank_chg": _number(item["hot_rank_chg"]),
                "concepts": [str(value) for value in concepts],
                "popularity_tag": (
                    str(tag["popularity_tag"]) if tag and tag.get("popularity_tag") is not None else None
                ),
            }
        )
    return output


def _parse_em_hot_rank(payload: dict, quotes_payload: dict) -> list[dict]:
    if "data" not in payload:
        raise RuntimeError("Eastmoney hot-rank response lacks data")
    ranked = _row_list(payload["data"], "Eastmoney hot-rank data")
    quotes = _payload_diff(quotes_payload, "Eastmoney hot-rank quote")
    quote_fields = {"f12", "f14", "f2", "f3"}
    quote_by_code = {}
    for row in quotes:
        missing = quote_fields - set(row)
        if missing:
            raise RuntimeError("Eastmoney hot quote fields missing: " + ", ".join(sorted(missing)))
        quote_by_code[str(row["f12"])] = {
            "name": str(row["f14"]),
            "price": _number(row["f2"]),
            "pct": _number(row["f3"]),
        }
    output = []
    for item in ranked[:50]:
        required = {"sc", "rk", "hisRc"}
        missing = required - set(item)
        if missing:
            raise RuntimeError("Eastmoney hot-rank fields missing: " + ", ".join(sorted(missing)))
        source_code = str(item["sc"])
        if len(source_code) < 6:
            raise RuntimeError(f"invalid Eastmoney hot-rank code: {source_code!r}")
        code = source_code[-6:]
        quote = quote_by_code.get(code)
        if quote is None:
            raise RuntimeError(f"Eastmoney hot-rank quote missing for {code}")
        output.append(
            {
                "rank": _int(item["rk"], "rk"),
                "code": code,
                **quote,
                "rank_chg": _number(item["hisRc"]),
            }
        )
    return output


def _parse_dragon_tiger(payload: dict, asof: str) -> dict:
    result = payload.get("result")
    if not isinstance(result, dict) or "data" not in result:
        raise RuntimeError("Eastmoney LHB response lacks result.data")
    rows = result["data"]
    if not isinstance(rows, list):
        raise RuntimeError("Eastmoney LHB result.data must be an array")
    required = {
        "TRADE_DATE",
        "SECURITY_CODE",
        "SECURITY_NAME_ABBR",
        "EXPLANATION",
        "CLOSE_PRICE",
        "CHANGE_RATE",
        "BILLBOARD_NET_AMT",
        "TURNOVERRATE",
    }
    grouped = {}
    for item in rows:
        if not isinstance(item, dict):
            raise RuntimeError("Eastmoney LHB row is not an object")
        missing = required - set(item)
        buy_field = "BUY_AMT" if "BUY_AMT" in item else "BILLBOARD_BUY_AMT"
        sell_field = "SELL_AMT" if "SELL_AMT" in item else "BILLBOARD_SELL_AMT"
        if buy_field not in item:
            missing.add("BUY_AMT/BILLBOARD_BUY_AMT")
        if sell_field not in item:
            missing.add("SELL_AMT/BILLBOARD_SELL_AMT")
        if missing:
            raise RuntimeError("Eastmoney LHB fields missing: " + ", ".join(sorted(missing)))
        trade_date = str(item["TRADE_DATE"])[:10]
        if trade_date != asof:
            raise RuntimeError(f"Eastmoney LHB TRADE_DATE {trade_date} does not match {asof}")
        code = str(item["SECURITY_CODE"])
        if code not in grouped:
            grouped[code] = {
                "code": code,
                "name": str(item["SECURITY_NAME_ABBR"]),
                "reason": [],
                "close": _number(item["CLOSE_PRICE"]),
                "pct": _number(item["CHANGE_RATE"]),
                "net": _number(item["BILLBOARD_NET_AMT"]),
                "buy": _number(item[buy_field]),
                "sell": _number(item[sell_field]),
                "turnover": _number(item["TURNOVERRATE"]),
            }
        reason = item["EXPLANATION"]
        if reason and str(reason) not in grouped[code]["reason"]:
            grouped[code]["reason"].append(str(reason))
    stocks = list(grouped.values())
    for row in stocks:
        row["reason"] = "；".join(row["reason"])
    return {
        "date": str(rows[0]["TRADE_DATE"])[:10] if rows else asof,
        "n_stocks": len(stocks),
        "top_buy": sorted(stocks, key=lambda row: row["net"] or 0, reverse=True)[:20],
        "top_sell": sorted(stocks, key=lambda row: row["net"] or 0)[:10],
    }


def _cls_query(params: dict[str, str]) -> tuple[str, str]:
    qs = "&".join(f"{key}={params[key]}" for key in sorted(params))
    sign = hashlib.md5(hashlib.sha1(qs.encode("utf-8")).hexdigest().encode("ascii")).hexdigest()
    return qs, sign


def _parse_cls_news(payload: dict) -> list[dict]:
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("roll_data"), list):
        raise RuntimeError("CLS response lacks data.roll_data")
    rows = []
    for item in data["roll_data"][:30]:
        if not isinstance(item, dict) or not {"title", "brief", "ctime"} <= set(item):
            raise RuntimeError("CLS roll item lacks title, brief, or ctime")
        title = str(item["title"] or str(item["brief"] or "")[:80])
        stamp = _number(item["ctime"])
        if stamp is None:
            raise RuntimeError("CLS ctime is not a timestamp")
        row = {
            "source": "财联社",
            "time": datetime.fromtimestamp(stamp, ZoneInfo("Asia/Shanghai")).strftime(
                "%Y-%m-%d %H:%M"
            ),
            "title": title,
        }
        for field in ("shareurl", "share_url", "detail_url", "url"):
            if item.get(field):
                row["url"] = str(item[field])
                break
        rows.append(row)
    return rows


def _parse_em_news(payload: dict) -> list[dict]:
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("fastNewsList"), list):
        raise RuntimeError("Eastmoney fast-news response lacks data.fastNewsList")
    rows = []
    for item in data["fastNewsList"][:30]:
        if not isinstance(item, dict) or not {"title", "summary", "showTime"} <= set(item):
            raise RuntimeError("Eastmoney fast-news item lacks title, summary, or showTime")
        title = str(item["title"] or str(item["summary"] or "")[:80])
        try:
            stamp = pd.Timestamp(str(item["showTime"]))
            if pd.isna(stamp):
                raise ValueError("timestamp is not a date")
            stamp = (
                stamp.tz_localize("Asia/Shanghai")
                if stamp.tzinfo is None
                else stamp.tz_convert("Asia/Shanghai")
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"invalid Eastmoney showTime: {item['showTime']!r}") from exc
        row = {
            "source": "东方财富",
            "time": stamp.strftime("%Y-%m-%d %H:%M"),
            "title": title,
        }
        for field in ("shareUrl", "share_url", "detailUrl", "detail_url", "url"):
            if item.get(field):
                row["url"] = str(item[field])
                break
        rows.append(row)
    return rows


def fetch_breadth(
    client: EMClient | None = None,
    session=None,
    zt_rows: list[dict] | None = None,
    dt_rows: list[dict] | None = None,
) -> dict:
    client = client or EMClient()
    payload = client.get_json(
        EM_ULIST_URL,
        {
            "secids": "1.000001,0.399001",
            "fields": "f12,f14,f104,f105,f106,f6",
            "fltt": "2",
            "invt": "2",
        },
    )
    result = _parse_breadth(payload)
    limit_sets_available = zt_rows is not None and dt_rows is not None
    zt_codes = (
        {_normalize_limit_code(row.get("code")) for row in zt_rows}
        if limit_sets_available else None
    )
    dt_codes = (
        {_normalize_limit_code(row.get("code")) for row in dt_rows}
        if limit_sets_available else None
    )
    try:
        sina_rows = _sina_pages(
            session or requests.Session(),
            SINA_NODE_URL,
            {"sort": "symbol", "asc": 1, "node": "hs_a"},
            100,
        )
        result.update(_sina_breadth_dist(sina_rows, zt_codes, dt_codes))
    except Exception as exc:  # noqa: BLE001 — distribution is optional to index breadth
        result.update(
            dist=None,
            dist_n=None,
            dist_source="sina hs_a",
            dist_limit_sets=limit_sets_available,
            dist_error=_error(exc),
        )
    return result


def select_previous_market_snapshot(snapshots: list[dict], asof: str) -> dict | None:
    current_date = pd.Timestamp(asof).date()
    candidates = []
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        try:
            snapshot_date = pd.Timestamp(snapshot.get("asof")).date()
            breadth = snapshot.get("breadth")
            if not isinstance(breadth, dict):
                continue
            amount = _number(breadth.get("amount_yuan"))
        except (TypeError, ValueError, RuntimeError):
            continue
        if snapshot_date < current_date and amount is not None and math.isfinite(amount):
            candidates.append((snapshot_date, amount))
    if not candidates:
        return None
    snapshot_date, amount = max(candidates, key=lambda item: item[0])
    return {"asof": snapshot_date.isoformat(), "amount_yuan": amount}


def load_previous_market_snapshot(prev_dir: Path | None, asof: str) -> dict | None:
    if prev_dir is None or not prev_dir.is_dir():
        return None
    snapshots = []
    for path in prev_dir.glob("????-??-??.json"):
        try:
            snapshots.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return select_previous_market_snapshot(snapshots, asof)


def fetch_themes(asof: str, session=None) -> dict:
    session = session or requests.Session()
    url = f"{THS_HARDEN_URL}/date/{asof}/orderby/date/orderway/desc/charset/GBK/"
    response = session.get(url, headers={"User-Agent": UA}, timeout=15)
    response.raise_for_status()
    return _parse_themes(response.json())


def fetch_board_strength(
    zt_rows: list[dict] | None,
    themes: dict | None,
    client=None,
    session=None,
    source_info: dict | None = None,
) -> list[dict]:
    client = client or EMClient()
    session = session or requests.Session()
    tag_codes = None
    if themes is not None:
        tag_codes = {}
        for row in themes["harden_rows"]:
            for tag in _split_theme_reason(row["reason"]):
                tag_codes.setdefault(tag, set()).add(row["code"])
    zt_codes = {row["code"] for row in zt_rows} if zt_rows is not None else None
    params = {
        "fs": "m:90+t:3",
        "fid": "f3",
        "po": "1",
        "pz": "500",
        "pn": "1",
        "fields": "f12,f14,f3,f6,f104,f105,f128,f136,f140",
    }
    errors = []
    for url in (EM_BOARD_STRENGTH_URL, EM_BOARD_STRENGTH_FALLBACK_URL):
        host = urlparse(url).hostname or "unknown"
        try:
            payload = client.get_json(url, params)
            rows = _parse_board_strength(payload, zt_codes, tag_codes)
            info = {"provider": "eastmoney", "url_host": host}
            if errors:
                info["fallback_from"] = "; ".join(errors)
            if source_info is not None:
                source_info.update(info)
            return rows
        except Exception as exc:  # noqa: BLE001 — try the next provider on any source failure
            errors.append(f"{host}: {_error(exc)}")

    try:
        response = session.get(
            SINA_CONCEPT_BOARD_URL,
            params={"param": "class"},
            headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn/"},
            timeout=15,
            allow_redirects=True,
        )
        response.raise_for_status()
        text = response.content.decode("gbk")
        rows = _parse_sina_concept_boards(text, zt_codes, tag_codes)
        info = {
            "provider": "sina",
            "url_host": SINA_BOARD_HOST,
            "fallback_from": "; ".join(errors),
        }
        if source_info is not None:
            source_info.update(info)
        return rows
    except Exception as exc:  # noqa: BLE001 — preserve independent source failure
        if source_info is not None:
            source_info.update(
                {
                    "provider": None,
                    "url_host": SINA_BOARD_HOST,
                    "fallback_from": "; ".join(errors),
                }
            )
        errors.append(f"{SINA_BOARD_HOST}: {_error(exc)}")
        raise RuntimeError("Board-strength providers failed: " + "; ".join(errors)) from exc


def fetch_ths_hot(session=None) -> list[dict]:
    session = session or requests.Session()
    response = session.get(
        THS_HOT_URL,
        params={"stock_type": "a", "type": "day", "list_type": "normal"},
        headers={"User-Agent": UA},
        timeout=15,
    )
    response.raise_for_status()
    return _parse_ths_hot(response.json())


def fetch_em_hot_rank(client=None) -> list[dict]:
    client = client or EMClient()
    payload = client.post_json(
        EM_HOT_RANK_URL,
        {
            "appId": "appId01",
            "globalId": "786e4c21-70dc-435a-93bb-38",
            "marketType": "",
            "pageNo": 1,
            "pageSize": 50,
        },
        headers={"User-Agent": UA},
    )
    ranked = _row_list(payload.get("data"), "Eastmoney hot-rank data")
    if not ranked:
        return []
    secids = []
    for item in ranked[:50]:
        if "sc" not in item:
            raise RuntimeError("Eastmoney hot-rank row lacks sc")
        code = str(item["sc"])
        market_code = code[:2].upper()
        prefix = {"SZ": "0.", "SH": "1.", "BJ": "0."}.get(market_code)
        if prefix is None:
            raise RuntimeError(f"unknown Eastmoney hot-rank market: {code!r}")
        secids.append(prefix + code[2:])
    quotes_payload = client.get_json(
        EM_ULIST_URL,
        {
            "ut": "f057cbcbce2a86e2866ab8877db1d059",
            "fltt": "2",
            "invt": "2",
            "fields": "f14,f3,f12,f2",
            "secids": ",".join(secids),
        },
        headers={"Referer": "https://quote.eastmoney.com/"},
    )
    return _parse_em_hot_rank(payload, quotes_payload)


def fetch_dragon_tiger(asof: str, client=None) -> dict:
    client = client or EMClient()
    payload = client.get_json(
        EM_DATACENTER_URL,
        {
            "reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
            "columns": "ALL",
            "filter": f"(TRADE_DATE>='{asof}')(TRADE_DATE<='{asof}')",
            "pageSize": "500",
            "sortColumns": "BILLBOARD_NET_AMT",
            "sortTypes": "-1",
            "source": "WEB",
            "client": "WEB",
        },
    )
    return _parse_dragon_tiger(payload, asof)


def fetch_cls_news(session=None) -> list[dict]:
    session = session or requests.Session()
    params = {
        "appName": "CailianpressWeb",
        "os": "web",
        "sv": "7.7.5",
        "last_time": "",
        "refresh_type": "1",
        "rn": "50",
    }
    qs, sign = _cls_query(params)
    response = session.get(
        f"{CLS_ROLL_URL}?{qs}&sign={sign}",
        headers={"User-Agent": UA, "Referer": "https://www.cls.cn/"},
        timeout=15,
    )
    response.raise_for_status()
    return _parse_cls_news(response.json())


def fetch_em_news(client: EMClient | None = None) -> list[dict]:
    client = client or EMClient()
    payload = client.get_json(
        EM_FAST_NEWS_URL,
        {
            "client": "web",
            "biz": "web_724",
            "fastColumn": 102,
            "sortEnd": "",
            "pageSize": 50,
            "req_trace": str(uuid.uuid4()),
        },
        headers={"Referer": "https://kuaixun.eastmoney.com/"},
    )
    return _parse_em_news(payload)


def _json_from_js(text: str) -> dict | list:
    starts = [(text.find(mark), mark) for mark in ("{", "[") if text.find(mark) >= 0]
    if not starts:
        raise RuntimeError("HKEX response does not contain a JSON object")
    start, opening = min(starts)
    closing = "}" if opening == "{" else "]"
    end = text.rfind(closing)
    if end <= start:
        raise RuntimeError("HKEX response does not contain a complete JSON value")
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RuntimeError("HKEX JavaScript payload is not valid JSON") from exc
    if not isinstance(value, (dict, list)):
        raise RuntimeError("HKEX JavaScript payload is not an object or array")
    return value


def _norm_label(value) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(value).lower())


def _hkex_pairs(payload: dict) -> list[tuple[str, str, object]]:
    pairs = []

    def walk(node, path=()):
        if isinstance(node, dict):
            label = node.get("label", node.get("name", node.get("title")))
            value = node.get("value", node.get("amount"))
            if label is not None and value is not None:
                pairs.append(("/".join((*path, str(label))), str(label), value))
            for key, child in node.items():
                if key not in {"label", "name", "title", "value", "amount"}:
                    if isinstance(child, (str, int, float)) and not isinstance(child, bool):
                        pairs.append(("/".join(path), str(key), child))
                    walk(child, (*path, str(key)))
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    pairs.append(("/".join(path), str(item[0]), item[-1]))
                else:
                    walk(item, path)

    walk(payload)
    return pairs


def _parse_northbound(text: str) -> dict:
    payload = _json_from_js(text)
    fields = {}
    if isinstance(payload, list):
        for market in payload:
            name = str(market.get("market", "")) if isinstance(market, dict) else ""
            market_norm = _norm_label(name)
            if "northbound" not in market_norm or "southbound" in market_norm:
                continue
            exchange = "sse" if "sse" in market_norm else "szse" if "szse" in market_norm else None
            if exchange is None:
                continue
            for content in market.get("content", []):
                table = content.get("table", {}) if isinstance(content, dict) else {}
                if table.get("classname") != "tradingTable":
                    continue
                schema = table.get("schema")
                rows = table.get("tr")
                if not isinstance(schema, list) or not schema or not isinstance(schema[0], list):
                    raise RuntimeError("HKEX Northbound trading table lacks schema")
                if not isinstance(rows, list) or len(rows) != len(schema[0]):
                    raise RuntimeError("HKEX Northbound trading table schema/row count mismatch")
                for label, row in zip(schema[0], rows, strict=True):
                    metric = _northbound_metric(label)
                    if metric is None:
                        continue
                    cells = row.get("td") if isinstance(row, dict) else None
                    if not isinstance(cells, list) or len(cells) != 1:
                        raise RuntimeError(f"HKEX Northbound row has unexpected shape for {label}")
                    cell = cells[0]
                    if not isinstance(cell, list) or not cell:
                        raise RuntimeError(f"HKEX Northbound row has no value for {label}")
                    raw_value = cell[0]
                    fields[f"{exchange}_{metric}"] = (
                        _int(str(raw_value).replace(",", ""), metric)
                        if metric == "trades"
                        else _number(raw_value)
                    )
    else:
        for path, label, value in _hkex_pairs(payload):
            combined = _norm_label(f"{path}/{label}")
            if any(token in combined for token in ("southbound", "南向", "港股通")):
                continue
            exchange = None
            if any(token in combined for token in ("shanghai", "sse", "沪股通")):
                exchange = "sse"
            elif any(token in combined for token in ("shenzhen", "szse", "深股通")):
                exchange = "szse"
            metric = _northbound_metric(label)
            if exchange and metric:
                fields[f"{exchange}_{metric}"] = (
                    _int(str(value).replace(",", ""), metric)
                    if metric == "trades"
                    else _number(value)
                )

    required = {
        "sse_turnover",
        "szse_turnover",
        "sse_trades",
        "szse_trades",
        "sse_etf_turnover",
        "szse_etf_turnover",
    }
    missing = required - set(fields)
    if missing:
        raise RuntimeError(
            "HKEX response lacks expected Northbound turnover/trade fields: "
            + ", ".join(sorted(missing))
        )
    return {
        "sse_nb_turnover": fields["sse_turnover"],
        "szse_nb_turnover": fields["szse_turnover"],
        "sse_nb_trades": fields["sse_trades"],
        "szse_nb_trades": fields["szse_trades"],
        "sse_nb_etf_turnover": fields["sse_etf_turnover"],
        "szse_nb_etf_turnover": fields["szse_etf_turnover"],
    }


def _northbound_metric(label: str) -> str | None:
    label_norm = _norm_label(label)
    if "etfturnover" in label_norm or "etf成交额" in label_norm:
        return "etf_turnover"
    if "tradecount" in label_norm or "numberoftrades" in label_norm or "成交笔数" in label_norm:
        return "trades"
    if "totalturnover" in label_norm or "总成交额" in label_norm:
        return "turnover"
    return None


def hkex_northbound(date_value: str, session=None) -> dict | None:
    compact_date = date_value.replace("-", "")
    if not re.fullmatch(r"\d{8}", compact_date):
        raise ValueError(f"date must be YYYY-MM-DD or YYYYMMDD: {date_value!r}")
    url = HKEX_URL.format(date=compact_date)
    response = (session or requests.Session()).get(
        url, headers={"User-Agent": UA}, timeout=15, allow_redirects=True
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    response.encoding = response.encoding or "utf-8"
    return _parse_northbound(response.text)


def _parse_index_valuation_rows(frame: pd.DataFrame, code: str) -> pd.DataFrame:
    frame = frame.copy()
    frame.columns = [re.sub(r"\s+", "", str(col)) for col in frame.columns]
    required = {"日期Date", "指数代码IndexCode", *INDEX_FIELDS}
    missing = required - set(frame.columns)
    if missing:
        raise RuntimeError("CSIndex valuation columns missing: " + ", ".join(sorted(missing)))
    rows = []
    for row in frame.to_dict("records"):
        code_value = str(row["指数代码IndexCode"]).strip()
        if code_value.endswith(".0"):
            code_value = code_value[:-2]
        actual_code = code_value.zfill(6)
        if actual_code != code:
            raise RuntimeError(f"CSIndex returned code {actual_code}, expected {code}")
        raw_date = row["日期Date"]
        if isinstance(raw_date, (int, float)) and not pd.isna(raw_date):
            stamp = pd.to_datetime(raw_date, unit="D", origin="1899-12-30")
        else:
            stamp = pd.to_datetime(raw_date, errors="raise")
        rows.append(
            {
                "date": stamp.date().isoformat(),
                "pe1": _number(row["市盈率1（总股本）P/E1"]),
                "pe2": _number(row["市盈率2（计算用股本）P/E2"]),
                "dy1": _number(row["股息率1（总股本）D/P1"]),
                "dy2": _number(row["股息率2（计算用股本）D/P2"]),
            }
        )
    if not rows:
        raise RuntimeError("CSIndex valuation file is empty")
    values = pd.DataFrame(rows).sort_values("date")
    if values["date"].duplicated().any():
        raise RuntimeError("CSIndex valuation file has duplicate dates")
    return values


def _latest_index_valuation(values: pd.DataFrame) -> dict:
    latest = values.iloc[-1]
    return {
        "date": latest["date"],
        "pe1": latest["pe1"],
        "pe2": latest["pe2"],
        "dy1": latest["dy1"],
        "dy2": latest["dy2"],
    }


def _parse_index_valuation(frame: pd.DataFrame, code: str) -> dict:
    return _latest_index_valuation(_parse_index_valuation_rows(frame, code))


def _fetch_legu_index_pe(code: str) -> pd.DataFrame:
    import akshare as ak

    return ak.stock_index_pe_lg(symbol=LEGUGU_INDEX_NAMES[code])


def _legu_pe_percentile(frame: pd.DataFrame, current_pe1: float, asof: str) -> dict:
    frame = frame.copy()
    frame.columns = [re.sub(r"\s+", "", str(col)) for col in frame.columns]
    required = {"日期", "静态市盈率"}
    missing = required - set(frame.columns)
    if missing:
        raise RuntimeError("Legu PE history columns missing: " + ", ".join(sorted(missing)))

    history = pd.DataFrame(
        {
            "date": pd.to_datetime(frame["日期"], errors="coerce"),
            "pe": pd.to_numeric(frame["静态市盈率"], errors="coerce"),
        }
    )
    history = history.dropna(subset=["date", "pe"])
    history = history.loc[history["pe"].map(math.isfinite)]
    history = history.loc[history["date"] <= pd.Timestamp(asof).normalize()]
    history = history.sort_values("date").drop_duplicates("date", keep="last")
    if history.empty:
        raise RuntimeError(f"Legu PE history has no valid samples as of {asof}")

    cutoff = pd.Timestamp(asof).normalize() - pd.DateOffset(years=10)
    samples = history.loc[history["date"] >= cutoff]
    if history["date"].min() > cutoff:
        samples = history
    start = samples["date"].min()
    return {
        "pe_pct10y": float((samples["pe"] <= float(current_pe1)).mean()),
        "pe_pct_source": PE_PCT_SOURCE,
        "pe_pct_n": len(samples),
        "pe_pct_start": start.date().isoformat(),
        "pe_pct_error": None,
    }


def _update_csindex_valuation_cache(
    code: str, values: pd.DataFrame, cache_dir: Path = INDEX_VALUATION_CACHE
) -> str | None:
    cache_dir = Path(cache_dir)
    path = cache_dir / f"{code}.parquet"
    columns = ("date", "pe1", "pe2", "dy1", "dy2")
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        if path.exists():
            cached = pd.read_parquet(path)
            missing = set(columns) - set(cached.columns)
            if missing:
                raise RuntimeError(
                    "cached CSIndex valuation columns missing: " + ", ".join(sorted(missing))
                )
            cached = cached.loc[:, columns]
        else:
            cached = pd.DataFrame(columns=columns)
        fresh = values.loc[:, columns].copy()
        merged = (
            pd.concat([cached, fresh], ignore_index=True)
            if not cached.empty
            else fresh
        )
        merged["date"] = pd.to_datetime(merged["date"], errors="coerce")
        merged = merged.dropna(subset=["date"])
        merged["date"] = merged["date"].dt.strftime("%Y-%m-%d")
        merged = (
            merged.sort_values("date")
            .drop_duplicates("date", keep="last")
            .reset_index(drop=True)
        )
        temporary = path.with_name(path.name + ".tmp")
        try:
            merged.to_parquet(temporary, index=False)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    except Exception as exc:
        return _error(exc)
    return None


def csindex_valuation(
    code: str, session=None, cache_dir: Path = INDEX_VALUATION_CACHE
) -> dict:
    if code not in INDEX_CODES:
        raise ValueError(f"unsupported CSIndex code: {code}")
    url = CSINDEX_URL.format(code=code)
    response = (session or requests.Session()).get(
        url, headers={"User-Agent": UA}, timeout=(10, 40)
    )
    response.raise_for_status()
    try:
        frame = pd.read_excel(BytesIO(response.content), dtype=str)
    except (ImportError, ValueError, OSError) as exc:
        raise RuntimeError("CSIndex did not return a parseable valuation workbook") from exc
    values = _parse_index_valuation_rows(frame, code)
    result = _latest_index_valuation(values)
    cache_error = _update_csindex_valuation_cache(code, values, cache_dir)
    try:
        if result["pe1"] is None:
            raise RuntimeError("CSIndex PE1 is missing; cannot calculate percentile")
        result.update(
            _legu_pe_percentile(
                _fetch_legu_index_pe(code), result["pe1"], result["date"]
            )
        )
    except Exception as exc:
        result.update(
            {
                "pe_pct10y": None,
                "pe_pct_source": PE_PCT_SOURCE,
                "pe_pct_n": 0,
                "pe_pct_start": None,
                "pe_pct_error": _error(exc),
            }
        )
    if cache_error:
        result["csindex_cache_error"] = f"CSIndex daily cache update failed: {cache_error}"
    return result


def _cached_margin_frame(cache: Path) -> pd.DataFrame:
    required = (cache / "sse_margin.parquet", cache / "szse_margin.parquet")
    if not all(path.exists() for path in required):
        return pd.DataFrame()
    return load_margin(cache)


def _merge_margin_frames(base: pd.DataFrame, fresh: pd.DataFrame) -> pd.DataFrame:
    if base.empty:
        merged = fresh.copy()
    elif fresh.empty:
        merged = base.copy()
    else:
        base = base.copy()
        fresh = fresh.copy()
        base["date"] = pd.to_datetime(base["date"]).dt.normalize()
        fresh["date"] = pd.to_datetime(fresh["date"]).dt.normalize()
        dates = pd.DatetimeIndex(sorted(set(base["date"]) | set(fresh["date"])))
        merged = base.set_index("date").reindex(dates)
        merged.update(fresh.set_index("date").reindex(dates))
        merged.index.name = "date"
        merged = merged.reset_index()
    if not merged.empty:
        merged["date"] = pd.to_datetime(merged["date"]).dt.normalize()
        merged = merged.sort_values("date").drop_duplicates("date", keep="last")
        merged["avail_date"] = merged["date"].shift(-1)
        merged = merged.reset_index(drop=True)
    return merged


def _refresh_margin_frame(asof: str, cache: Path) -> tuple[pd.DataFrame, str | None, pd.DatetimeIndex]:
    cache = Path(cache)
    try:
        base = _cached_margin_frame(cache)
    except Exception as exc:
        base = pd.DataFrame()
        cache_error = _error(exc)
    else:
        cache_error = None

    asof_date = pd.Timestamp(asof).normalize()
    available = 0
    if not base.empty:
        base["avail_date"] = pd.to_datetime(base["avail_date"], errors="coerce")
        available = int((base["avail_date"].notna() & (base["avail_date"] <= asof_date)).sum())
    lookback_days = 60 if base.empty or available < 21 else 30
    start_date = asof_date - pd.Timedelta(days=lookback_days)
    calendar = pd.DatetimeIndex([])
    try:
        recent_sse = fetch_sse(start_date.strftime("%Y%m%d"), asof_date.strftime("%Y%m%d"))
        if recent_sse.empty or "date" not in recent_sse:
            raise RuntimeError(
                f"SSE margin fetcher returned no rows from {start_date.date()} to {asof_date.date()}"
            )
        recent_sse["date"] = pd.to_datetime(recent_sse["date"]).dt.normalize()
        recent_sse = recent_sse.loc[
            (recent_sse["date"] >= start_date) & (recent_sse["date"] <= asof_date)
        ].sort_values("date").drop_duplicates("date", keep="last")
        if recent_sse.empty:
            raise RuntimeError(
                f"SSE margin fetcher returned no rows from {start_date.date()} to {asof_date.date()}"
            )
        calendar = pd.DatetimeIndex(recent_sse["date"])
        errors = []
        if cache_error:
            errors.append(f"cached margin read failed: {cache_error}")

        with tempfile.TemporaryDirectory(prefix="market-margin-") as directory:
            temp_cache = Path(directory)
            recent_sse.to_parquet(temp_cache / "sse_margin.parquet", index=False)
            szse_path = temp_cache / "szse_margin.parquet"
            missing_dates = set()
            try:
                fetch_szse(calendar, szse_path, pause=0.8)
            except Exception as exc:
                errors.append(f"SZSE margin fetcher failed: {_error(exc)}")
                missing_dates.update(value.date().isoformat() for value in calendar)

            if not szse_path.exists():
                pd.DataFrame(columns=["date", *SZSE_RENAME]).to_parquet(szse_path, index=False)
            szse = pd.read_parquet(szse_path)
            failed_path = szse_path.with_suffix(".failed.json")
            if failed_path.exists():
                failed = json.loads(failed_path.read_text(encoding="utf-8"))
                missing_dates.update(str(row[0]) for row in failed if row)
            szse_dates = set()
            if "date" in szse:
                szse_dates = set(
                    pd.to_datetime(szse["date"], errors="coerce").dt.normalize().dropna()
                )
            missing_dates.update(
                value.date().isoformat() for value in calendar if value not in szse_dates
            )
            fresh = load_margin(temp_cache)

        merged = _merge_margin_frames(base, fresh)
        merged.attrs["missing_dates"] = sorted(missing_dates)
        return merged, "; ".join(errors) or None, calendar
    except Exception as exc:
        return base, "; ".join(part for part in (cache_error, _error(exc)) if part), calendar


def _margin_snapshot(asof: str, cache: Path = MARGIN_CACHE) -> dict:
    frame, refresh_error, trading_dates = _refresh_margin_frame(asof, cache)
    if frame.empty:
        reason = f"margin data unavailable after refresh: {refresh_error}" if refresh_error else "margin cache contains no rows"
        raise RuntimeError(reason)
    missing_dates = list(frame.attrs.get("missing_dates", []))
    frame = frame.sort_values("date").reset_index(drop=True)
    frame["date"] = pd.to_datetime(frame["date"])
    frame["avail_date"] = pd.to_datetime(frame["avail_date"])
    asof_date = pd.Timestamp(asof).normalize()
    complete = frame.loc[
        frame[["fin_balance_sse", "fin_balance_szse", "fin_balance_all", "total_balance_all"]]
        .notna()
        .all(axis=1)
    ]
    eligible = complete.loc[
        complete["avail_date"].notna()
        & (complete["avail_date"] <= asof_date)
        & (complete["date"] <= asof_date)
    ]
    if eligible.empty:
        raise RuntimeError(f"margin cache has no T+1-available rows as of {asof}")
    latest = eligible.iloc[-1]
    prior = eligible.iloc[-21] if len(eligible) >= 21 else None
    fields = ("fin_balance_all", "total_balance_all")
    result = {
        "asof": latest["date"].date().isoformat(),
        "date": latest["date"].date().isoformat(),
        "latest_date": latest["date"].date().isoformat(),
        "available_date": latest["avail_date"].date().isoformat(),
        "rows_available": len(eligible),
        "_missing_dates": missing_dates,
    }
    for field in ("fin_balance_sse", "fin_balance_szse"):
        result[field] = _number(latest[field])
    calendar = trading_dates
    if len(calendar) == 0:
        calendar = pd.DatetimeIndex(frame["date"].dropna().unique())
    if len(calendar) == 0 or (
        latest["avail_date"] < asof_date
        and not ((calendar > latest["avail_date"]) & (calendar <= asof_date)).any()
    ):
        calendar = pd.bdate_range(latest["avail_date"] + pd.Timedelta(days=1), asof_date)
    trading_days_stale = int(((calendar > latest["avail_date"]) & (calendar <= asof_date)).sum())
    result["stale"] = trading_days_stale > 5
    result["trading_days_stale"] = trading_days_stale
    if refresh_error:
        result["_refresh_error"] = refresh_error
    for field in fields:
        value = _number(latest[field])
        result[field] = value
        prior_value = _number(prior[field]) if prior is not None else None
        result[f"{field}_change_20d"] = value - prior_value if value is not None and prior_value is not None else None
        result[f"{field}_change_20d_pct"] = (
            (value / prior_value - 1) if value is not None and prior_value not in (None, 0) else None
        )
    return result


def _source_meta(url_host: str, ok: bool, error: str | None = None) -> dict:
    result = {"url_host": url_host, "fetched_at": _now(), "ok": ok}
    if error:
        result["error"] = error
    return result


def _error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


def fetch_market(
    asof: str,
    em_client: EMClient | None = None,
    http_session=None,
    previous_dir: Path | None = None,
) -> dict:
    em = em_client or EMClient()
    session = http_session or requests.Session()
    sources = {}
    board_flow = {
        "evidence": "descriptive",
        "note": "东财板块资金流为订单规模分类估算，非交易所官方数据；"
        + DESCRIPTIVE_NOTE
        + "新浪口径为板块内个股流入−流出净额（按成交方向估算），不是东财按单笔金额划分的主力口径；只有当日，没有 5/10 日。",
        "provider": {kind: None for kind in BOARD_FS},
        **{kind: [] for kind in BOARD_FS},
    }
    board_frames = []
    for kind in BOARD_FS:
        host = "push2delay.eastmoney.com"
        try:
            if kind == "region":
                frame = board_flow_snapshot(
                    kind,
                    em,
                    urls=(EM_BOARD_STRENGTH_URL, EM_BOARD_STRENGTH_FALLBACK_URL),
                )
            else:
                frame = board_flow_snapshot(kind, em)
            board_flow[kind] = frame.to_dict("records")
            board_flow["provider"][kind] = "eastmoney"
            board_frames.append(frame)
            source = _source_meta(
                frame.attrs.get("url_host", host), True
            )
            source["provider"] = "eastmoney"
            sources[f"board_flow_{kind}"] = source
        except Exception as exc:
            eastmoney_error = _error(exc)
            try:
                if kind == "region":
                    frame = sina_region_flow_snapshot(session)
                else:
                    frame = sina_board_flow_snapshot(kind, session)
                board_flow[kind] = frame.to_dict("records")
                board_flow["provider"][kind] = "sina"
                board_frames.append(frame)
                source = _source_meta(SINA_BOARD_HOST, True)
                source["fallback_from"] = eastmoney_error
                sources[f"board_flow_{kind}"] = source
            except Exception as sina_exc:
                source = _source_meta(SINA_BOARD_HOST, False, _error(sina_exc))
                source["fallback_from"] = eastmoney_error
                sources[f"board_flow_{kind}"] = source

    history_sample = None
    history_snapshot_provider = board_flow["provider"]["industry"]
    history_verify_reason = (
        "snapshot 来自新浪，无法交叉核对列顺序"
        if history_snapshot_provider != "eastmoney"
        else None
    )
    history_code = None
    reference_board = history_snapshot_provider != "eastmoney"
    try:
        industry = board_flow["industry"]
        if not industry:
            raise RuntimeError("industry board snapshot unavailable; cannot query history")
        snapshot = industry[0]
        history_code = (
            EM_HISTORY_REFERENCE_BK if reference_board else snapshot["code"]
        )
        history = board_flow_history(history_code, em)
        if not reference_board:
            verified_fields = _verify_history_order(snapshot, history, asof)
            verified = True
            verify_reason = None
        else:
            verified_fields = []
            verified = False
            verify_reason = history_verify_reason
        history_sample = {
            "code": history_code,
            "reference_board": reference_board,
            "rows": history.to_dict("records"),
            "column_order_verified": verified,
            "verified": verified,
            "verified_asof": asof,
            "matched_fields": verified_fields,
        }
        if verify_reason:
            history_sample["verify_reason"] = verify_reason
        source = _source_meta(
            history.attrs.get("url_host", "push2his.eastmoney.com"), True
        )
        source.update(
            provider="eastmoney",
            code=history_code,
            reference_board=reference_board,
            verified=verified,
        )
        if verify_reason:
            source["verify_reason"] = verify_reason
        sources["board_flow_history"] = source
    except Exception as exc:
        source = _source_meta(
            "push2his.eastmoney.com", False, _error(exc)
        )
        source["provider"] = "eastmoney"
        if history_code is not None:
            source.update(code=history_code, reference_board=reference_board)
        if history_verify_reason:
            source.update(verified=False, verify_reason=history_verify_reason)
        sources["board_flow_history"] = source
    board_flow["history_sample"] = history_sample

    limit_section = {"evidence": "descriptive", "note": DESCRIPTIVE_NOTE}
    try:
        limit_section.update(limit_pools(asof, em))
        sources["limit_pools"] = _source_meta(em.url_host, True)
    except Exception as exc:
        limit_section["data"] = None
        sources["limit_pools"] = _source_meta(
            "push2ex.eastmoney.com", False, _error(exc)
        )

    themes_section = {
        "evidence": "descriptive",
        "note": "同花顺题材涨停统计，只作标签与当日归类。" + DESCRIPTIVE_NOTE,
    }
    themes_data = None
    try:
        themes_data = fetch_themes(asof, session)
        themes_section.update(themes_data)
        sources["themes"] = _source_meta("zx.10jqka.com.cn", True)
        reasons = {row["code"]: row["reason"] for row in themes_data["harden_rows"]}
        for row in limit_section.get("zt_rows", []):
            row["reason"] = reasons.get(row["code"])
    except Exception as exc:
        themes_section["data"] = None
        sources["themes"] = _source_meta("zx.10jqka.com.cn", False, _error(exc))

    breadth_section = {
        "evidence": "descriptive",
        "note": "实时市场宽度快照；仅在收盘后同日运行时有效。" + DESCRIPTIVE_NOTE,
    }
    try:
        limit_rows_available = sources["limit_pools"]["ok"]
        zt_rows = limit_section.get("zt_rows") if limit_rows_available else None
        dt_rows = limit_section.get("dt_rows") if limit_rows_available else None
        breadth_data = fetch_breadth(em, session, zt_rows, dt_rows)
        previous = load_previous_market_snapshot(previous_dir, asof)
        breadth_data["amount_prev_yuan"] = previous["amount_yuan"] if previous else None
        breadth_data["amount_prev_date"] = previous["asof"] if previous else None
        breadth_section.update(breadth_data)
        sources["breadth"] = _source_meta(em.url_host, True)
        if breadth_data.get("dist_error"):
            sources["breadth"]["dist_error"] = breadth_data["dist_error"]
    except Exception as exc:
        breadth_section["data"] = None
        sources["breadth"] = _source_meta("push2delay.eastmoney.com", False, _error(exc))

    board_strength_section = {
        "evidence": "descriptive",
        "note": "按涨停家数排序，相同再按涨幅。" + DESCRIPTIVE_NOTE,
        "provider": None,
    }
    board_strength_source = {}
    try:
        zt_rows = limit_section.get("zt_rows") if sources["limit_pools"]["ok"] else None
        board_strength_section["rows"] = fetch_board_strength(
            zt_rows,
            themes_data,
            em,
            session=session,
            source_info=board_strength_source,
        )
        provider = board_strength_source.get("provider", "eastmoney")
        board_strength_section["provider"] = provider
        source = _source_meta(
            board_strength_source.get("url_host", em.url_host), True
        )
        source["provider"] = provider
        if board_strength_source.get("fallback_from"):
            source["fallback_from"] = board_strength_source["fallback_from"]
        sources["board_strength"] = source
    except Exception as exc:
        board_strength_section["data"] = None
        board_strength_section["provider"] = board_strength_source.get("provider")
        source = _source_meta(
            board_strength_source.get("url_host", "push2.eastmoney.com"),
            False,
            _error(exc),
        )
        source["provider"] = board_strength_source.get("provider")
        if board_strength_source.get("fallback_from"):
            source["fallback_from"] = board_strength_source["fallback_from"]
        sources["board_strength"] = source

    hot_section = {
        "evidence": "descriptive",
        "note": "热榜仅反映来源自身排序与标签。" + DESCRIPTIVE_NOTE,
        "ths": None,
        "eastmoney": None,
    }
    try:
        hot_section["ths"] = fetch_ths_hot(session)
        sources["hot_ths"] = _source_meta("dq.10jqka.com.cn", True)
    except Exception as exc:
        sources["hot_ths"] = _source_meta("dq.10jqka.com.cn", False, _error(exc))
    try:
        hot_section["eastmoney"] = fetch_em_hot_rank(em)
        sources["hot_eastmoney"] = _source_meta("emappdata.eastmoney.com", True)
    except Exception as exc:
        sources["hot_eastmoney"] = _source_meta(
            "emappdata.eastmoney.com", False, _error(exc)
        )

    dragon_tiger_section = {
        "evidence": "descriptive",
        "note": "盘后龙虎榜按证券代码汇总；不展示营业部或席位。" + DESCRIPTIVE_NOTE,
    }
    try:
        dragon_tiger_section.update(fetch_dragon_tiger(asof, em))
        sources["dragon_tiger"] = _source_meta("datacenter-web.eastmoney.com", True)
    except Exception as exc:
        dragon_tiger_section["data"] = None
        sources["dragon_tiger"] = _source_meta(
            "datacenter-web.eastmoney.com", False, _error(exc)
        )

    news_section = {
        "evidence": "descriptive",
        "note": "标题来自第三方，只作资讯索引，不进入模型。" + DESCRIPTIVE_NOTE,
        "cls": None,
        "eastmoney": None,
    }
    try:
        news_section["cls"] = fetch_cls_news(session)
        sources["news_cls"] = _source_meta("www.cls.cn", True)
    except Exception as exc:
        sources["news_cls"] = _source_meta("www.cls.cn", False, _error(exc))
    try:
        news_section["eastmoney"] = fetch_em_news(em)
        sources["news_eastmoney"] = _source_meta("np-weblist.eastmoney.com", True)
    except Exception as exc:
        sources["news_eastmoney"] = _source_meta(
            "np-weblist.eastmoney.com", False, _error(exc)
        )

    northbound = {
        "evidence": "descriptive",
        "note": "HKEX 仅列成交额、交易笔数与 ETF 成交额；2024-08 后不提供买卖额或净流入。"
        + DESCRIPTIVE_NOTE,
    }
    try:
        value = hkex_northbound(asof, session)
        northbound["data"] = value
        sources["northbound"] = _source_meta(
            "www.hkex.com.hk", True
        )
    except Exception as exc:
        northbound["data"] = None
        sources["northbound"] = _source_meta("www.hkex.com.hk", False, _error(exc))

    valuation = {
        "evidence": "descriptive",
        "note": "PE1/PE2 与股息率取中证官方；PE 10 年分位使用乐咕月度静态 PE1 历史计算。"
        + DESCRIPTIVE_NOTE,
        "indices": {},
    }
    for code in INDEX_CODES:
        try:
            value = csindex_valuation(code, session)
            valuation["indices"][code] = value
            sources[f"index_valuation_{code}"] = _source_meta(
                "oss-ch.csindex.com.cn", True
            )
        except Exception as exc:
            valuation["indices"][code] = None
            sources[f"index_valuation_{code}"] = _source_meta(
                "oss-ch.csindex.com.cn", False, _error(exc)
            )

    margin_section = {
        "evidence": "descriptive",
        "note": "使用上交所与深交所官方两融日报刷新，余额按 T+1 可用日期展示；超过 5 个交易日标记 stale。"
        + DESCRIPTIVE_NOTE,
    }
    try:
        margin_data = _margin_snapshot(asof)
        refresh_error = margin_data.pop("_refresh_error", None)
        missing_dates = margin_data.pop("_missing_dates", [])
        margin_section["data"] = margin_data
        errors = []
        if refresh_error:
            errors.append(f"margin refresh failed: {refresh_error}")
        trading_days_stale = margin_data.get("trading_days_stale")
        age_exceeds_limit = (
            trading_days_stale > 5
            if trading_days_stale is not None
            else bool(margin_data["stale"])
        )
        if age_exceeds_limit:
            errors.append(
                "margin stale: latest_date="
                f"{margin_data['latest_date']}, "
                f"{trading_days_stale} trading days since availability"
            )
        balance_sse = margin_data.get("fin_balance_sse")
        balance_szse = margin_data.get("fin_balance_szse")
        if balance_sse is not None and balance_szse is not None:
            ratio = balance_szse / balance_sse if balance_sse > 0 else float("inf")
            if not 0.3 <= ratio <= 3:
                errors.append(f"SZSE/SSE ratio out of range: {ratio:.4f}")
        source = _source_meta("sse.szse.official", not errors, "; ".join(errors) or None)
        source.update(
            provider="sse.szse.official",
            asof=margin_data.get("asof", margin_data.get("latest_date")),
            stale=bool(age_exceeds_limit or margin_data["stale"] or missing_dates),
            missing_dates=missing_dates,
            trading_days_stale=trading_days_stale,
        )
        sources["margin"] = source
    except Exception as exc:
        margin_section["data"] = None
        source = _source_meta("sse.szse.official", False, _error(exc))
        source.update(
            provider="sse.szse.official",
            asof=None,
            stale=True,
            missing_dates=[],
            trading_days_stale=None,
        )
        sources["margin"] = source

    return {
        "asof": asof,
        "generated_at": _now(),
        "sources": sources,
        "board_flow": board_flow,
        "limit_pools": limit_section,
        "breadth": breadth_section,
        "themes": themes_section,
        "board_strength": board_strength_section,
        "hot": hot_section,
        "dragon_tiger": dragon_tiger_section,
        "news": news_section,
        "northbound": northbound,
        "valuation": valuation,
        "margin": margin_section,
        "notes": [DESCRIPTIVE_NOTE],
        "_board_frames": board_frames,
    }


def write_snapshot(
    payload: dict,
    out: Path,
    board_dir: Path = Path("data/market/board_flow"),
) -> tuple[Path, Path, Path | None]:
    out.mkdir(parents=True, exist_ok=True)
    asof = payload["asof"]
    latest_path = out / "market_latest.json"
    dated_path = out / f"market_{asof}.json"
    public_payload = {key: value for key, value in payload.items() if not key.startswith("_")}
    text = json.dumps(public_payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    latest_path.write_text(text, encoding="utf-8")
    dated_path.write_text(text, encoding="utf-8")

    frames = payload.get("_board_frames", [])
    if frames:
        board_frame = pd.concat(frames, ignore_index=True)
    else:
        board_frame = pd.DataFrame(columns=BOARD_COLUMNS)
    board_path = None
    if len(board_frame) > 0:
        board_dir.mkdir(parents=True, exist_ok=True)
        board_path = board_dir / f"{asof}.csv.gz"
        board_frame.to_csv(
            board_path,
            index=False,
            columns=BOARD_COLUMNS,
            compression="gzip",
        )
    return latest_path, dated_path, board_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date")
    parser.add_argument("--out", type=Path, default=Path("web/mock/data/market"))
    parser.add_argument("--prev-dir", type=Path)
    args = parser.parse_args(argv)
    asof = args.date
    if asof is None:
        from .trading_date import latest_closed_trading_day

        asof = latest_closed_trading_day()
    pd.Timestamp(asof)
    payload = fetch_market(asof, previous_dir=args.prev_dir)
    latest, dated, board = write_snapshot(payload, args.out)
    public = {key: value for key, value in payload.items() if not key.startswith("_")}
    row_counts = {
        kind: len(payload["board_flow"][kind]) for kind in BOARD_FS
    }
    print(
        json.dumps(
            {
                "latest": str(latest),
                "dated": str(dated),
                "board_csv": str(board) if board is not None else None,
                "board_rows": row_counts,
                "limit_pool_counts": {
                    key: public["limit_pools"].get(key)
                    for key in ("zt", "zb", "dt")
                    if key in public["limit_pools"]
                },
                "sources": public["sources"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
