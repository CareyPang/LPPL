"""Collect only the current Shanghai session. Never reconstruct earlier intraday frames."""

from __future__ import annotations

import argparse
import json
import math
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import market_base as market
from .trading_calendar import cn_sessions, load_cn_closures

CN = ZoneInfo("Asia/Shanghai")
SH_SZ = re.compile(r"(?:sh(?:60[0135]|68[89])|sz(?:00[0-3]|30[012]))\d{3}")
SOURCE = "新浪沪深A股资金流（元，无逐股时戳，按采集时间）"
LATEST = "leaders_latest.json"


def _now() -> datetime:
    return datetime.now(CN)


def _prev_session(local_date) -> str | None:
    sessions = cn_sessions(local_date - timedelta(days=20), local_date - timedelta(days=1))
    return sessions[-1].date().isoformat() if len(sessions) else None


def _window(now: datetime) -> str | None:
    local = now.astimezone(CN)
    day = local.date().isoformat()
    if day > load_cn_closures()[1].date().isoformat():
        raise RuntimeError("请先更新沪深交易日历")
    hm = local.strftime("%H:%M")
    # GitHub Actions 定时任务可能跨日延迟至次日凌晨；00:00–08:50 允许补采上一交易日收盘快照（若尚未落盘）
    if "00:00" <= hm <= "08:50":
        return "backfill" if _prev_session(local.date()) else None
    if not len(cn_sessions(day, day)):
        return None
    if "09:35" <= hm <= "11:30":
        return "morning"
    if "13:01" <= hm < "15:00":
        return "afternoon"
    # 当日 15:00 收盘后至 23:55 盘后涨停池与资金流均有效，允许补录唯一一帧收盘快照
    if "15:00" <= hm <= "23:55":
        return "close"
    return None


def _fresh_response(response, **kwargs):
    stamp = parsedate_to_datetime(response.headers["Date"])
    age = (_now() - stamp).total_seconds()
    if age < -30 or age > 600:
        raise ValueError("stale HTTP response")


class _DatedPools(market.EMClient):
    """The normal parser trusts the request date. Check the response too."""

    def get_json(self, url, params, **kwargs):
        payload = super().get_json(url, params, **kwargs)
        data = payload.get("data") or {}
        rows = data.get("pool") or []
        if str(data.get("qdate")) != params["date"] or data.get("tc") != len(rows):
            raise ValueError("wrong session or incomplete limit pool")
        if len({row["c"] for row in rows}) != len(rows):
            raise ValueError("duplicate security in limit pool")
        return payload


def _check_themes(response, *, expected_day: str | None = None, **kwargs):
    day = expected_day or _now().date().isoformat()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("invalid theme payload")
    if any(not isinstance(row, dict) or row.get("date") != day for row in payload["data"]):
        raise ValueError("theme reason from a different session")


def _parse_flows(rows: list[dict], pools: dict) -> dict:
    # Sina also sends ETFs, B shares and Beijing listings. Sorting on symbol
    # rather than a changing rank keeps paging stable across the requests.
    flows = {}
    for item in rows:
        symbol = item.get("symbol") or ""
        if not SH_SZ.fullmatch(symbol):
            continue
        code = symbol[2:]
        if code in flows:
            raise ValueError("duplicate flow symbol")
        values = [
            market._number(item.get(k)) for k in ("amount", "netamount", "inamount", "outamount")
        ]
        amount, net, inward, outward = [
            x if x is not None and math.isfinite(x) else None for x in values
        ]
        if amount is None or amount <= 0:
            continue
        if (inward is not None and inward < 0) or (outward is not None and outward < 0):
            raise ValueError("negative gross money flow")
        if None not in (net, inward, outward) and abs(inward - outward - net) > 1:
            raise ValueError("inconsistent flow fields")
        flows[code] = {"amount": amount, "net": net, "inflow": inward, "outflow": outward}
    # Cross-vendor sanity check. No source tick time is provided by Sina.
    # Prefer a missing column to mixing yesterday's flows into today's pools.
    refs = [
        r for k in ("zt_rows", "dt_rows", "zb_rows") for r in pools[k] if (r["amount"] or 0) > 0
    ]
    matched = sum(
        r["code"] in flows and abs(flows[r["code"]]["amount"] / r["amount"] - 1) <= 0.10
        for r in refs
    )
    if len(flows) < 4500 or len(refs) < 3 or matched < 0.7 * len(refs):
        raise ValueError("insufficient coverage or mismatched turnover")
    return flows


def _collect(asof: str) -> dict:
    warnings = []
    with requests.Session() as session:
        session.hooks["response"] = [_fresh_response]
        pools = market.limit_pools(asof, client=_DatedPools(session=session))
        if not pools["zt_rows"] and not pools["dt_rows"] and not pools["zb_rows"]:
            raise ValueError("empty limit pools")
        codes = [r["code"] for k in ("zt_rows", "dt_rows", "zb_rows") for r in pools[k]]
        if len(set(codes)) != len(codes):
            raise ValueError("security moved between pools during capture")
        try:
            records = market._sina_pages(
                session,
                market.SINA_STOCK_FLOW_URL,
                {"sort": "symbol", "asc": 1, "bankuai": "", "shichang": ""},
                1000,
            )
            flows = _parse_flows(records, pools)
        except (ValueError, KeyError, TypeError, RuntimeError, requests.RequestException) as exc:
            print("Flow feed unavailable:", type(exc).__name__, str(exc)[:120])
            warnings.append("新浪资金数据缺失或覆盖校验失败，未用成交额补净流。")
            flows = {}
        try:
            session.hooks["response"].append(
                lambda resp, **kw: _check_themes(resp, expected_day=asof, **kw)
            )
            themes = market.fetch_themes(asof, session=session)
            if not themes.get("harden_rows"):
                raise ValueError("empty theme reasons")
        except (ValueError, KeyError, TypeError, RuntimeError, requests.RequestException) as exc:
            print("Theme feed unavailable:", type(exc).__name__, str(exc)[:120])
            warnings.append("同花顺涨停原因缺失，题材可能不全。")
            themes = {}
    captured = _now()
    captured_stamp = captured.strftime("%Y-%m-%dT%H:%M:%S")
    for k in ("zt_rows", "dt_rows", "zb_rows"):
        for row in pools[k]:
            for field in ("first_seal", "last_seal"):
                val = row.get(field) or ""
                if val and f"{asof}T{val}" > captured_stamp:
                    raise ValueError("future seal timestamp")
    return dict(
        asof=asof,
        captured_at=captured.isoformat(timespec="seconds"),
        pools=pools,
        themes=themes,
        flows=flows,
        warnings=warnings,
        source=SOURCE,
    )


