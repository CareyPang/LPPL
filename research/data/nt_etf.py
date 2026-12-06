from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import date, datetime
from html import unescape
from pathlib import Path
from statistics import median

import pandas as pd
import requests

from . import etf_minute, nt_futures, nt_margin, nt_options, nt_theme
from .sources import UA, rate_limit
from .tencent_sina import tencent_raw

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE_PATH = ROOT / "data/nt_etf/universe.json"
SSE_URL = "https://query.sse.com.cn/commonQuery.do"
SZSE_URL = "https://fund.szse.cn/api/report/ShowReport/data"
REQUEST_ATTEMPTS = 3
GAP_LOOKBACK_DAYS = 370
HOLDER_PAGE = "https://stock.finance.sina.com.cn/fundInfo/view/FundInfo_JJCYR.php"
HOLDER_API = "https://stock.finance.sina.com.cn/fundInfo/api/openapi.php/CaihuiFundInfoService.getFundHolder"
HOLDER_STRUCTURE_URL = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx"
TURNOVER_URL = "https://qt.gtimg.cn/"
CFFEX_URL = "http://www.cffex.com.cn/sj/ccpm/{ym}/{dd}/{product}_1.csv"
NT_MATCH = ("中央汇金", "汇金资管", "汇金资产管理", "汇金投资", "社保基金", "全国社保", "社会保障基金", "证金", "中国证券金融", "国新", "诚通")
GROUPS = (("中央汇金", ("中央汇金",)), ("汇金资管", ("汇金资管", "汇金资产管理", "汇金投资")), ("社保基金", ("社保基金", "全国社保", "社会保障基金")), ("证金公司", ("证金", "中国证券金融")), ("国新诚通", ("国新", "诚通")))
INDEX_BY_CATEGORY = {
    "沪深300": "sh000300", "科创50": "sh000688", "创业板": "sz399006",
    "中证1000": "sh000852", "中证500": "sh000905", "上证50": "sh000016",
    "中证A500": "sh000510", "创业板50": "sz399673", "中证800": "sh000906",
    "深证100": "sz399330", "上证180": "sh000010", "上证180金融": "sh000018",
    "MSCI A50": "sh000985",
}
ALL_SHARE_INDEX = "sh000985"
NOTE = "汇金重仓 ETF 份额变化（申赎估算）。全市场申赎合计，不能全部归因于国家队；不进入模型。"
FLAG_MIN_YI = 5.0
FLAG_SHARE_PCT = 0.03
FLAG_MEDIAN_MULT = 5.0
FLAG_LOOKBACK = 60
FLAG_MIN_OBS = 20
FLAG_NOTE = "阈值为经验参数，不是监管标准；份额变化是全市场申赎，不能直接算作国家队买卖。"
HEADERS = {**UA, "Referer": "https://www.sse.com.cn/"}


def _number(value):
    if value is None or str(value).strip() in ("", "-", "--", "—"):
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"not numeric: {value!r}") from exc


