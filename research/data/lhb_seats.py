from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import tempfile
from collections import defaultdict
from datetime import date
from pathlib import Path

from .lhb_strategy import (
    DEFAULT_EB_STATE_PATH,
    build_lhb_strategy,
    load_eb_seats,
    update_eb_state_settled,
)
from .market_base import EM_DATACENTER_URL, EMClient
from .trading_date import latest_closed_trading_day

ROOT = Path(__file__).resolve().parents[2]
ALIAS_PATH = ROOT / "data" / "lhb_seat_alias.json"
REPORTS = {
    "summary": "RPT_DAILYBILLBOARD_DETAILSNEW",
    "buy": "RPT_BILLBOARD_DAILYDETAILSBUY",
    "sell": "RPT_BILLBOARD_DAILYDETAILSSELL",
}
NOTE = "游资别名按公开报道整理，可能有误或过时。"


def _number(value, field: str) -> float:
    if value is None or str(value).strip() in ("", "-", "--"):
        return 0.0
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"龙虎榜字段 {field} 不是数值: {value!r}") from exc
    if math.isnan(number):
        return 0.0
    if not math.isfinite(number):
        raise RuntimeError(f"龙虎榜字段 {field} 不是有限数值: {value!r}")
    return number


def _code(value) -> str:
    code = str(value or "").strip()
    if not code:
        raise RuntimeError("龙虎榜行缺少 SECURITY_CODE")
    return code.zfill(6)


def _trade_id(row: dict) -> str:
    value = row.get("TRADE_ID")
    if value is None or not str(value).strip():
        raise RuntimeError("龙虎榜行缺少 TRADE_ID")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _department_code(row: dict) -> str:
    value = row.get("OPERATEDEPT_CODE")
    return "" if value is None else str(value).strip()


def _summary_amount(row: dict, side: str) -> float:
    fields = (f"BILLBOARD_{side}_AMT", f"{side}_AMT", side)
    value = next(
        (
            row[field]
            for field in fields
            if row.get(field) is not None
            and str(row[field]).strip() not in ("", "-", "--")
        ),
        None,
    )
    return _number(value, fields[0])


def _list_type(explanation: str) -> str:
    return (
        "multi"
        if re.search(r"连续\s*([0-9]+|[一二三四五六七八九十]+)\s*个交易日", explanation)
        else "single"
    )


def _seat_kind(name: str, code: str) -> str:
    if code == "0" or "机构专用" in name or name.strip() == "机构":
        return "institution"
    if "深股通专用" in name or "沪股通专用" in name:
        return "northbound"
    if any(label in name for label in ("自然人", "中小投资者", "其他自然人")):
        return "special"
    return "dept"


def _normalize_seat_name(name: str) -> str:
    return re.sub(r"股份有限公司|有限责任公司|有限公司", "", name)


def _load_aliases(path: Path = ALIAS_PATH) -> dict:
    aliases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(aliases, dict):
        raise ValueError("data/lhb_seat_alias.json must be an object")
    for seat, entry in aliases.items():
        if not isinstance(seat, str) or not isinstance(entry, dict):
            raise ValueError("seat aliases must map names to objects")
        if entry.get("alias") is not None and not isinstance(entry["alias"], str):
            raise ValueError(f"alias for {seat!r} must be a string")
        match = entry.get("match")
        if match is not None and (
            not isinstance(match, str) or match not in {"exact", "renamed"}
        ):
            raise ValueError(f"match for {seat!r} must be exact or renamed")
        for field in ("source", "source_url", "source_name"):
            if entry.get(field) is not None and not isinstance(entry[field], str):
                raise ValueError(f"{field} for {seat!r} must be a string")
    return aliases


def _date_badge(asof: str) -> str:
    trading_date = date.fromisoformat(asof)
    weekday = "一二三四五六日"[trading_date.weekday()]
    return f"{trading_date:%Y.%m.%d} / 周{weekday} · 盘后榜单"


def _sample_note(totals: dict) -> str:
    return (
        f"样本 {totals['n_stocks']} 只（其中单日榜 {totals['n_stocks_single']}、"
        f"多日榜 {totals['n_stocks_multi']}） · 历史分位"
    )