def _history(directory: Path, asof: str, cutoff: datetime) -> list[dict]:
    sessions = cn_sessions((cutoff - timedelta(days=40)).date(), asof)
    history = []
    # A missing session must not promote a stale observation to "yesterday".
    for day in reversed(sessions[:-1][-5:]):
        date = day.date().isoformat()
        path = directory / f"{date}.json"
        if not path.exists():
            break
        try:
            data = json.loads(path.read_bytes())
            if data["asof"] != date or datetime.fromisoformat(data["generated_at"]) > cutoff:
                break
            if not data.get("limit_pools") or not data["sources"]["limit_pools"]["ok"]:
                break
            if str(data["limit_pools"].get("date", "")).replace("-", "") != date.replace("-", ""):
                break
            history.append(data)
        except (KeyError, TypeError, ValueError):
            print("Skipping invalid archive:", path.name)
            break
    return history[::-1]


def _previous(path: Path, asof: str, cutoff: datetime) -> list[dict] | None:
    if not path.exists():
        return []
    payload = json.loads(path.read_bytes())
    if payload["schema"] != 1:
        raise ValueError("unexpected leader schema")
    if payload["asof"] != asof:
        return [] if payload["asof"] < asof else None
    by_minute = {}
    for frame in payload["frames"]:
        stamp = datetime.fromisoformat(frame["captured_at"])
        stamp_local = stamp.astimezone(CN) if stamp.tzinfo is not None else None
        valid_backfill = (
            frame.get("backfill") is True
            and stamp_local is not None
            and stamp_local.date().isoformat() > asof
            and stamp_local.strftime("%H:%M") < "09:15"
        )
        if (
            frame["asof"] != asof
            or stamp_local is None
            or (stamp_local.date().isoformat() != asof and not valid_backfill)
        ):
            raise ValueError("wrong session inside intraday timeline")
        minute = stamp.replace(second=0, microsecond=0)
        if minute >= cutoff.replace(second=0, microsecond=0):
            return None
        if minute in by_minute:
            raise ValueError("duplicate minute inside intraday timeline")
        by_minute[minute] = frame
    # 当日收盘快照（>= 15:00 或次日盘前补采）只保留一帧，避免晚间/跨日延迟触发重复写入相同盘后帧
    cutoff_local = cutoff.astimezone(CN)
    is_post_close = (
        cutoff_local.date().isoformat() > asof
        or cutoff_local.strftime("%H:%M") >= "15:00"
    )
    has_post_close = any(
        f.get("backfill") is True
        or m.astimezone(CN).date().isoformat() > asof
        or m.astimezone(CN).strftime("%H:%M") >= "15:00"
        for m, f in by_minute.items()
    )
    if is_post_close and has_post_close:
        return None
    return [by_minute[key] for key in sorted(by_minute)]


def capture(directory: Path) -> dict | None:
    from .leader_radar import build_frame

    started = _now()
    window = _window(started)
    if not window:
        return None
    local_started = started.astimezone(CN)
    asof = (
        _prev_session(local_started.date())
        if window == "backfill"
        else local_started.date().isoformat()
    )
    if not asof:
        return None
    if window in ("close", "backfill") and _previous(directory / LATEST, asof, started) is None:
        return None
    inputs = _collect(asof)
    cutoff = datetime.fromisoformat(inputs["captured_at"])
    if _window(cutoff) != window or not timedelta(0) <= cutoff - started <= timedelta(minutes=3):
        raise ValueError("capture crossed session boundary or lasted longer than three minutes")
    frames = _previous(directory / LATEST, asof, cutoff)
    if frames is None:
        return None
    history = _history(directory, asof, cutoff)
    if len(history) < 5:
        inputs["warnings"].append(f"前五个交易日中仅有 {len(history)} 个连续可用收盘快照。")
    if window == "backfill":
        inputs["warnings"].append("次日盘前补采前一交易日收盘快照（因定时任务跨日延迟）。")
    extra = {"backfill": True} if window == "backfill" else {}
    frame = build_frame(**inputs, history=history, frames=frames, **extra)
    return {"schema": 1, "asof": asof, "frames": [*frames, frame]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    snapshot = capture(args.previous)
    if snapshot is None:
        print("Outside session or already recorded. Keeping the published snapshot.")
        return
    args.out.mkdir(parents=True, exist_ok=True)
    data = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    (args.out / LATEST).write_text(data + "\n", encoding="utf-8")
    print("Captured", snapshot["frames"][-1]["captured_at"], "frames:", len(snapshot["frames"]))


if __name__ == "__main__":
    main()