def _request(session, url, **kwargs):
    """GET with rate limiting; a dropped connection is retried, HTTP errors are not."""
    for attempt in range(REQUEST_ATTEMPTS):
        rate_limit()
        try:
            response = session.get(url, timeout=25, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == REQUEST_ATTEMPTS - 1:
                raise
            continue
        response.raise_for_status()
        return response


def _parse_sse(payload: dict, day: str) -> dict[str, dict]:
    rows, page = payload.get("result"), payload.get("pageHelp")
    if not isinstance(rows, list) or not isinstance(page, dict):
        raise RuntimeError("SSE ETF response lacks result/pageHelp")
    total = int(page["total"])
    if len(rows) != total:
        raise RuntimeError(f"SSE total mismatch: {len(rows)} != {total}")
    if not rows:
        raise RuntimeError(f"SSE has no ETF shares for trading date {day}")
    out = {}
    for row in rows:
        if not {"SEC_CODE", "SEC_NAME", "STAT_DATE", "TOT_VOL"} <= set(row):
            raise RuntimeError("SSE row lacks required fields")
        if row["STAT_DATE"] != day:
            raise RuntimeError("SSE returned a different date")
        out[str(row["SEC_CODE"])] = {"name": row["SEC_NAME"], "shares_10k": _number(row["TOT_VOL"])}
    return out


def _parse_szse(payload: object) -> tuple[dict[str, float], tuple[str, int, int]]:
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        raise RuntimeError("SZSE response is not a table array")
    table = payload[0]
    meta, rows = table.get("metadata"), table.get("data")
    if not isinstance(meta, dict) or not isinstance(rows, list):
        raise RuntimeError("SZSE response lacks metadata/data")
    snap = (str(meta.get("txtStart", meta.get("subname", ""))), int(meta["pagecount"]), int(meta["recordcount"]))
    output = {}
    for row in rows:
        code = re.search(r"(\d{6})", str(row.get("sys_key", "")))
        size = re.search(r">([\d,.]+)</a>", str(row.get("dqgm", "")))
        if not code or not size:
            raise RuntimeError("SZSE row format changed")
        output[code.group(1)] = _number(size.group(1))
    return output, snap


def _parse_szse_history(payload: object) -> tuple[dict[str, float], int]:
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        raise RuntimeError("SZSE history response is not a table array")
    table = payload[0]
    meta, rows = table.get("metadata"), table.get("data")
    if not isinstance(meta, dict) or not isinstance(rows, list):
        raise RuntimeError("SZSE history lacks metadata/data")
    output = {}
    for row in rows:
        if not {"size_date", "current_size"} <= set(row):
            raise RuntimeError("SZSE history row lacks size_date/current_size")
        output[str(row["size_date"])[:10]] = _number(row["current_size"])
    return output, int(meta["pagecount"])


def _parse_holders(payload: dict) -> dict:
    data = payload.get("result", {}).get("data")
    if not isinstance(data, list):
        raise RuntimeError("holder response lacks result.data")
    nt = []
    for row in data:
        if not {"cyrmc", "cyfe", "zfeb"} <= set(row):
            raise RuntimeError("holder row lacks cyrmc/cyfe/zfeb")
        name = str(row["cyrmc"])
        if "联接" in name or not any(token in name for token in NT_MATCH):
            continue
        group = next(group for group, tokens in GROUPS if any(token in name for token in tokens))
        nt.append({"group": group, "name": name, "shares_yi": _number(row["cyfe"]) / 1e8, "ratio": _number(row["zfeb"])})
    nt_shares = sum(row["shares_yi"] for row in nt)
    nt_ratio = sum(row["ratio"] for row in nt)
    return {"nt": nt, "nt_shares_yi": nt_shares, "nt_ratio": nt_ratio}


def _parse_cffex(text: str, ymd: str, product: str) -> dict:
    rows = list(csv.reader(text.splitlines()))
    if len(rows) < 3 or rows[0][:4] != ["交易日", "合约", "排名", "成交量排名"]:
        raise RuntimeError("CFFEX rank CSV header changed")
    sub = [v.strip() for v in rows[1][3:12]]
    expected = ["会员简称", "成交量", "比上一交易日增减", "会员简称", "持买单量", "比上一交易日增减", "会员简称", "持卖单量", "比上一交易日增减"]
    if sub != expected:
        raise RuntimeError("CFFEX rank subheader changed")
    long = long_chg = short = short_chg = 0.0
    for row in rows[2:]:
        if len(row) < 12 or not row[2].strip().isdigit():
            continue
        if row[0].strip() != ymd:
            raise RuntimeError(f"CFFEX date mismatch: {row[0]!r}")
        if row[6].strip() == "中信期货(代客)":
            long += _number(row[7]) or 0
            long_chg += _number(row[8]) or 0
        if row[9].strip() == "中信期货(代客)":
            short += _number(row[10]) or 0
            short_chg += _number(row[11]) or 0
    return {"product": product, "long": long, "long_chg": long_chg, "short": short, "short_chg": short_chg,
            "net_short": short - long, "net_short_chg": short_chg - long_chg}


def flow_yuan(shares: float | None, previous: float | None, close: float | None) -> float | None:
    if shares is None or previous is None or close is None:
        return None
    return (shares - previous) * close


def _window(series: list, days: int) -> tuple[float | None, int]:
    values = [row[3] for row in series[-days:] if row[3] is not None]
    return (sum(values) if values else None, len(values))


def _latest_share_observations(series: list) -> tuple[list | None, list | None]:
    known = [row for row in series if row[1] is not None]
    return (known[-1] if known else None, known[-2] if len(known) > 1 else None)


def _sum_latest(group: list[dict], key: str) -> float | None:
    values = [item["latest"][key] for item in group if item["latest"][key] is not None]
    return sum(values) if values else None


def _shanghai_etf(session, day):
    params = {"sqlId":"COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L","STAT_DATE":day,"isPagination":"true",
              "pageHelp.pageSize":10000,"pageHelp.pageNo":1,"pageHelp.beginPage":1,"pageHelp.cacheSize":1,"pageHelp.endPage":1}
    return _parse_sse(_request(session, SSE_URL, params=params, headers={"Referer":"https://www.sse.com.cn/"}).json(), day)


def _szse_history(session, code, start, end):
    result = {}
    cursor = pd.Timestamp(start)
    while cursor <= pd.Timestamp(end):
        stop = min(cursor + pd.Timedelta(days=109), pd.Timestamp(end))
        page = 1
        expected = None
        while expected is None or page <= expected:
            params = {"SHOWTYPE":"JSON","CATALOGID":"fund_jjgm","TABKEY":"tab1","txtDm":code,
                      "txtStart":cursor.strftime("%Y-%m-%d"),"txtEnd":stop.strftime("%Y-%m-%d"),"PAGENO":page}
            payload = _request(session, SZSE_URL, params=params, headers={"Referer":"https://fund.szse.cn/"}).json()
            values, pagecount = _parse_szse_history(payload)
            if expected is None:
                expected = pagecount
            elif pagecount != expected:
                raise RuntimeError("SZSE history pagecount changed during pagination")
            result.update(values)
            page += 1
        cursor = stop + pd.Timedelta(days=1)
    return result


def _holders_superseded(holder, structure, latest_shares_yi):
    """A disclosed holding is out of date once a later report exists or it exceeds the fund's current shares.

    Returns (superseded, cap_yi): cap_yi is all institutional shares in the later report, an upper bound on the holding.
    """
    held = (holder or {}).get("nt_shares_yi")
    if held is None:
        return False, None
    held_date, later_date = (holder or {}).get("report_date"), (structure or {}).get("report_date")
    later = bool(held_date and later_date and later_date > held_date)
    total, inst = (structure or {}).get("total_shares_yi"), (structure or {}).get("inst_ratio")
    cap = total * inst / 100 if later and total is not None and inst is not None else None
    return later or (latest_shares_yi is not None and held > latest_shares_yi), cap


def _holders(session, code):
    page = _request(session, HOLDER_PAGE, params={"symbol":code}, headers={"Referer":"https://stock.finance.sina.com.cn/"}).content.decode("gbk", errors="replace")
    dates = re.findall(r'<option\s+value="(\d{4}-\d{2}-\d{2})"', page)
    if not dates:
        raise RuntimeError("holder page has no report dates")
    report_date = max(dates)
    payload = _request(session, HOLDER_API, params={"symbol":code,"date":report_date},
                       headers={"Referer":f"{HOLDER_PAGE}?symbol={code}"}).json()
    result = _parse_holders(payload)
    result["report_date"] = report_date
    result["checked_at"] = datetime.now().astimezone().isoformat()
    return result


def _parse_holder_structure(payload: str) -> dict:
    match = re.search(r'\bcontent\s*:\s*"((?:\\.|[^"\\])*)"', payload, re.S)
    if not match:
        raise RuntimeError("holder structure response lacks content")
    try:
        content = unescape(json.loads(f'"{match.group(1)}"'))
    except json.JSONDecodeError as exc:
        raise RuntimeError("holder structure content is not valid JavaScript text") from exc
    table = re.search(r"<table\b[^>]*>(.*?)</table>", content, re.I | re.S)
    if not table:
        raise RuntimeError("holder structure response lacks table")
    rows = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table.group(1), re.I | re.S):
        cells = re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, re.I | re.S)
        if cells:
            values = [
                re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", "", cell))).strip()
                for cell in cells
            ]
            rows.append(values)
    expected = ["公告日期", "机构持有比例", "个人持有比例", "内部持有比例", "总份额（亿份）"]
    if not rows or rows[0] != expected:
        raise RuntimeError(f"holder structure header changed: {rows[0] if rows else None!r}")
    records = []
    for row in rows[1:]:
        if len(row) != len(expected):
            raise RuntimeError("holder structure row has unexpected column count")
        try:
            report_date = date.fromisoformat(row[0]).isoformat()
        except ValueError as exc:
            raise RuntimeError(f"invalid holder structure report date: {row[0]!r}") from exc
        ratios = [_structure_number(value) for value in row[1:4]]
        records.append(
            {
                "report_date": report_date,
                "inst_ratio": ratios[0],
                "retail_ratio": ratios[1],
                "internal_ratio": ratios[2],
                "total_shares_yi": _structure_number(row[4]),
            }
        )
    if not records:
        raise RuntimeError("holder structure table has no data rows")
    records.sort(key=lambda record: record["report_date"], reverse=True)
    return {**records[0], "history": records[1:4]}