def _presentation_groups(seats: list[dict]) -> tuple[list[dict], dict, list[dict]]:
    groups = {}
    stock_buys = {}
    for seat in seats:
        if seat["kind"] != "dept" or not seat.get("alias"):
            continue
        alias = seat["alias"]
        group = groups.setdefault(
            alias,
            {
                "alias": alias,
                "depts": set(),
                "buy": 0.0,
                "sell": 0.0,
                "trades": {},
                "sources": {},
            },
        )
        group["depts"].add(seat["seat"])
        group["buy"] += seat["buy"]
        group["sell"] += seat["sell"]
        source_url = seat.get("alias_source_url")
        if source_url:
            source = seat.get("alias_source") or "别名来源"
            group["sources"][(source, source_url)] = {
                "source": source,
                "source_url": source_url,
            }
        for trade in seat["trades"]:
            code = trade["code"]
            stock = group["trades"].setdefault(
                code,
                {"code": code, "name": trade["name"], "buy": 0.0, "sell": 0.0},
            )
            side = "buy" if trade["side"] == "in" else "sell"
            stock[side] += trade["amount"]
            if side == "buy" and trade["amount"] > 0:
                stock_total = stock_buys.setdefault(
                    code, {"code": code, "name": trade["name"], "buy": 0.0}
                )
                stock_total["buy"] += trade["amount"]

    alias_groups = []
    for group in groups.values():
        trades = [
            {
                **trade,
                "buy": round(trade["buy"], 2),
                "sell": round(trade["sell"], 2),
            }
            for trade in group["trades"].values()
        ]
        trades.sort(key=lambda trade: (-(trade["buy"] + trade["sell"]), trade["code"]))
        chips = []
        for trade in trades:
            if trade["buy"]:
                chips.append(
                    {
                        "code": trade["code"],
                        "name": trade["name"],
                        "side": "in",
                        "amount": trade["buy"],
                    }
                )
            if trade["sell"]:
                chips.append(
                    {
                        "code": trade["code"],
                        "name": trade["name"],
                        "side": "out",
                        "amount": trade["sell"],
                    }
                )
        chips.sort(key=lambda item: (-item["amount"], item["code"], item["side"]))
        alias_groups.append(
            {
                "alias": group["alias"],
                "depts": sorted(group["depts"]),
                "buy": round(group["buy"], 2),
                "sell": round(group["sell"], 2),
                "net": round(group["buy"] - group["sell"], 2),
                "n_stocks": len(trades),
                "trades": trades,
                "chips": chips[:3],
                "more_trades": max(0, len(chips) - 3),
                "sources": sorted(
                    group["sources"].values(),
                    key=lambda source: (source["source"], source["source_url"]),
                ),
            }
        )
    alias_groups.sort(key=lambda group: (-(group["buy"] + group["sell"]), group["alias"]))
    top_buy = sorted(
        stock_buys.values(), key=lambda stock: (-stock["buy"], stock["code"])
    )[:6]
    summary = {
        "n_aliases": len(alias_groups),
        "n_stocks": len(stock_buys),
        "top_buy": [
            {**stock, "buy": round(stock["buy"], 2)}
            for stock in top_buy
        ],
    }
    other_seats = [
        {
            "seat": seat["seat"],
            "kind": seat["kind"],
            "buy": seat["buy"],
            "sell": seat["sell"],
            "net": seat["net"],
        }
        for seat in seats
        if seat["kind"] in {"dept", "institution", "northbound"} and not seat.get("alias")
    ][:10]
    return alias_groups, summary, other_seats


