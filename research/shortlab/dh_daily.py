"""断板反包两版（D 低位吸筹、H 辨识度）每日收盘名单 + 分钟线存档。只做记录，不进页面，不是买入建议。

作者讲的买点在分时里（急砸后上拉横盘、第一波放量够流通市值 0.5%），历史分钟线取不到，没有回测。
这里每天收盘后做两件事，攒够样本再检验：
  1. 用和回放同一套特征（broken.feat）算当天的 D、H 名单，写 dh_<日期>.json，并追加到 dh_ledger.csv；
  2. 把最近 KEEP 个交易日名单里的股票当天的 1 分钟线存成 dh_min_<日期>.json（腾讯只留当天，错过取不回；第二次运行补缺写 dh_min_<日期>_fill.json）。
已写出的日文件不改写，账本只在末尾追加。

  python -m research.shortlab.dh_daily --previous published/shortlab --out out/shortlab [--date YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from research.shortlab.broken import feat

VERSION = "dh-v1"
KEEP = 3  # 名单出来后再跟 3 个交易日的分钟线
BARS = 420  # feat 要 300 根以上，位置和涨停次数要 250 日
KLINE = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
MINUTE = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
SINA = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}
D_COLS = [
    "c_cap",
    "c_2b",
    "c_gap",
    "c_vol",
    "c_pos",
    "c_box",
    "c_act",
    "c_wash",
    "c_hold",
    "c_small",
]
LEDGER = ["date", "version", "kind", "rank", "code", "name", "close", "pct", "cap", "streak", "gap_days",
          "dscore", "miss", "nl20", "h_bt", "above20", "trend", "macd0", "flow1", "flow3", "saved_at"]  # fmt: skip
FLOW = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_qsfx_zjlrqs"
)


def _get(url: str, params: dict, tries: int = 4, referer: str = ""):
    for k in range(tries):
        try:
            r = requests.get(
                url,
                params=params,
                headers=UA | ({"Referer": referer} if referer else {}),
                timeout=15,
            )
            r.raise_for_status()
            return r.json()
        except Exception:  # noqa: BLE001
            if k == tries - 1:
                raise
            time.sleep(1 + 2 * k)


def universe() -> dict[str, str]:
    """沪深主板（60、00 开头），代码 → 名称。来源：新浪行情中心 hs_a。"""
    out: dict[str, str] = {}
    for page in range(1, 120):
        rows = _get(SINA, {"node": "hs_a", "sort": "symbol", "asc": 1, "page": page, "num": 100})
        for r in rows or []:
            sym = str(r.get("symbol", ""))
            if sym[:4] in ("sh60", "sz00"):
                out[sym] = str(r.get("name", ""))
        if not rows or len(rows) < 100:
            break
        time.sleep(0.2)
    return out


def _bars(sym: str, fq: str) -> list[list]:
    d = _get(KLINE, {"param": f"{sym},day,,,{BARS},{fq}"})["data"][sym]
    return d.get("qfqday" if fq else "day") or d.get("day") or []


def preclose(c: np.ndarray, q: np.ndarray) -> np.ndarray:
    """每天的前收盘（除权日是除权参考价）。
    腾讯前复权 = 不复权 ÷ k − b：送转改 k，现金分红改 b，所以前复权的涨跌幅在分红之前的日子是失真的，不能直接用。
    从最后一天往前走，前一天按当前这段的 k、b 换算回来对不上不复权收盘，这一天就是除权日。"""
    n = len(c)
    pc = np.full(n, np.nan)
    k, b = 1.0, 0.0
    for t in range(n - 1, 0, -1):
        tol = 0.02 * k + 0.02
        m = (q[t - 1] + b) * k
        if abs(m - c[t - 1]) <= tol:
            pc[t] = c[t - 1]
            continue
        pc[t] = round(m, 2)
        b2 = c[t - 1] / k - q[t - 1]  # 先当作只有现金分红
        near = slice(
            max(0, t - 6), t - 1
        )  # 只看一天分不出送转和分红（前两天收盘相同时两种都对得上）
        if t >= 2 and np.abs((q[near] + b2) * k - c[near]).max() > tol:
            lo = max(0, t - 15)
            if t - lo >= 2 and np.ptp(q[lo:t]) > 0:
                k = max(float(np.polyfit(q[lo:t], c[lo:t], 1)[0]), 1e-6)
            b2 = float(np.mean(c[lo:t] / k - q[lo:t]))
        b = b2
    return pc


def frame(
    raw: list[list], qfq: list[list], code: str, is_st: bool, day: str = "9999"
) -> pd.DataFrame | None:
    """腾讯不复权日线 + 前复权日线 → broken.feat 要的列。"""
    qd = {r[0]: float(r[2]) for r in qfq}
    raw = [r for r in raw if len(r) >= 9 and r[0] in qd]
    if len(raw) < 2:
        return None
    # 前收盘用全部日线还原（前复权价是按最新一天调的），之后才截到信号日
    pc = preclose(np.array([float(r[2]) for r in raw]), np.array([qd[r[0]] for r in raw]))
    rows = [
        (r[0], code, float(r[1]), float(r[3]), float(r[4]), float(r[2]), float(p),
         float(r[8]) * 1e4, int(is_st), float(r[7]), float(r[8]))
        for r, p in zip(raw[1:], pc[1:], strict=True)
        if r[0] <= day
    ]  # fmt: skip
    if not rows:
        return None
    cols = ["date", "code", "open", "high", "low", "close", "preclose", "amount", "isST", "turn", "amt_wan"]  # fmt: skip
    return pd.DataFrame(rows, columns=cols)


def signal(g: pd.DataFrame, day: str) -> dict | None:
    """day 收盘后这只股票是不是断板反包候选：近 3 日涨停过、当天没涨停也没跌停、不是 ST。"""
    if g is None or not len(g) or g.date.iloc[-1] != day:
        return None
    v = feat(g)
    if v is None:
        return None
    T = v["n"] - 1
    lim, c, o, al, streak = v["lim"], v["c"], v["o"], v["al"], v["streak"]
    if v["st"][T] or lim[T] or v["isdn"][T]:
        return None
    L = next((T - k for k in (1, 2, 3) if lim[T - k]), None)
    if L is None:
        return None
    s = int(streak[L])
    A, B = L - s + 1, L + 1
    cap = float(v["cap"][T])
    d = dict(
        code=v["code"],
        close=float(c[T]),
        pct=round(float(v["pct"][T]) * 100, 2),
        cap=round(cap, 1) if np.isfinite(cap) else None,
        streak=s,
        gap_days=T - L,
        c_cap=bool(20 <= cap <= 150),
        c_2b=s <= 2,
        c_gap=bool(v["gap"][A]),
        c_vol=bool(v["vol1"][A]),
        c_pos=bool(v["pos"][A] <= 0.6),
        c_box=bool(v["box"][A] <= 0.4),
        c_act=bool(v["nl250"][A] >= 3),
        c_wash=bool(c[B] / o[B] - 1 <= -0.04),
        c_hold=bool(min(al[k] for k in range(B, T + 1)) >= al[A]),
        c_small=bool(T > B and all(abs(c[k] / o[k] - 1) <= 0.03 for k in range(B + 1, T + 1))),
        nl20=int(v["nl20"][T]) if np.isfinite(v["nl20"][T]) else 0,
        h_trace=bool(v["trace"][T]),
        h_mem=bool(v["mem60"][T]),
        limit_low=float(v["lo"][L]),
    )
    # 用户 2026-12-24 提出的叠加项，只记录和排序用（T1：只有 above20 在两段里涨停比例高 3 点以上，收益没有变好）
    a = pd.Series(v["ac"])
    m5, m10, m20 = (a.rolling(k).mean() for k in (5, 10, 20))
    dif = a.ewm(span=12, adjust=False).mean() - a.ewm(span=26, adjust=False).mean()
    dea = dif.ewm(span=9, adjust=False).mean()
    d["above20"] = bool(a[T] > m20[T])
    d["trend"] = bool(m20[T] > m20[T - 5] and m5[T] > m10[T])  # 20 日线向上且 5 日线在 10 日线上
    d["macd0"] = bool(dif[T] > dea[T] and dif[T] > 0)
    d["dscore"] = sum(d[k] for k in D_COLS)
    d["miss"] = [k for k in D_COLS if not d[k]]
    d["H"] = d["h_trace"] and d["nl20"] >= 3 and d["h_mem"]
    d["h_bt"] = d["H"] and d["c_cap"] and bool(v["vol1"][L])  # 回放里的 H 还要求市值和涨停量
    return d


def lists(sigs: list[dict]) -> tuple[list[dict], list[dict]]:
    """D：10 项符合 9 项以上，符合越多越前；H：有资金痕迹 + 近 20 日涨停 ≥ 3 次 + 资金记忆，涨停次数多的在前。
    股价不作门槛（用户 2026-12-24 要求）。"""
    d = sorted(
        (s for s in sigs if s["dscore"] >= 9), key=lambda s: (-s["dscore"], -overlay(s), s["code"])
    )
    h = sorted((s for s in sigs if s["H"]), key=lambda s: (-s["nl20"], -overlay(s), s["code"]))
    return d, h


def overlay(s: dict) -> int:
    """叠加项符合几条：在 20 日线上、上升趋势加金叉、当天资金净流入。只在原来并列时分先后。"""
    return int(s["above20"]) + int(s["trend"]) + int((s.get("flow1") or 0) > 0)


def flow(sym: str, day: str) -> tuple[float, float] | None:
    """新浪个股资金流向：day 当天和近 3 个交易日的净流入（元）。按成交单方向估算，不是交易所数据。"""
    params = {"page": 1, "num": 5, "sort": "opendate", "asc": 0, "daima": sym}
    rows = _get(FLOW, params, 3, "https://vip.stock.finance.sina.com.cn/") or []
    rows = sorted((r["opendate"], float(r["netamount"])) for r in rows if r["opendate"] <= day)
    if not rows or rows[-1][0] != day:
        return None
    return rows[-1][1], sum(x for _, x in rows[-3:])


def minute(sym: str) -> dict | None:
    d = _get(MINUTE, {"code": sym})["data"][sym]
    rows = d["data"]["data"]
    return {"date": d["data"]["date"], "bars": rows} if rows else None


def _one(item: tuple[str, str], day: str = "9999") -> pd.DataFrame | None:
    sym, name = item
    try:
        return frame(
            _bars(sym, ""), _bars(sym, "qfq"), f"{sym[:2]}.{sym[2:]}", "ST" in name.upper(), day
        )
    except Exception:  # noqa: BLE001 — 单只取不到不影响其余，数量写进日文件
        return None


def run(
    day: str,
    previous: Path,
    out: Path,
    names: dict[str, str] | None = None,
    load: Callable[[tuple[str, str], str], pd.DataFrame | None] = _one,
    load_minute: Callable[[str], dict | None] = minute,
    now: datetime | None = None,
    load_flow: Callable[[str, str], tuple[float, float] | None] = flow,
) -> dict | None:
    out.mkdir(parents=True, exist_ok=True)
    local_now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    saved = local_now.isoformat(timespec="seconds")
    is_same_day = local_now.date().isoformat() == day
    names = universe() if names is None else names
    old = previous / "dh_ledger.csv"
    ledger = (
        pd.read_csv(old, dtype=str, keep_default_na=False)
        if old.exists()
        else pd.DataFrame(columns=LEDGER)
    )
    doc = None
    if not (previous / f"dh_{day}.json").exists() and day not in set(ledger.date):
        with ThreadPoolExecutor(8) as ex:
            frames = list(ex.map(lambda it: load(it, day), names.items()))
        got = [g for g in frames if g is not None]
        if len(got) < 0.9 * len(names):
            raise RuntimeError(f"日线只取到 {len(got)} / {len(names)} 只，不写名单")
        sigs = [s for s in (signal(g, day) for g in got) if s]
        if sum(g.date.iloc[-1] == day for g in got) < 0.5 * len(got):
            raise RuntimeError(f"日线里没有 {day}，可能不是交易日或数据未更新")
        for s in {x["code"]: x for pair in lists(sigs) for x in pair}.values():
            try:
                got_flow = load_flow(s["code"].replace(".", ""), day)
            except Exception:  # noqa: BLE001 — 取不到记空，不当成 0
                got_flow = None
            s["flow1"], s["flow3"] = got_flow or (None, None)
            s["name"] = names.get(s["code"].replace(".", ""), "")
            time.sleep(0.2)
        d, h = lists(sigs)
        doc = dict(
            date=day, version=VERSION, saved_at=saved, source="腾讯日线（不复权 + 前复权）、新浪 hs_a 名单、新浪个股资金流向（净流入，元）",
            note="只做记录，不是买入建议；分时买点没有回测。ST 按当天名称判断。"
            "叠加项（20 日线上、趋势加金叉、资金净流入）只在并列时分先后；资金流向没有回测。"
            "当晚有没有被消息点名，见事件驱动账本的同日记录。",
            universe=len(names), loaded=len(got), pool=len(sigs), D=d, H=h,
        )  # fmt: skip
        (out / f"dh_{day}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "dh_latest.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        rows = [
            {**{k: s.get(k) for k in LEDGER}, "date": day, "version": VERSION, "kind": kind,
             "rank": i + 1, "miss": "|".join(s["miss"]), "saved_at": saved}
            for kind, lst in (("D", d), ("H", h)) for i, s in enumerate(lst)
        ]  # fmt: skip
        ledger = pd.concat(
            [ledger, pd.DataFrame(rows, columns=LEDGER).astype(str)], ignore_index=True
        )
    text = ledger.to_csv(index=False, lineterminator="\n")
    if old.exists() and not text.startswith(old.read_text(encoding="utf-8").replace("\r\n", "\n")):
        raise RuntimeError("账本只能在末尾追加，已有的行被改动，不写")
    (out / "dh_ledger.csv").write_text(text, encoding="utf-8", newline="\n")
    # 分钟线：最近 KEEP 个名单日（含当天）里出现过的股票。腾讯只留当天分时，延迟跨日补跑日线名单时跳过分钟线抓取。
    first, fill = previous / f"dh_min_{day}.json", previous / f"dh_min_{day}_fill.json"
    recent = sorted(d for d in set(ledger.date) if d <= day)[-(KEEP + 1) :]
    if not is_same_day:
        codes, target = [], first.name
    elif not first.exists():
        codes, target = sorted(set(ledger.code[ledger.date.isin(recent)])), first.name
    elif not fill.exists():
        codes, target = json.loads(first.read_text()).get("missing", []), fill.name
    else:
        codes, target = [], first.name
    mins, missing = {}, []
    for code in codes:
        try:
            m = load_minute(code.replace(".", ""))
        except Exception:  # noqa: BLE001
            m = None
        if m and m["date"] == day.replace("-", ""):
            mins[code] = m["bars"]
        else:
            missing.append(code)
        time.sleep(0.1)
    if mins:
        (out / target).write_text(json.dumps(
            dict(date=day, saved_at=saved, source="腾讯分时（时间 价格 累计成交量手 累计成交额元）",
                 list_dates=recent, missing=missing, minutes=mins), ensure_ascii=False))  # fmt: skip
    return doc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--previous", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--date", default="")
    a = ap.parse_args()
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    day = a.date or now.date().isoformat()
    if not a.date and now.strftime("%H:%M") < "15:05":
        print("收盘前不存档")
        return 0
    doc = run(day, a.previous, a.out)
    if doc:
        print(day, "D", [s["name"] for s in doc["D"]], "H", [s["name"] for s in doc["H"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