def _structure_number(value):
    cleaned = value.replace("%", "").replace("％", "").strip()
    if cleaned in {"", "-", "--", "---", "—"}:
        return None
    return _number(cleaned)


def _holder_structure(session, code):
    response = _request(
        session,
        HOLDER_STRUCTURE_URL,
        params={"type": "cyrjg", "code": code},
        headers={"Referer": "https://fundf10.eastmoney.com/"},
    )
    return _parse_holder_structure(response.text)


def _holder_structure_with_fallback(session, code, previous):
    checked = pd.to_datetime((previous or {}).get("checked_at"), errors="coerce", utc=True)
    if pd.notna(checked) and (pd.Timestamp.now(tz="UTC") - checked).days < 7:
        return previous, None
    try:
        result = _holder_structure(session, code)
        result["checked_at"] = datetime.now().astimezone().isoformat()
        return result, None
    except Exception as exc:
        fallback = previous or {
            "report_date": None,
            "inst_ratio": None,
            "retail_ratio": None,
            "internal_ratio": None,
            "total_shares_yi": None,
            "history": [],
            "checked_at": None,
        }
        return fallback, f"{code}: {type(exc).__name__}: {exc}"


def _flag_flow_series(series: list) -> list:
    output = []
    previous_flows = []
    for index, row in enumerate(series):
        day, shares, close, flow = row[:4]
        previous_shares = series[index - 1][1] if index else None
        share_pct = (
            abs(shares - previous_shares) / previous_shares
            if shares is not None and previous_shares is not None and previous_shares > 0
            else None
        )
        prior_window = previous_flows[-FLAG_LOOKBACK:]
        n_obs = len(prior_window)
        median_mult = None
        median_trigger = False
        if flow is not None and n_obs >= FLAG_MIN_OBS:
            typical = median(prior_window)
            median_trigger = abs(flow) >= FLAG_MEDIAN_MULT * typical
            if typical > 0:
                median_mult = abs(flow) / typical
        flag = None
        if flow is not None and abs(flow) >= FLAG_MIN_YI:
            share_trigger = share_pct is not None and share_pct >= FLAG_SHARE_PCT
            if share_trigger or median_trigger:
                flag = "large_in" if flow > 0 else "large_out"
        basis = {
            "share_pct": round(share_pct, 6) if share_pct is not None else None,
            "median_mult": round(median_mult, 6) if median_mult is not None else None,
            "n_obs": n_obs,
        }
        output.append([day, shares, close, flow, flag, basis])
        if flow is not None:
            previous_flows.append(abs(flow))
    return output