def _fetch_report(client: EMClient, report_name: str, asof: str, sort_column: str = "") -> list[dict]:
    rows = []
    page = 1
    expected_pages = expected_count = None
    while True:
        params = {
            "reportName": report_name,
            "columns": "ALL",
            "filter": f"(TRADE_DATE='{asof}')",
            "pageNumber": str(page),
            "pageSize": "500",
            "sortColumns": sort_column,
            "sortTypes": "-1" if sort_column else "",
            "source": "WEB",
            "client": "WEB",
        }
        payload = client.get_json(EM_DATACENTER_URL, params=params)
        code = payload.get("code")
        if code == 9201 and page == 1:
            return []
        if code not in (0, "0") or not isinstance(payload.get("result"), dict):
            raise RuntimeError(
                f"Eastmoney {report_name} failed: {code} {payload.get('message', '')}"
            )
        result = payload["result"]
        page_count, row_count, data = (
            result.get("pages"),
            result.get("count"),
            result.get("data"),
        )
        if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
            raise RuntimeError(f"Eastmoney {report_name} page {page} has invalid data")
        if (
            isinstance(page_count, bool)
            or not isinstance(page_count, int)
            or isinstance(row_count, bool)
            or not isinstance(row_count, int)
            or page_count < 1
            or row_count < 0
        ):
            raise RuntimeError(f"Eastmoney {report_name} lacks valid pagination metadata")
        if expected_pages is None:
            expected_pages, expected_count = page_count, row_count
        elif (page_count, row_count) != (expected_pages, expected_count):
            raise RuntimeError(f"Eastmoney {report_name} changed pagination while fetching")
        if page < page_count and len(data) != 500:
            raise RuntimeError(f"Eastmoney {report_name} page {page} is incomplete")
        if not data and page < page_count:
            raise RuntimeError(f"Eastmoney {report_name} page {page} is empty")
        rows.extend(data)
        if page >= page_count:
            if len(rows) != row_count:
                raise RuntimeError(
                    f"Eastmoney {report_name} returned {len(rows)} rows; expected {row_count}"
                )
            return rows
        page += 1


