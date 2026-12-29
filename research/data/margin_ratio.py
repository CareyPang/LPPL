"""两融市场平均维持担保比例：只作背景读数与历史对照，不构成买卖指令。

来源：东方财富数据中心“两融账户信息”（转自中证数据的每日统计），比行情晚一个交易日公布；
沪深 300 历史收盘价来自腾讯免封官方日 K 接口（newfqkline/get）。
公布值不等于“担保物总价值 ÷ 两融余额”，具体统计口径没有找到官方文件。
"""
from __future__ import annotations

import statistics
import time
from datetime import date

import requests

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/newfqkline/get"
SOURCE = "东方财富数据中心·两融账户信息（转自中证数据）"
SCHEMA_PANEL = "margin_ratio_v1"
LEVELS = (240, 230)
RECENT = 20
MIN_ROWS = 250
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://data.eastmoney.com/rzrq/total.html",
}
NOTE = (
    "全市场融资融券账户的平均维持担保比例，比行情晚一个交易日公布。数值越低，说明融资账户离追加担保物越近。"
    "只作背景读数，没有回测：低位不等于止跌，也没有任何官方文件把某个数值定为入市条件。"
)

LANDMARK_WINDOWS = (
    ("2013-06 钱荒底", "2013-06-15", "2013-07-05"),
    ("2015-08 股灾 2.0", "2015-08-20", "2015-09-05"),
    ("2016-01 熔断底", "2016-01-15", "2016-02-05"),
    ("2018-10 政策底", "2018-10-10", "2018-10-25"),
    ("2019-01 2440 底", "2018-12-25", "2019-01-10"),
    ("2022-04 2863 底", "2022-04-20", "2022-05-05"),
    ("2024-02 2635 汇金增持 ETF", "2024-01-20", "2024-02-08"),
    ("2024-09 924 前夕", "2024-09-05", "2024-09-24"),
    ("2025-04 关税冲击托底", "2025-04-01", "2025-04-15"),
)


def _polite_get(client: requests.Session, url: str, params: dict, timeout: int = 20):
    for attempt in range(4):
        try:
            time.sleep(0.35 if attempt == 0 else 1.2 * attempt)
            resp = client.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception:
            if attempt == 3:
                raise


def fetch(session=None) -> list[dict]:
    """全部历史，按日期升序；每行 date、ratio（%）、balance_yi（两融余额，亿元）。"""
    own_session = session is None
    client = requests.Session() if own_session else session
    if own_session:
        client.headers.update(HTTP_HEADERS)
    rows, page, pages, total = [], 1, 1, 0
    while page <= pages:
        params = {
            "reportName": "RPTA_WEB_MARGIN_DAILYTRADE",
            "columns": "STATISTICS_DATE,AVG_GUARANTEE_RATIO,MARGIN_BALANCE",
            "pageNumber": page,
            "pageSize": 500,
            "sortColumns": "STATISTICS_DATE",
            "sortTypes": "-1",
        }
        if own_session:
            response = _polite_get(client, URL, params=params, timeout=20)
        else:
            response = client.get(URL, params=params, timeout=20)
            response.raise_for_status()
        result = response.json().get("result") or {}
        data = result.get("data") or []
        if not data:  # 某一页空着返回时整次作废，不拿半截历史算位置
            raise RuntimeError(f"担保比例第 {page} 页没有数据")
        pages, total = int(result.get("pages") or 0), int(result.get("count") or 0)
        for item in data:
            rows.append(
                {
                    "date": str(item["STATISTICS_DATE"])[:10],
                    "ratio": item.get("AVG_GUARANTEE_RATIO"),
                    "balance_yi": item.get("MARGIN_BALANCE"),
                }
            )
        page += 1
    if len(rows) != total:
        raise RuntimeError(f"担保比例应有 {total} 行，只取到 {len(rows)} 行")
    return sorted(rows, key=lambda r: r["date"])


def fetch_hs300(start_date: str = "2012-09-01", end_date: str | None = None, session=None) -> dict[str, float]:
    """拉取沪深 300 历史日线收盘价（腾讯免封源，分段拉全历史）。"""
    client = session or requests.Session()
    end_s = end_date or date.today().isoformat()
    y_start = int(start_date[:4])
    y_end = int(end_s[:4])
    out: dict[str, float] = {}
    y = y_start
    while y <= y_end:
        seg_s = f"{y}-01-01" if y > y_start else start_date
        seg_e = f"{min(y + 3, y_end)}-12-31"
        if seg_e > end_s:
            seg_e = end_s
        resp = client.get(
            TENCENT_KLINE_URL,
            params={"param": f"sh000300,day,{seg_s},{seg_e},1500,"},
            timeout=20,
        )
        resp.raise_for_status()
        node = (resp.json().get("data") or {}).get("sh000300") or {}
        for row in node.get("day") or []:
            if isinstance(row, list) and len(row) >= 3:
                try:
                    out[str(row[0])[:10]] = round(float(row[2]), 2)
                except (TypeError, ValueError):
                    continue
        y += 4
    return out