def _flags_latest(etfs: list[dict]) -> list[dict]:
    rows = [
        {
            "code": etf["code"],
            "name": etf["name"],
            "category": etf["category"],
            "flow_yi": etf["latest"]["flow_yi"],
            "flag": etf["latest"]["flag"],
            "flag_basis": etf["latest"]["flag_basis"],
        }
        for etf in etfs
        if etf["latest"]["flag"] is not None
    ]
    return sorted(rows, key=lambda row: abs(row["flow_yi"]), reverse=True)


def _flag_rule_text() -> str:
    return (
        f"|单日流量|≥{FLAG_MIN_YI:g}亿元，且（|份额变化|/前一日份额≥"
        f"{FLAG_SHARE_PCT:.0%}，或超过前{FLAG_LOOKBACK}个非空流量中位数的"
        f"{FLAG_MEDIAN_MULT:g}倍，中位数样本至少{FLAG_MIN_OBS}个）；缺失流量不标记且"
        "不计入中位数。"
    )


def _prices(universe, start, end):
    out, errors = {}, []
    for item in universe:
        symbol = item["exchange"].lower() + item["code"]
        try:
            frame = tencent_raw(symbol, start=start, end=end)
            out[item["code"]] = {str(pd.Timestamp(row.date).date()): float(row.close) for row in frame.itertuples()}
        except Exception as exc:
            errors.append(f"{item['code']}: {type(exc).__name__}: {exc}")
    return out, errors