def _optional_float(value) -> float | None:
    if value is None or str(value).strip() in ("", "-", "--"):
        return None
    try:
        num = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def aggregate_lhb_seats(
    asof: str,
    summary_rows: list[dict],
    buy_rows: list[dict],
    sell_rows: list[dict],
    aliases: dict | None = None,
    eb_seats: dict | None = None,
) -> dict:
    if not summary_rows:
        totals = {
            "buy": 0.0,
            "sell": 0.0,
            "institution_net": 0.0,
            "n_stocks": 0,
            "n_stocks_single": 0,
            "n_stocks_multi": 0,
        }
        youzi, youzi_summary, other_seats = _presentation_groups([])
        strategy = build_lhb_strategy({}, {}, lambda _s, _k: None, eb_seats=eb_seats)
        return {
            "schema": "lhb_seats.v1",
            "asof": asof,
            "date_badge": _date_badge(asof),
            "totals": totals,
            "sample_note": _sample_note(totals),
            "youzi": youzi,
            "youzi_summary": youzi_summary,
            "other_seats": other_seats,
            "seats": [],
            "strategy": strategy,
            "note": NOTE,
        }
    if not buy_rows or not sell_rows:
        raise RuntimeError("龙虎榜汇总非空，但买入或卖出席位明细为空")

    names = {}
    stock_meta: dict[str, dict] = {}
    stock_types: dict[str, set[str]] = defaultdict(set)
    selected_trade_ids = {}
    disclosure_types: dict[tuple[str, str], set[str]] = defaultdict(set)
    selected_totals = {}
    for row in summary_rows:
        code = _code(row.get("SECURITY_CODE"))
        names[code] = str(row.get("SECURITY_NAME_ABBR") or "")
        close_px = _optional_float(row.get("CLOSE_PRICE"))
        pct_chg = _optional_float(row.get("CHANGE_RATE"))
        r20_pct = _optional_float(row.get("RCHANGE_20DC"))
        if r20_pct is None:
            r20_pct = _optional_float(row.get("RCHANGE_1M"))
        r20_dec = _optional_float(row.get("r20"))
        if r20_dec is None and r20_pct is not None:
            r20_dec = r20_pct / 100.0
        if close_px is not None or pct_chg is not None or r20_dec is not None:
            cur_meta = stock_meta.setdefault(code, {})
            if close_px is not None and close_px > 0:
                cur_meta["close"] = close_px
            if pct_chg is not None:
                cur_meta["pct"] = pct_chg
            if r20_dec is not None:
                cur_meta["r20"] = r20_dec
        list_type = _list_type(str(row.get("EXPLANATION") or ""))
        stock_types[code].add(list_type)
        trade_id = _trade_id(row)
        disclosure_key = (code, trade_id)
        disclosure_types[disclosure_key].add(list_type)
        key = (code, list_type)
        total = _summary_amount(row, "BUY") + _summary_amount(row, "SELL")
        # Keep the largest summary BUY+SELL TRADE_ID per stock/list; ties keep the first.
        if key not in selected_totals or total > selected_totals[key]:
            selected_totals[key] = total
            selected_trade_ids[key] = trade_id

    records = {}
    detail_codes = set()
    for row in (*buy_rows, *sell_rows):
        code = _code(row.get("SECURITY_CODE"))
        trade_id = _trade_id(row)
        list_types = disclosure_types.get((code, trade_id))
        if not list_types:
            raise RuntimeError(f"龙虎榜席位明细 TRADE_ID 不在汇总中: {code} {trade_id}")
        row_list_type = _list_type(str(row.get("EXPLANATION") or ""))
        if row_list_type in list_types:
            list_type = row_list_type
        elif len(list_types) == 1:
            list_type = next(iter(list_types))
        else:
            raise RuntimeError(f"龙虎榜席位明细 TRADE_ID 榜单类型不明确: {code} {trade_id}")
        if selected_trade_ids[(code, list_type)] != trade_id:
            continue
        seat = str(row.get("OPERATEDEPT_NAME") or "").strip()
        if not seat:
            raise RuntimeError("龙虎榜席位行缺少 OPERATEDEPT_NAME")
        seat_code = _department_code(row)
        buy = _number(row.get("BUY"), "BUY")
        sell = _number(row.get("SELL"), "SELL")
        identity = (trade_id, seat_code, buy, sell)
        entry = records.get(identity)
        if entry is not None:
            if entry["code"] != code:
                raise RuntimeError(f"龙虎榜席位行身份冲突: {identity!r}")
            continue
        records[identity] = {
            "code": code,
            "name": names.get(code) or str(row.get("SECURITY_NAME_ABBR") or ""),
            "seat": seat,
            "seat_code": seat_code,
            "list": list_type,
            "buy": buy,
            "sell": sell,
        }
        detail_codes.add(code)

    cross_list_records = {}
    unique_records = {}
    for identity, record in records.items():
        overlap_key = (
            record["code"],
            record["seat_code"],
            record["buy"],
            record["sell"],
        )
        previous_identity = cross_list_records.get(overlap_key)
        if previous_identity is None:
            cross_list_records[overlap_key] = identity
            unique_records[identity] = record
            continue
        previous = unique_records[previous_identity]
        if previous["list"] == record["list"]:
            unique_records[identity] = record
        elif previous["list"] == "multi" and record["list"] == "single":
            del unique_records[previous_identity]
            cross_list_records[overlap_key] = identity
            unique_records[identity] = record
    records = unique_records

    missing_codes = set(names) - detail_codes
    if missing_codes:
        raise RuntimeError(
            "龙虎榜汇总股票缺少买卖席位明细: " + ", ".join(sorted(missing_codes))
        )

    alias_map = aliases if aliases is not None else _load_aliases()
    seats = {}
    for trade in records.values():
        seat = trade["seat"]
        kind = _seat_kind(seat, trade["seat_code"])
        alias_entry = {}
        if kind == "dept":
            normalized_seat = _normalize_seat_name(seat)
            alias_entry = alias_map.get(normalized_seat)
            if alias_entry is None:
                alias_entry = alias_map.get(seat)
            alias_entry = alias_entry or {}
        alias = alias_entry.get("alias")
        aggregate = seats.setdefault(
            seat,
            {
                "seat": seat,
                "alias": alias or None,
                "alias_source": alias_entry.get("source") if alias else None,
                "alias_source_url": alias_entry.get("source_url") if alias else None,
                "kind": kind,
                "buy": 0.0,
                "sell": 0.0,
                "net": 0.0,
                "trades": [],
            },
        )
        aggregate["buy"] += trade["buy"]
        aggregate["sell"] += trade["sell"]
        for side, amount in (("in", trade["buy"]), ("out", trade["sell"])):
            if amount:
                aggregate["trades"].append(
                    {
                        "code": trade["code"],
                        "name": trade["name"],
                        "side": side,
                        "amount": amount,
                        "list": trade["list"],
                    }
                )

    buy_total = sum(record["buy"] for record in records.values())
    sell_total = sum(record["sell"] for record in records.values())
    institution_net = sum(
        record["buy"] - record["sell"]
        for record in records.values()
        if _seat_kind(record["seat"], record["seat_code"]) == "institution"
    )
    for seat in seats.values():
        seat["buy"] = round(seat["buy"], 2)
        seat["sell"] = round(seat["sell"], 2)
        seat["net"] = round(seat["buy"] - seat["sell"], 2)
        seat["trades"].sort(key=lambda trade: (-trade["amount"], trade["code"], trade["side"]))
    ordered_seats = sorted(
        seats.values(), key=lambda seat: (-(seat["buy"] + seat["sell"]), seat["seat"])
    )
    youzi, youzi_summary, other_seats = _presentation_groups(ordered_seats)

    def _alias_for(seat_name: str, seat_kind: str) -> str | None:
        if seat_kind != "dept":
            return None
        entry = alias_map.get(_normalize_seat_name(seat_name)) or alias_map.get(seat_name) or {}
        return entry.get("alias") or None

    strategy = build_lhb_strategy(
        records,
        names,
        _alias_for,
        stock_meta=stock_meta,
        eb_seats=eb_seats,
    )
    totals = {
        "buy": round(buy_total, 2),
        "sell": round(sell_total, 2),
        "institution_net": round(institution_net, 2),
        "n_stocks": len(names),
        "n_stocks_single": len(
            {code for code, kinds in stock_types.items() if "single" in kinds}
        ),
        "n_stocks_multi": len(
            {code for code, kinds in stock_types.items() if "multi" in kinds}
        ),
    }
    return {
        "schema": "lhb_seats.v1",
        "asof": asof,
        "date_badge": _date_badge(asof),
        "totals": totals,
        "sample_note": _sample_note(totals),
        "youzi": youzi,
        "youzi_summary": youzi_summary,
        "other_seats": other_seats,
        "seats": ordered_seats,
        "strategy": strategy,
        "note": NOTE,
    }