def classify_zone(ratio: float, watch: float = 240.0, deep: float = 230.0) -> dict:
    """按历史分档返回客观状态与提示文案（不给买卖指令）。"""
    if ratio <= deep:
        return {
            "zone": "deep_low",
            "alert_level": "high",
            "alert_title": f"已跌破 {int(deep)}% 深度低位观察带（当前 {ratio:.2f}%）",
            "alert_desc": (
                "全市场平均维持担保比例已落入历史极低 5% 分位附近，左尾高杠杆融资盘逼近追加/平仓线；"
                "建议同步核对宽基 ETF 份额放量与破净/右侧止跌信号，防范 2018 年式阴跌钝化。"
            ),
        }
    if ratio <= watch:
        return {
            "zone": "watch_low",
            "alert_level": "elevated",
            "alert_title": f"已进入 220%–240% 左侧观察区（当前 {ratio:.2f}%）",
            "alert_desc": (
                "已触及历次大底与护盘高频出现的 220%–240% 区间；历史不保证即刻止跌，"
                "宜联动观察国家队宽基 ETF 份额与右侧均线确认。"
            ),
        }
    if ratio <= 250.0:
        gap = ratio - watch
        return {
            "zone": "approaching",
            "alert_level": "watch",
            "alert_title": f"临近 240% 左侧观察线（当前 {ratio:.2f}%，距 240% 仅 +{gap:.2f} 个百分点）",
            "alert_desc": "融资账户安全垫已明显收窄至历史偏低分位，若继续下探至 240% 以下将进入高关注区。",
        }
    if ratio >= 280.0:
        return {
            "zone": "high",
            "alert_level": "warm",
            "alert_title": f"处于高位安全垫区间（当前 {ratio:.2f}%）",
            "alert_desc": "平均维持担保比例接近历史阶段高点中位线，杠杆盘短期浮盈较厚、情绪偏热。",
        }
    return {
        "zone": "neutral",
        "alert_level": "normal",
        "alert_title": f"处于常态区间（当前 {ratio:.2f}%）",
        "alert_desc": "位于 250%–280% 中性区间，融资盘整体安全垫相对平稳。",
    }


def detect_extrema(valid: list[dict], half_window: int = 55) -> dict:
    """识别 2012 年以来的阶段性局部低点与高点，并给出低/高点中位线。"""
    n = len(valid)
    lows: list[dict] = []
    highs: list[dict] = []
    if n < half_window * 2 + 1:
        return {"lows": lows, "highs": highs, "low_median": 230.8, "high_median": 283.3}
    ratios = [r["ratio"] for r in valid]
    for i in range(half_window, n - half_window):
        w = ratios[i - half_window : i + half_window + 1]
        v = ratios[i]
        if v == min(w) and v <= 260.0:
            if not lows or i - lows[-1]["_idx"] >= half_window:
                lows.append({"_idx": i, "date": valid[i]["date"], "ratio": round(v, 2)})
        elif v == max(w) and v >= 260.0:
            if not highs or i - highs[-1]["_idx"] >= half_window:
                highs.append({"_idx": i, "date": valid[i]["date"], "ratio": round(v, 2)})
    low_vals = [x["ratio"] for x in lows if x["ratio"] <= 255.0]
    high_vals = [x["ratio"] for x in highs if x["ratio"] >= 265.0]
    low_med = round(statistics.median(low_vals), 2) if low_vals else 230.8
    high_med = round(statistics.median(high_vals), 2) if high_vals else 283.3
    return {
        "lows": [{k: v for k, v in x.items() if k != "_idx"} for x in lows],
        "highs": [{k: v for k, v in x.items() if k != "_idx"} for x in highs],
        "low_median": low_med,
        "high_median": high_med,
    }


def episode_stats(
    valid: list[dict],
    hs300_map: dict[str, float],
    thresholds: tuple[float, ...] = (240.0, 235.0, 230.0),
    gap_days: int = 60,
) -> list[dict]:
    """按独立事件段（间隔 >= gap_days 交易日）统计首次跌破阈值后沪深 300 的 60/120 日真实表现。"""
    hs_dates = sorted(hs300_map)
    hs_idx = {d: i for i, d in enumerate(hs_dates)}
    out = []
    for thresh in thresholds:
        r60_list, r120_list = [], []
        last_idx = -9999
        n_total = 0
        for r in valid:
            d = r["date"]
            if d not in hs_idx:
                continue
            idx = hs_idx[d]
            if r["ratio"] <= thresh and idx - last_idx >= gap_days:
                n_total += 1
                c0 = hs300_map[d]
                if c0 > 0 and idx + 60 < len(hs_dates):
                    r60_list.append((hs300_map[hs_dates[idx + 60]] / c0 - 1.0) * 100.0)
                if c0 > 0 and idx + 120 < len(hs_dates):
                    r120_list.append((hs300_map[hs_dates[idx + 120]] / c0 - 1.0) * 100.0)
                last_idx = idx
        out.append(
            {
                "threshold": int(thresh),
                "episodes": n_total,
                "win_60d_pct": round(sum(x > 0 for x in r60_list) / len(r60_list) * 100, 1) if r60_list else None,
                "median_60d_pct": round(statistics.median(r60_list), 1) if r60_list else None,
                "win_120d_pct": round(sum(x > 0 for x in r120_list) / len(r120_list) * 100, 1) if r120_list else None,
                "median_120d_pct": round(statistics.median(r120_list), 1) if r120_list else None,
            }
        )
    return out