def _parse_turnover(text: str, asof: str) -> dict[str, float]:
    """腾讯行情快照：第 30 项为行情时间，第 37 项为当日成交额（万元）。只收行情日等于 asof 的行，单位换成亿元。"""
    out = {}
    for line in text.split(";"):
        _, _, body = line.partition('="')
        parts = body.split("~")
        if len(parts) < 38 or len(parts[30]) < 8:
            continue
        day = f"{parts[30][:4]}-{parts[30][4:6]}-{parts[30][6:8]}"
        amount = _number(parts[37])
        if day == asof and amount is not None and amount >= 0:
            out[parts[2]] = amount / 1e4
    return out


def _turnover(universe, asof, session):
    symbols = ",".join(item["exchange"].lower() + item["code"] for item in universe)
    try:
        text = _request(session, TURNOVER_URL, params={"q": symbols}).content.decode("gbk", errors="replace")
        return _parse_turnover(text, asof), None
    except Exception as exc:
        return {}, f"{type(exc).__name__}: {exc}"


def _fetch_shares(universe, dates, start, end, session):
    sh, sz, sse_errors, szse_errors = {}, {}, [], []
    # Warm SSE cookies before querying the daily disclosure endpoint.
    try:
        _request(session, "https://www.sse.com.cn/", headers=HEADERS)
    except Exception as exc:
        sse_errors.append(f"warmup: {type(exc).__name__}: {exc}")
    for day in dates:
        try:
            sh[day] = _shanghai_etf(session, day)
        except Exception as exc:
            sse_errors.append(f"{day}: {type(exc).__name__}: {exc}")
    for item in universe:
        if item["exchange"] != "SZ":
            continue
        try:
            sz[item["code"]] = _szse_history(session, item["code"], start, end)
        except Exception as exc:
            szse_errors.append(f"{item['code']}: {type(exc).__name__}: {exc}")
    return sh, sz, sse_errors, szse_errors