def _enrich_summary_r20_via_tencent(summary_rows: list[dict], asof: str) -> None:
    """为当日 <25元沪深主板龙虎榜股票补齐截至 asof 收盘的 20 交易日涨幅 r20（用于 LHB-R3 防高位透支；失败静默降级）。"""
    from datetime import timedelta

    import requests

    cand_codes = sorted({
        _code(r.get("SECURITY_CODE"))
        for r in (summary_rows or [])
        if r.get("SECURITY_CODE")
        and _code(r.get("SECURITY_CODE")).startswith(("00", "60"))
        and (_optional_float(r.get("CLOSE_PRICE")) or 0.0) < 25.0
        and r.get("r20") is None
        and r.get("RCHANGE_20DC") is None
    })
    if not cand_codes or len(cand_codes) > 60:
        return
    end_d = date.fromisoformat(asof)
    start_d = end_d - timedelta(days=50)
    r20_map: dict[str, float] = {}
    sess = requests.Session()
    sess.headers.update({"User-Agent": "Mozilla/5.0"})
    for c6 in cand_codes:
        sym = f"sh{c6}" if c6.startswith("6") else f"sz{c6}"
        try:
            resp = sess.get(
                "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get",
                params={"param": f"{sym},day,{start_d.isoformat()},{end_d.isoformat()},35,qfq"},
                timeout=5,
            )
            node = (resp.json().get("data") or {}).get(sym) or {}
            items = node.get("qfqday") if "qfqday" in node else node.get("day")
            closes = [float(it[2]) for it in (items or []) if str(it[0])[:10] <= asof and float(it[2]) > 0]
            if len(closes) >= 21 and closes[-21] > 0:
                r20_map[c6] = round(closes[-1] / closes[-21] - 1.0, 5)
        except Exception:
            continue
    if r20_map:
        for r in summary_rows:
            c6 = _code(r.get("SECURITY_CODE"))
            if c6 in r20_map:
                r["r20"] = r20_map[c6]