def block(rows: list[dict], asof: str) -> dict:
    """只用 asof 及以前的行；有效读数不足 MIN_ROWS 时报错，不拿残缺历史算位置。"""
    valid = [r for r in rows if r["date"] <= asof and isinstance(r.get("ratio"), (int, float)) and r["ratio"] > 0]
    if len(valid) < MIN_ROWS:
        raise RuntimeError(f"担保比例有效读数只有 {len(valid)} 行")
    values = [r["ratio"] for r in valid]
    latest, low = valid[-1], min(valid, key=lambda r: r["ratio"])
    recent = [
        {
            "date": r["date"],
            "ratio": round(r["ratio"], 1),
            "balance_yi": None if r.get("balance_yi") is None else round(r["balance_yi"]),
        }
        for r in valid[-RECENT:][::-1]
    ]
    return {
        "asof": latest["date"],
        "since": valid[0]["date"],
        "n": len(valid),
        "source": SOURCE,
        "evidence": "descriptive",
        "tested": False,
        "note": NOTE,
        "ratio": round(latest["ratio"], 1),
        "balance_yi": recent[0]["balance_yi"],
        "rank_pct": round(sum(v <= latest["ratio"] for v in values) / len(values) * 100),
        "median": round(statistics.median(values), 1),
        "low": {"date": low["date"], "ratio": round(low["ratio"], 1)},
        "below": [{"level": k, "pct": round(sum(v < k for v in values) / len(values) * 100, 1)} for k in LEVELS],
        "recent": recent,
    }


def build_panel(rows: list[dict], hs300_map: dict[str, float] | None, asof: str) -> dict:
    """构建市场页「两融平均维持担保比例 vs 沪深300」全历史可视化与提醒快照。"""
    valid = [r for r in rows if r["date"] <= asof and isinstance(r.get("ratio"), (int, float)) and r["ratio"] > 0]
    if len(valid) < MIN_ROWS:
        raise RuntimeError(f"担保比例有效读数只有 {len(valid)} 行")
    hs = hs300_map or {}
    values = [r["ratio"] for r in valid]
    latest = valid[-1]
    ext = detect_extrema(valid)
    zone_info = classify_zone(latest["ratio"])

    hs_dates = sorted(d for d in hs if d <= asof)
    latest_hs = hs.get(latest["date"])
    if latest_hs is None and hs_dates:
        latest_hs = hs[hs_dates[-1]]
    hs_pct = None
    if len(hs_dates) >= 2 and hs[hs_dates[-2]] > 0:
        hs_pct = round((hs[hs_dates[-1]] / hs[hs_dates[-2]] - 1.0) * 100.0, 2)

    landmarks = []
    for label, s_day, e_day in LANDMARK_WINDOWS:
        sub = [r for r in valid if s_day <= r["date"] <= e_day]
        if sub:
            lo = min(sub, key=lambda x: x["ratio"])
            landmarks.append(
                {
                    "label": label,
                    "date": lo["date"],
                    "ratio": round(lo["ratio"], 2),
                    "balance_yi": None if lo.get("balance_yi") is None else round(lo["balance_yi"]),
                    "hs300": hs.get(lo["date"]),
                }
            )

    series = [
        [
            r["date"],
            round(r["ratio"], 2),
            None if r.get("balance_yi") is None else round(r["balance_yi"], 1),
            hs.get(r["date"]),
        ]
        for r in valid
    ]

    return {
        "schema": SCHEMA_PANEL,
        "asof": latest["date"],
        "since": valid[0]["date"],
        "n": len(valid),
        "source": SOURCE,
        "evidence": "descriptive",
        "tested": False,
        "note": NOTE,
        "latest": {
            "date": latest["date"],
            "ratio": round(latest["ratio"], 2),
            "balance_yi": None if latest.get("balance_yi") is None else round(latest["balance_yi"]),
            "hs300": latest_hs,
            "hs300_pct": hs_pct,
            "rank_pct": round(sum(v <= latest["ratio"] for v in values) / len(values) * 100, 1),
            "median": round(statistics.median(values), 2),
            "below_240_pct": round(sum(v <= 240.0 for v in values) / len(values) * 100, 1),
            "below_230_pct": round(sum(v <= 230.0 for v in values) / len(values) * 100, 1),
            **zone_info,
        },
        "thresholds": {
            "band_low": 220.0,
            "deep": 230.0,
            "watch": 240.0,
            "low_median": ext["low_median"],
            "high_median": ext["high_median"],
        },
        "extrema": {"lows": ext["lows"], "highs": ext["highs"]},
        "landmarks": landmarks,
        "episodes": episode_stats(valid, hs) if hs else [],
        "series": series,
    }