def _gap_start(prev: dict, asof: str) -> str | None:
    """Earliest recent day on which any ETF has a price but no share count, so a failed day is refetched."""
    floor = (pd.Timestamp(asof) - pd.Timedelta(days=GAP_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    days = [
        row[0]
        for etf in prev.get("etfs", [])
        for row in etf.get("series", [])
        if len(row) > 1 and row[1] is None and floor <= row[0] <= asof
    ]
    return min(days) if days else None


def _load_previous(path):
    if not path or not Path(path).is_file():
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def fetch(asof: str, previous=None, backfill_start=None, session=None) -> dict:
    universe = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    prev = _load_previous(previous) if isinstance(previous, (str, Path)) else previous
    start = backfill_start or (prev.get("asof") if prev and not backfill_start else asof)
    start = start or asof
    if prev and not backfill_start:
        start = min(start, _gap_start(prev, asof) or start)
    session = session or requests.Session()
    prices, price_errors = _prices(universe, start, asof)
    previous_by_code = {e["code"]: e for e in (prev or {}).get("etfs", [])}
    turnover, turnover_error = _turnover(universe, asof, session)
    if prev and prev.get("asof") == asof:
        # 同一交易日重跑（如次日早盘）：行情快照已换日，沿用已发布的当日成交额
        for code, old_etf in previous_by_code.items():
            kept = (old_etf.get("latest") or {}).get("amount_yi")
            if code not in turnover and kept is not None:
                turnover[code] = kept
    turnover_total = sum(turnover.values()) if len(turnover) == len(universe) else None
    sse_codes = {item["code"] for item in universe if item["exchange"] == "SH"}
    previous_sse_share_days = {code: set() for code in sse_codes}
    if not backfill_start:
        for code in sse_codes:
            for row in previous_by_code.get(code, {}).get("series", []):
                if len(row) > 1 and row[1] is not None and row[0] <= asof:
                    previous_sse_share_days[code].add(row[0])
    previous_sse_days = {
        day
        for day in {day for values in prices.values() for day in values}
        if all(
            day in previous_sse_share_days[code]
            for code in sse_codes
            if day in prices.get(code, {})
        )
    }
    calendar = sorted(
        day
        for day in {day for values in prices.values() for day in values}
        if day <= asof and day not in previous_sse_days
    )
    sh, sz, sse_errors, szse_errors = _fetch_shares(universe, calendar, start, asof, session)
    etfs = []
    sse_share_days = {}
    holders_errors = []
    holder_structure_errors = []
    for item in universe:
        old = previous_by_code.get(item["code"], {})
        old_series = old.get("series", []) if not backfill_start else []
        close_map = {**{row[0]: row[2] for row in old_series}, **prices.get(item["code"], {})}
        share_map = {row[0]: row[1] for row in old_series}
        if item["exchange"] == "SH":
            for day, values in sh.items():
                if item["code"] in values:
                    share_map[day] = values[item["code"]]["shares_10k"] / 10000
            sse_share_days[item["code"]] = {
                day for day, value in share_map.items() if value is not None and day <= asof
            }
        else:
            for day, value in sz.get(item["code"], {}).items():
                share_map[day] = value / 10000
        dates = sorted(set(share_map) | set(close_map))
        series = []
        prior = None
        for day in dates:
            shares, close = share_map.get(day), close_map.get(day)
            flow = flow_yuan(shares, prior, close)
            series.append([day, shares, close, flow])
            prior = shares
        holder = old.get("holders")
        checked = pd.to_datetime((holder or {}).get("checked_at"), errors="coerce")
        if holder is None or pd.isna(checked) or (pd.Timestamp.now(tz="UTC") - (checked.tz_localize("UTC") if checked.tzinfo is None else checked.tz_convert("UTC"))).days >= 7:
            try:
                holder = _holders(session, item["code"])
            except Exception as exc:
                holders_errors.append(f"{item['code']}: {type(exc).__name__}: {exc}")
                holder = holder or {"report_date": None, "nt": [], "nt_shares_yi": None, "nt_ratio": None, "checked_at": None}
        holder_structure, structure_error = _holder_structure_with_fallback(
            session, item["code"], old.get("holder_structure")
        )
        if structure_error:
            holder_structure_errors.append(structure_error)
        series = _flag_flow_series(series)
        latest = series[-1] if series else [
            asof,
            None,
            None,
            None,
            None,
            {"share_pct": None, "median_mult": None, "n_obs": 0},
        ]
        latest_shares, prior_shares = _latest_share_observations(series)
        latest_shares_yi = latest_shares[1] if latest_shares else None
        shares_asof = max(
            (day for day, shares in share_map.items() if shares is not None and day <= asof),
            default=None,
        )
        prev_shares = holder.get("nt_shares_yi") if holder else None
        nt_ratio = holder.get("nt_ratio") if holder else None
        report_total = prev_shares / nt_ratio * 100 if prev_shares is not None and nt_ratio else None
        windows = {f"flow_{n}d": _window(series, n) for n in (5, 21, 120)}
        ytd = [r[3] for r in series if r[0][:4] == asof[:4] and r[3] is not None]
        superseded, cap = _holders_superseded(holder, holder_structure, latest_shares_yi)
        holder = {**(holder or {}), "superseded": superseded, "cap_yi": cap,
                  "nt_value_yi": prev_shares * latest[2] if prev_shares is not None and latest[2] is not None and not superseded else None}
        etfs.append({**item, "series": series, "latest": {"shares_yi": latest_shares_yi,
            "shares_date": latest_shares[0] if latest_shares else None,
            "shares_asof": shares_asof,
            "shares_stale": shares_asof != asof,
            "chg_yi": latest_shares_yi - prior_shares[1] if latest_shares and prior_shares else None,
            "flow_yi": latest[3], **{k: v[0] for k,v in windows.items()}, "flow_ytd": sum(ytd) if ytd else None,
            "flow_ytd_n_days": len(ytd),
            **{f"{k}_n_days": v[1] for k,v in windows.items()},
            "amount_yi": turnover.get(item["code"]),
            "amount_share": turnover[item["code"]] / turnover_total if turnover_total and item["code"] in turnover else None,
            "flag": latest[4],
            "flag_basis": latest[5]},
            "holders": holder,
            "holder_structure": holder_structure,
            "shares_vs_report": latest_shares_yi/report_total if report_total and latest_shares_yi is not None else None})
    available_sse_days = set.union(*sse_share_days.values()) if sse_share_days else set()
    sources = {
        "prices": {"ok": not price_errors, "error": "; ".join(price_errors) if price_errors else None},
        "sse_shares": {
            "ok": asof in available_sse_days,
            "latest_day": max(available_sse_days, default=None),
            "error": "; ".join(sse_errors) if sse_errors else None,
        },
        "szse_shares": {"ok": len(sz) == sum(x["exchange"] == "SZ" for x in universe) and not szse_errors, "error": "; ".join(szse_errors) if szse_errors else None},
        "turnover": {"ok": turnover_total is not None, "n": len(turnover), "error": turnover_error},
        "holders": {"ok": not holders_errors, "error": "; ".join(holders_errors) if holders_errors else None},
        "holder_structure": {
            "ok": not holder_structure_errors,
            "error": "; ".join(holder_structure_errors) if holder_structure_errors else None,
        },
    }
    cffex = {"date": asof, "products": []}
    try:
        for product in ("IF", "IH", "IC", "IM"):
            url = CFFEX_URL.format(ym=asof[:7].replace("-", ""), dd=asof[-2:], product=product)
            text = _request(session, url, headers={"Referer":"http://www.cffex.com.cn/"}).content.decode("gbk")
            cffex["products"].append(_parse_cffex(text, asof.replace("-", ""), product))
        sources["cffex"] = {"ok": True, "error": None}
    except Exception as exc:
        sources["cffex"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    def _closes(symbol, first, last):
        frame = tencent_raw(symbol, start=first, end=last)
        return {str(pd.Timestamp(row.date).date()): float(row.close) for row in frame.itertuples()}

    futures = nt_futures.update(asof, (prev or {}).get("futures"), session, _closes)
    sources["cffex_futures"] = {"ok": futures["asof"] == asof and not futures["error"], "error": futures.pop("error")}
    def _trading_days(last):
        first = str((pd.Timestamp(last) - pd.Timedelta(days=nt_margin.BACKFILL * 2)).date())
        return list(_closes(ALL_SHARE_INDEX, first, last))

    margin = nt_margin.update(asof, (prev or {}).get("margin"), session, _request, _trading_days, universe)
    sources["margin"] = {"ok": margin["asof"] == asof and not margin["error"], "latest_day": margin["asof"], "error": margin.pop("error")}
    try:
        theme_days = _trading_days(asof)
    except Exception:
        theme_days = None
    themes = nt_theme.update(asof, (prev or {}).get("themes"), lambda items: _turnover(items, asof, session),
                             broad_total_yi=turnover_total, trading_days=theme_days)
    sources["theme_turnover"] = {"ok": themes["asof"] == asof and themes["total_yi"] is not None,
                                 "latest_day": themes["asof"], "error": themes.pop("error")}
    options = nt_options.update(asof, (prev or {}).get("options"),
                                lambda url, **kw: _request(session, url, headers=nt_options.HEADERS, **kw))
    sources["etf_options"] = {"ok": options["asof"] == asof and not options["error"], "latest_day": options["asof"],
                              "error": options.pop("error")}
    indices, index_errors = {}, []
    for symbol in sorted(set(INDEX_BY_CATEGORY.values()) | {ALL_SHARE_INDEX}):
        try:
            frame = tencent_raw(symbol, start=start, end=asof)
            indices[symbol] = [
                {"date": str(pd.Timestamp(row.date).date()), "open": float(row.open), "high": float(row.high),
                 "low": float(row.low), "close": float(row.close)}
                for row in frame.itertuples()
            ]
        except Exception as exc:
            index_errors.append(f"{symbol}: {type(exc).__name__}: {exc}")
    sources["indices"] = {"ok": not index_errors, "error": "; ".join(index_errors) if index_errors else None}
    dates = sorted({row[0] for e in etfs for row in e["series"]})
    totals_daily = []
    for day in dates:
        values = [r[3] for e in etfs for r in e["series"] if r[0] == day and r[3] is not None]
        totals_daily.append([day, sum(values) if values else None])
    def total_window(days=None, year=False):
        rows = [r for r in totals_daily if (not year or r[0][:4] == asof[:4])]
        if days:
            rows = rows[-days:]
        values = [r[1] for r in rows if r[1] is not None]
        return {"flow_yi": sum(values) if values else None, "n_days": len(values)}
    totals = {"today":total_window(1)["flow_yi"],"d5":total_window(5),"d21":total_window(21),
              "d120":total_window(120),"ytd":total_window(year=True),"daily":totals_daily}
    categories = []
    for category in sorted({e["category"] for e in etfs}):
        group = [e for e in etfs if e["category"] == category]
        categories.append({"category":category,"n":len(group),"today":_sum_latest(group, "flow_yi"),"d5":_sum_latest(group, "flow_5d"),
            "d21":_sum_latest(group, "flow_21d"),"report_shares_yi":sum(e["holders"].get("nt_shares_yi") or 0 for e in group),
            "latest_shares_yi":sum(e["latest"]["shares_yi"] or 0 for e in group),
            "nt_value_yi":None if any(e["holders"].get("superseded") for e in group) else sum(e["holders"].get("nt_value_yi") or 0 for e in group),
            "report_superseded":any(e["holders"].get("superseded") for e in group)})
    flags_latest = _flags_latest(etfs)
    return {"asof":asof,"generated_at":datetime.now().astimezone().isoformat(),"sources":sources,"universe":universe,
        "etfs":etfs,"categories":categories,"totals":totals,"daily":totals_daily,"cffex":cffex,"futures":futures,"margin":margin,"themes":themes,"options":options,
        "indices":indices,"index_by_category":INDEX_BY_CATEGORY,"all_share_index":ALL_SHARE_INDEX,
        "flags_latest":flags_latest,"flag_rule":_flag_rule_text(),
        "notes":[NOTE,FLAG_NOTE,"中信期货代客为全部客户合计，常被视作机构套保参考，不等于国家队。"]}


def write_snapshot(data: dict, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    latest = out / "nt_etf_latest.json"
    dated = out / f"nt_etf_{data['asof']}.json"
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    latest.write_text(text, encoding="utf-8")
    dated.write_text(text, encoding="utf-8")
    return latest, dated


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--out", type=Path, default=Path("out/nt_etf"))
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--backfill-start")
    args = parser.parse_args(argv)
    data = fetch(args.date, args.previous, args.backfill_start)
    previous = _load_previous(args.previous) or {}
    data["minute"] = etf_minute.update(data["universe"], data["asof"], previous.get("minute"))
    data["sources"]["minute"] = {"ok": data["minute"]["asof"] == data["asof"] and not data["minute"]["error"],
                                 "latest_day": data["minute"]["asof"], "error": data["minute"].pop("error")}
    try:
        from research.eval import etf_divergence
        frame = tencent_raw("sh000300", start="2019-12-01", end=data["asof"])
        close = pd.Series(frame["close"].to_numpy(float), index=[str(pd.Timestamp(d).date()) for d in frame["date"]])
        history = json.loads(etf_divergence.HISTORY.read_text(encoding="utf-8"))
        data["divergence"] = etf_divergence.published(history, data, close)
        data["sources"]["divergence"] = {"ok": True, "error": None}
    except Exception as exc:
        data["divergence"] = previous.get("divergence")
        data["sources"]["divergence"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    write_snapshot(data, args.out)
    print(json.dumps({"asof":data["asof"],"sources":data["sources"],"totals":data["totals"]},ensure_ascii=False,indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
