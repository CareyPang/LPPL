"""布林威廉·升级版 V2（R0–R8 多轮迭代研究策略模块，严格 T+1 无未来函数）。

说明：
- 本模块为量化研究与回测复现代码，不构成任何投资建议或买卖指令。
- 策略由原版「小通子」布林威廉公式经 8 轮 IS (<=2021) / OOS (2022–2026) 迭代演进而来，
  保留核心指标结构并修复四类缺陷：量纲错配、闲置 WRMA/破下轨未参与条件、无止损尾部深套、
  上轨过早止盈切掉主升浪。
- 内置 5 档预设：
  * ``r8a``（默认推荐）：破下轨 + MACD/WR 底背离 + WRMA>0.72 拐头 + 收回下轨阳线；
    2.5 ATR 硬止损 + 过中轨保本移损 + 冲上轨骑行追踪 + 25 日时间止损。
  * ``r8b``（高胜率平衡版）：同 ``r8a`` 买点，关闭中轨保本洗盘、3.0 ATR 硬止损 + 35 日超时。
  * ``r6``（宽基指数/ETF 反抽版）：近 6 日破下轨 + WRMA>0.75 拐头 + 中轨保本 + 上轨骑行。
  * ``t1``（大市值流动龙头突破版）：BOLLB 上穿 0.90 + MA60 多头 + WRMA<0.30 + 放量 + 3 ATR 追踪；
    经全市场 5,000+ 只股 OOS 证伪，严禁用于小盘题材股。
  * ``r0``（原版基线）：仅用于前后对照复现。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import requests

TENCENT_HOSTS = (
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://web.ifzq.gtimg.cn",
    "https://ifzq.gtimg.cn",
)
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}


@dataclass(frozen=True)
class StrategyConfig:
    """策略预设参数（与通达信升级版 V2 公式逐项对应）。"""

    name: str
    exit_mode: str  # orig_s | mr_ride | trend_3atr
    stop_atr: float = 2.5
    trail_atr: float = 2.2
    max_hold: int = 25
    use_be_mid: bool = True
    wr_threshold: float = 0.72
    po_window: int = 8
    require_divergence: bool = True


PRESETS: dict[str, StrategyConfig] = {
    "r0": StrategyConfig(
        name="r0",
        exit_mode="orig_s",
        stop_atr=0.0,
        trail_atr=0.0,
        max_hold=0,
        use_be_mid=False,
        wr_threshold=0.0,
        po_window=0,
        require_divergence=False,
    ),
    "r6": StrategyConfig(
        name="r6",
        exit_mode="mr_ride",
        stop_atr=2.5,
        trail_atr=2.2,
        max_hold=25,
        use_be_mid=True,
        wr_threshold=0.75,
        po_window=6,
        require_divergence=False,
    ),
    "r8a": StrategyConfig(
        name="r8a",
        exit_mode="mr_ride",
        stop_atr=2.5,
        trail_atr=2.2,
        max_hold=25,
        use_be_mid=True,
        wr_threshold=0.72,
        po_window=8,
        require_divergence=True,
    ),
    "r8b": StrategyConfig(
        name="r8b",
        exit_mode="mr_ride",
        stop_atr=3.0,
        trail_atr=2.5,
        max_hold=35,
        use_be_mid=False,
        wr_threshold=0.72,
        po_window=8,
        require_divergence=True,
    ),
    "t1": StrategyConfig(
        name="t1",
        exit_mode="trend_3atr",
        stop_atr=2.0,
        trail_atr=3.0,
        max_hold=0,
        use_be_mid=False,
        wr_threshold=0.30,
        po_window=0,
        require_divergence=False,
    ),
}


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """计算全部严格向后（无未来函数）的布林、威廉、MACD、ATR 与底背离特征。"""
    required = {"date", "open", "high", "low", "close"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"输入行情缺少必要列: {sorted(missing)}")

    out = df.sort_values("date").reset_index(drop=True).copy()
    c = out["close"].astype(float)
    h = out["high"].astype(float)
    low = out["low"].astype(float)
    vol = out["volume"].astype(float) if "volume" in out.columns else pd.Series(0.0, index=out.index)

    mid = c.rolling(20, min_periods=20).mean()
    std20 = c.rolling(20, min_periods=20).std(ddof=1)
    upper = mid + 2.0 * std20
    lower = mid - 2.0 * std20
    span = upper - lower
    bollb = pd.Series(np.where(span > 0, (c - lower) / span, np.nan), index=out.index)
    width = 0.6 * span / mid

    hhv14 = h.rolling(14, min_periods=14).max()
    llv14 = low.rolling(14, min_periods=14).min()
    wr_span = hhv14 - llv14
    wr = pd.Series(np.where(wr_span > 0, (hhv14 - c) / wr_span, np.nan), index=out.index)
    wrma = wr.rolling(5, min_periods=5).mean()

    dif = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    dea = dif.ewm(span=9, adjust=False).mean()
    md = 2.0 * (dif - dea)

    prev_c = c.shift(1)
    tr = pd.concat([(h - low), (h - prev_c).abs(), (low - prev_c).abs()], axis=1).max(axis=1)
    atr14 = tr.rolling(14, min_periods=14).mean()

    ma10 = c.rolling(10, min_periods=10).mean()
    ma60 = c.rolling(60, min_periods=60).mean()
    vol_ma20 = vol.rolling(20, min_periods=20).mean()

    orig_b = (bollb.shift(1) <= width.shift(1)) & (bollb > width) & (md >= md.shift(1))
    orig_s = (bollb.shift(1) > 1.0) & (bollb < 1.0)
    po = c < lower

    # 严格过去窗口底背离：近 5 日处于前 25 日低位区，同时 DIF 抬高或 WRMA 低于前高
    low_prev = c.shift(5).rolling(25, min_periods=15).min()
    dif_prev = dif.shift(5).rolling(25, min_periods=15).min()
    wrma_prev_hi = wrma.shift(5).rolling(25, min_periods=15).max()
    near_low = c.rolling(5, min_periods=3).min() <= low_prev * 1.01
    div_bull = near_low & ((dif > dif_prev) | (wrma < wrma_prev_hi - 0.06))

    out["mid"] = mid
    out["upper"] = upper
    out["lower"] = lower
    out["bollb"] = bollb
    out["width"] = width
    out["wr"] = wr
    out["wrma"] = wrma
    out["dif"] = dif
    out["dea"] = dea
    out["md"] = md
    out["atr14"] = atr14
    out["ma10"] = ma10
    out["ma60"] = ma60
    out["vol_ma20"] = vol_ma20
    out["prev_close"] = prev_c
    out["orig_b"] = orig_b.fillna(False)
    out["orig_s"] = orig_s.fillna(False)
    out["po"] = po.fillna(False)
    out["div_bull"] = div_bull.fillna(False)
    return out


def generate_entry_signals(ind: pd.DataFrame, variant: str = "r8a") -> np.ndarray:
    """按预设档位生成日收盘入场布尔信号数组。"""
    if variant not in PRESETS:
        raise ValueError(f"未知策略档位 {variant!r}，可选: {sorted(PRESETS)}")
    cfg = PRESETS[variant]
    if variant == "r0":
        return ind["orig_b"].to_numpy(bool)
    if variant == "t1":
        brk = (ind["bollb"] > 0.90) & (ind["bollb"].shift(1) <= 0.90)
        trend = (
            (ind["close"] > ind["ma60"])
            & (ind["ma60"] >= ind["ma60"].shift(10))
            & (ind["dif"] > 0)
            & (ind["md"] > 0)
        )
        vol_ok = (ind["vol_ma20"] <= 0) | (ind["volume"] > ind["vol_ma20"] * 1.10)
        return (brk & trend & (ind["wrma"] < cfg.wr_threshold) & vol_ok).fillna(False).to_numpy(bool)

    rec_po = ind["po"].rolling(cfg.po_window, min_periods=1).max().astype(bool)
    turn = (
        (ind["wrma"].shift(1) > cfg.wr_threshold)
        & (ind["wrma"] < ind["wrma"].shift(1))
        & (ind["md"] > ind["md"].shift(1))
        & (ind["close"] > ind["lower"])
        & (ind["bollb"] < 0.45)
        & (ind["close"] > ind["open"])
    )
    cond = rec_po & turn
    if cfg.require_divergence:
        cond = cond & ind["div_bull"]
    return cond.fillna(False).to_numpy(bool)


def backtest_series(
    df: pd.DataFrame,
    variant: str = "r8a",
    start: str | None = None,
    end: str | None = None,
    cost: float = 0.002,
    is_a_stock: bool = True,
) -> dict:
    """单标的严格 T+1 次日开盘回测（含涨跌停过滤与期末强制平仓，零隐藏浮亏）。"""
    if variant not in PRESETS:
        raise ValueError(f"未知策略档位 {variant!r}，可选: {sorted(PRESETS)}")
    cfg = PRESETS[variant]
    ind = compute_indicators(df)
    sig_full = generate_entry_signals(ind, variant=variant)

    mask = np.ones(len(ind), dtype=bool)
    if start is not None:
        mask &= (ind["date"].astype(str) >= start).to_numpy(bool)
    if end is not None:
        mask &= (ind["date"].astype(str) <= end).to_numpy(bool)

    sub = ind.loc[mask].reset_index(drop=True)
    sig = sig_full[mask]
    if len(sub) < 2:
        return {"variant": variant, "trades": [], "cagr": 0.0, "bh_cagr": 0.0, "mdd": 0.0, "bh_mdd": 0.0, "exposure": 0.0}

    dates = sub["date"].astype(str).to_numpy()
    opens = sub["open"].to_numpy(float)
    highs = sub["high"].to_numpy(float)
    closes = sub["close"].to_numpy(float)
    prev_c = sub["prev_close"].to_numpy(float)
    atrs = sub["atr14"].to_numpy(float)
    bollb = sub["bollb"].to_numpy(float)
    orig_s = sub["orig_s"].to_numpy(bool)
    ma10 = sub["ma10"].to_numpy(float)
    md = sub["md"].to_numpy(float)

    in_pos = False
    entry_px = 0.0
    entry_i = -1
    stop_px = 0.0
    peak_px = 0.0
    hit_mid = False
    hit_upper = False
    pend_exit = False
    exit_reason = ""

    trades: list[dict] = []
    eq = np.ones(len(sub), dtype=float)
    held_days = 0

    for i in range(1, len(sub)):
        if in_pos and pend_exit:
            can_sell = True
            if is_a_stock and np.isfinite(prev_c[i]) and prev_c[i] > 0:
                if opens[i] <= prev_c[i] * 0.905 and highs[i] <= prev_c[i] * 0.905:
                    can_sell = False
            if can_sell:
                ret = (opens[i] / entry_px) * (1.0 - cost) - 1.0
                trades.append(
                    {
                        "entry_date": dates[entry_i],
                        "exit_date": dates[i],
                        "entry_px": float(entry_px),
                        "exit_px": float(opens[i]),
                        "hold": int(i - entry_i),
                        "ret": float(ret),
                        "reason": exit_reason,
                    }
                )
                eq[i] = eq[i - 1] * (opens[i] / closes[i - 1]) * (1.0 - cost / 2.0)
                in_pos = False
                pend_exit = False
                exit_reason = ""
                continue
        elif not in_pos and sig[i - 1]:
            can_buy = True
            if is_a_stock and np.isfinite(prev_c[i]) and prev_c[i] > 0:
                if opens[i] >= prev_c[i] * 1.095:
                    can_buy = False
            if can_buy:
                in_pos = True
                entry_px = opens[i]
                entry_i = i
                ar = atrs[i - 1] if np.isfinite(atrs[i - 1]) and atrs[i - 1] > 0 else entry_px * 0.03
                stop_px = entry_px - cfg.stop_atr * ar if cfg.stop_atr > 0 else 0.0
                peak_px = highs[i]
                hit_mid = False
                hit_upper = False
                pend_exit = False
                exit_reason = ""
                eq[i] = eq[i - 1] * (1.0 - cost / 2.0) * (closes[i] / opens[i])
                held_days += 1
                continue

        if in_pos:
            held_days += 1
            eq[i] = eq[i - 1] * (closes[i] / closes[i - 1])
            if highs[i] > peak_px:
                peak_px = highs[i]
            c = closes[i]
            ar = atrs[i] if np.isfinite(atrs[i]) and atrs[i] > 0 else c * 0.03
            hold = i - entry_i
            if np.isfinite(bollb[i]) and bollb[i] >= 0.55:
                hit_mid = True
            if np.isfinite(bollb[i]) and bollb[i] >= 0.95:
                hit_upper = True

            if cfg.exit_mode == "orig_s":
                if orig_s[i]:
                    pend_exit, exit_reason = True, "orig_s"
            elif cfg.exit_mode == "trend_3atr":
                trail = max(stop_px, peak_px - cfg.trail_atr * ar)
                if c < trail:
                    pend_exit, exit_reason = True, "trail_stop"
            elif cfg.exit_mode == "mr_ride":
                if cfg.use_be_mid and hit_mid:
                    stop_px = max(stop_px, entry_px * 0.995)
                if c < stop_px:
                    pend_exit = True
                    exit_reason = "be_stop" if (cfg.use_be_mid and hit_mid) else "atr_stop"
                elif hit_upper:
                    if c < peak_px - cfg.trail_atr * ar or (
                        np.isfinite(ma10[i]) and c < ma10[i] and md[i] < md[i - 1]
                    ):
                        pend_exit, exit_reason = True, "upper_ride_exit"
                elif cfg.max_hold > 0 and hold >= cfg.max_hold and c < entry_px * 1.03:
                    pend_exit, exit_reason = True, "time_stop"
        else:
            eq[i] = eq[i - 1]

    if in_pos:
        ret = (closes[-1] / entry_px) * (1.0 - cost) - 1.0
        trades.append(
            {
                "entry_date": dates[entry_i],
                "exit_date": dates[-1],
                "entry_px": float(entry_px),
                "exit_px": float(closes[-1]),
                "hold": int(len(sub) - 1 - entry_i),
                "ret": float(ret),
                "reason": "eop_mark_to_market",
            }
        )

    years = max(1.0 / 12.0, len(sub) / 242.0)
    bh_eq = closes / closes[0]
    return {
        "variant": variant,
        "trades": trades,
        "cagr": float(eq[-1] ** (1.0 / years) - 1.0),
        "bh_cagr": float(bh_eq[-1] ** (1.0 / years) - 1.0),
        "mdd": float((eq / np.maximum.accumulate(eq) - 1.0).min()),
        "bh_mdd": float((bh_eq / np.maximum.accumulate(bh_eq) - 1.0).min()),
        "exposure": float(held_days / max(1, len(sub) - 1)),
    }


def summarize_trades(trades: list[dict]) -> dict:
    """汇总交易胜率、盈亏比、利润因子、期望、5% 尾亏及按月正收益占比（防事件聚类虚高）。"""
    if not trades:
        return {
            "n_trades": 0,
            "win_rate": None,
            "plr": None,
            "profit_factor": None,
            "expectancy": None,
            "median_ret": None,
            "tail_loss_p05": None,
            "avg_hold": None,
            "n_months": 0,
            "monthly_win_rate": None,
        }
    rets = np.array([t["ret"] for t in trades], dtype=float)
    wins = rets[rets > 0]
    losses = rets[rets <= 0]
    plr = float(abs(wins.mean() / losses.mean())) if len(wins) and len(losses) else None
    pf = float(wins.sum() / abs(losses.sum())) if len(wins) and len(losses) else None
    tdf = pd.DataFrame(trades)
    tdf["ym"] = tdf["entry_date"].astype(str).str[:7]
    m_grp = tdf.groupby("ym")["ret"].mean()
    return {
        "n_trades": int(len(rets)),
        "win_rate": float((rets > 0).mean()),
        "plr": plr,
        "profit_factor": pf,
        "expectancy": float(rets.mean()),
        "median_ret": float(np.median(rets)),
        "tail_loss_p05": float(np.quantile(rets, 0.05)),
        "avg_hold": float(np.mean([t["hold"] for t in trades])),
        "n_months": int(len(m_grp)),
        "monthly_win_rate": float((m_grp > 0).mean()) if len(m_grp) else None,
    }


def fetch_tencent_a_hfq(symbol: str, start: str = "2014-01-01", end: str | None = None, adjust: str = "hfq") -> pd.DataFrame:
    """遵循 a-stock-data §1.2 规范拉取腾讯新版复权日 K（默认后复权 hfq，防高分红前复权归零畸变）。"""
    first = datetime.strptime(start, "%Y-%m-%d").date()
    last = datetime.strptime(end, "%Y-%m-%d").date() if end else datetime.today().date()
    sess = requests.Session()
    sess.headers.update(HTTP_HEADERS)
    by_date: dict[str, dict] = {}
    cur = first
    while cur <= last:
        stop = min(cur + timedelta(days=699), last)
        param = f"{symbol},day,{cur.isoformat()},{stop.isoformat()},640,{adjust}"
        node = None
        for host in TENCENT_HOSTS:
            try:
                resp = sess.get(f"{host}/appstock/app/newfqkline/get", params={"param": param}, timeout=12)
                data = resp.json().get("data")
                if isinstance(data, dict) and symbol in data:
                    node = data[symbol]
                    break
            except Exception:
                continue
        if isinstance(node, dict):
            key = (adjust + "day") if adjust else "day"
            items = node.get(key) if key in node else node.get("day")
            for item in items or []:
                day = str(item[0])[:10]
                if cur.isoformat() <= day <= stop.isoformat():
                    o, c, h, low, v = float(item[1]), float(item[2]), float(item[3]), float(item[4]), float(item[5])
                    if c > 0 and o > 0:
                        by_date[day] = {"date": day, "open": o, "high": h, "low": low, "close": c, "volume": v}
        cur = stop + timedelta(days=1)
    return pd.DataFrame(sorted(by_date.values(), key=lambda r: r["date"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="布林威廉·升级版 V2 单标的回测工具（研究用途）")
    parser.add_argument("--symbol", required=True, help="如 sh000300 / sh600519 / sz002594")
    parser.add_argument("--variant", default="r8a", choices=sorted(PRESETS))
    parser.add_argument("--start", default="2022-01-01")
    parser.add_argument("--end", default=None)
    parser.add_argument("--adjust", default="hfq", choices=["hfq", "qfq", ""])
    parser.add_argument("--cost", type=float, default=0.002)
    args = parser.parse_args(argv)

    is_index = args.symbol.startswith(("sh000", "sz399"))
    adj = "" if is_index else args.adjust
    df = fetch_tencent_a_hfq(args.symbol, start="2014-01-01", end=args.end, adjust=adj)
    if df.empty:
        raise SystemExit(f"未能获取 {args.symbol} 的日线数据")
    res = backtest_series(df, variant=args.variant, start=args.start, end=args.end, cost=args.cost, is_a_stock=not is_index)
    stats = summarize_trades(res["trades"])
    print(
        f"[{args.symbol} | {args.variant} | {args.start}~{df['date'].iloc[-1]}] "
        f"N={stats['n_trades']} 胜率={(stats['win_rate'] or 0)*100:.1f}% "
        f"盈亏比={stats['plr'] or 0:.2f} PF={stats['profit_factor'] or 0:.2f} "
        f"单笔期望={(stats['expectancy'] or 0)*100:+.2f}% "
        f"策略年化={res['cagr']*100:+.2f}%(买持{res['bh_cagr']*100:+.2f}%) "
        f"最大回撤={res['mdd']*100:+.1f}%(买持{res['bh_mdd']*100:+.1f}%)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