def fetch_lhb_seats(
    asof: str,
    client=None,
    alias_path: Path = ALIAS_PATH,
    eb_seats: dict | None = None,
    enrich_r20: bool | None = None,
) -> dict:
    use_default_client = client is None
    client = client or EMClient()
    summary = _fetch_report(client, REPORTS["summary"], asof, "BILLBOARD_NET_AMT")
    aliases = _load_aliases(alias_path)
    if not summary:
        return aggregate_lhb_seats(asof, summary, [], [], aliases, eb_seats=eb_seats)
    if enrich_r20 if enrich_r20 is not None else use_default_client:
        _enrich_summary_r20_via_tencent(summary, asof)
    buys = _fetch_report(client, REPORTS["buy"], asof, "BUY")
    sells = _fetch_report(client, REPORTS["sell"], asof, "SELL")
    return aggregate_lhb_seats(asof, summary, buys, sells, aliases, eb_seats=eb_seats)


def _roll_eb_state_if_possible(asof: str, eb_in_path: Path, client=None) -> dict | None:
    """尝试拉取 T-5 自然日前已满 T+2 结算的历史单日龙虎榜增量更新 EB 后验（网络失败静默保留原表）。"""
    if not eb_in_path.is_file():
        return None
    try:
        state = json.loads(eb_in_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(state, dict) or state.get("schema") != "lhb_eb_state.v1":
        return None
    try:
        from datetime import timedelta

        base_d = date.fromisoformat(asof)
        client = client or EMClient()
        # 检查距今 5~9 个自然日前（约 3~6 个交易日前，D2_CLOSE_ADJCHRATE 已结算）的日期
        for lag in (7, 6, 5):
            cand_d = (base_d - timedelta(days=lag)).isoformat()
            if cand_d <= str(state.get("asof") or "") or cand_d in (state.get("settled_dates") or []):
                continue
            if date.fromisoformat(cand_d).weekday() >= 5:
                continue
            s_rows = _fetch_report(client, REPORTS["summary"], cand_d, "BILLBOARD_NET_AMT")
            if not s_rows:
                continue
            b_rows = _fetch_report(client, REPORTS["buy"], cand_d, "BUY")
            state = update_eb_state_settled(state, cand_d, s_rows, b_rows)
    except Exception:
        pass
    return state


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build daily LHB seat review JSON")
    parser.add_argument("--date", default=None, help="Snapshot date YYYY-MM-DD")
    parser.add_argument("--out", default="out/market/lhb_seats_latest.json")
    parser.add_argument("--previous", default=None)
    parser.add_argument("--alias", default=str(ALIAS_PATH))
    parser.add_argument("--eb-state", default=None, help="经验贝叶斯席位状态 JSON（默认读取 data/lhb_eb_state.json）")
    parser.add_argument("--eb-out", default=None, help="滚动更新后的经验贝叶斯席位状态输出路径")
    args = parser.parse_args(argv)
    asof = args.date or latest_closed_trading_day()
    output = Path(args.out)
    eb_in = Path(args.eb_state) if (args.eb_state and Path(args.eb_state).is_file()) else DEFAULT_EB_STATE_PATH
    try:
        eb_state = _roll_eb_state_if_possible(asof, eb_in) if args.eb_out else None
        eb_seats = (eb_state or {}).get("seats") if isinstance(eb_state, dict) else load_eb_seats(eb_in)
        payload = fetch_lhb_seats(asof, alias_path=Path(args.alias), eb_seats=eb_seats)
        _write_json(output, payload)
        if args.eb_out and isinstance(eb_state, dict):
            _write_json(Path(args.eb_out), eb_state)
    except Exception:
        if args.previous and Path(args.previous).is_file():
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(args.previous, output)
        raise
    print(f"{asof} 龙虎榜席位: {len(payload['seats'])} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
