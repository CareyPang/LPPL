"""强势回调早修观察池（LeaderLab young 口径）与市场退潮硬停手门控。

直接复用 research/leaderlab/atr/screen.py 与 decisions.py 的核心日线漏斗：
1. 市场退潮门控（regime）：前一日全市场上涨家数占比 < 30%，或跌停 >= 20 且跌停 > 涨停 → 判「退潮」，次日禁开新仓；
2. 强势回调早修池（young）：
   - 沪深非 ST，至少 21 日连续有效行情；
   - 近 10 个交易日内曾同时满足：全市场成交额前 50 且 5/10/20 日涨幅至少一项前 15；
   - 进入活跃波段（站上 MA10、未过热、未弱势）后，见峰 1–8 个交易日内回撤 5%–15%；
   - 当日守住 MA20、未过热、成交额不高于峰日且位居全市场前 300；
   - 按当日成交额降序取最多 3 只，附 ATR10 止损参考与次日早盘 09:40 观察口径（strict5 / flat / broad）。

注：本模块仅使用截至信号日 T 收盘的日线数据（严格 PIT）；次日 09:40 分时确认需实盘盯盘或接入 5 分钟线，
不构成买入建议。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from research.eval import short_term_styles as styles
from research.leaderlab.atr.decisions import regime as leaderlab_regime
from research.leaderlab.atr.screen import ranks as cross_ranks


def market_regime_snapshot(bars: pd.DataFrame, asof: str) -> dict[str, Any]:
    """按 LeaderLab 口径计算 asof 当日收盘的全市场退潮门控状态（严格只用 <= asof）。"""
    days = sorted(d for d in bars["date"].unique() if d <= asof)
    if not days or days[-1] != asof:
        return {"asof": asof, "phase": "未知", "block_entry": False, "breadth": None, "up": 0, "down": 0}
    last_breadth = 0.5
    phase = "修复"
    breadth = 0.5
    sealed = 0
    limit_down = 0
    for d in days[-5:]:
        g = bars[(bars["date"] == d) & (bars["close"] > 0) & (bars["prev_close"] > 0) & (bars["volume"] > 0)]
        g = g[~g["name"].fillna("").str.upper().str.contains("ST|退")]
        if g.empty:
            continue
        c = g["close"].to_numpy(float)
        p = g["prev_close"].to_numpy(float)
        breadth = float((c > p).mean())
        sealed = 0
        limit_down = 0
        for code, ci, pi in zip(g["code"].to_numpy(str), c, p, strict=True):
            up_px, dn_px = styles.limit_prices(pi, styles.limit_pct(f"x.{code}", d))
            if ci >= up_px - 0.001:
                sealed += 1
            elif ci <= dn_px + 0.001:
                limit_down += 1
        phase = leaderlab_regime(breadth, sealed, limit_down, last_breadth)
        last_breadth = breadth
    block = phase == "退潮"
    reason = ""
    if block:
        parts = []
        if breadth < 0.30:
            parts.append(f"上涨占比 {breadth * 100:.1f}% < 30%")
        if limit_down >= 20 and limit_down > sealed:
            parts.append(f"跌停 {limit_down} 家 ≥ 20 且多于涨停 {sealed} 家")
        reason = "；".join(parts) or "触发退潮硬停手"
    return {
        "asof": asof,
        "phase": phase,
        "block_entry": block,
        "reason": reason,
        "breadth": round(breadth, 4),
        "sealed": int(sealed),
        "limit_down": int(limit_down),
    }


def _fast_code(code: str) -> bool:
    return code.startswith(("30", "68"))


def screen_leaderlab_young(
    bars: pd.DataFrame,
    asof: str,
    max_picks: int = 3,
    history_days: int = 80,
) -> dict[str, Any]:
    """在截至 asof 的全市场日线 DataFrame 上精确运行 LeaderLab `young` 早修漏斗。"""
    days = sorted(d for d in bars["date"].unique() if d <= asof)
    if len(days) < 25 or days[-1] != asof:
        return {
            "asof": asof,
            "regime": market_regime_snapshot(bars, asof),
            "counts": {},
            "picks": [],
            "note": "有效交易日不足 25 天，暂不出早修池。",
        }
    window_days = days[-history_days:]
    sub = bars[bars["date"].isin(window_days)].copy()
    sub["code"] = sub["code"].astype(str).str[-6:]
    codes = sorted(sub["code"].unique())
    c_idx = {c: i for i, c in enumerate(codes)}
    d_idx = {d: i for i, d in enumerate(window_days)}
    T_len, N = len(window_days), len(codes)

    C = np.zeros((T_len, N), dtype=float)
    OP = np.zeros((T_len, N), dtype=float)
    H = np.zeros((T_len, N), dtype=float)
    L = np.zeros((T_len, N), dtype=float)
    P = np.zeros((T_len, N), dtype=float)
    A = np.zeros((T_len, N), dtype=float)
    V = np.zeros((T_len, N), dtype=float)
    ST = np.zeros((T_len, N), dtype=np.int8)
    names: dict[str, str] = {}

    di = sub["date"].map(d_idx).to_numpy()
    ci = sub["code"].map(c_idx).to_numpy()
    C[di, ci] = sub["close"].to_numpy(float)
    OP[di, ci] = sub["open"].to_numpy(float)
    H[di, ci] = sub["high"].to_numpy(float)
    L[di, ci] = sub["low"].to_numpy(float)
    P[di, ci] = sub["prev_close"].to_numpy(float)
    A[di, ci] = sub["amount"].to_numpy(float)
    V[di, ci] = sub["volume"].to_numpy(float)
    if "name" in sub.columns:
        st_flag = sub["name"].fillna("").str.upper().str.contains("ST|退").to_numpy(dtype=np.int8)
        ST[di, ci] = st_flag
        latest_names = sub[sub["date"] == asof][["code", "name"]].dropna()
        names = dict(zip(latest_names["code"], latest_names["name"], strict=True))
    elif "isST" in sub.columns:
        ST[di, ci] = (sub["isST"].to_numpy(float) == 1).astype(np.int8)

    fast = np.array([_fast_code(c) for c in codes], dtype=bool)
    ph = np.zeros((21, N), dtype=float)
    seen = np.full(N, -100, dtype=np.int32)
    start = np.full(N, -1, dtype=np.int32)
    peak = np.zeros(N, dtype=float)
    peak_t = np.full(N, -1, dtype=np.int32)
    pamt = np.zeros(N, dtype=float)
    shrunk = np.ones(N, dtype=float) * 1e8
    bad = np.zeros(N, dtype=bool)
    wasbelow = np.zeros(N, dtype=bool)
    maxdrop = np.zeros(N, dtype=float)
    under5 = np.zeros(N, dtype=bool)

    counts: dict[str, int] = {}
    selected: list[int] = []
    final_draw = np.zeros(N, dtype=float)
    final_d = np.zeros(N, dtype=int)
    final_ma5 = np.zeros(N, dtype=float)
    final_ma20 = np.zeros(N, dtype=float)

    for t in range(T_len):
        c, p, a, v = C[t], P[t], A[t], V[t]
        valid = (p > 0) & (c > 0) & (a > 0) & (v > 0)
        ok = valid & (ST[t] == 0)
        ratio = np.divide(c, p, out=np.ones(N), where=valid)
        if t:
            link = np.divide(p, C[t - 1], out=np.ones(N), where=valid & (C[t - 1] > 0))
            ph[:-1] = ph[1:] * link
            peak *= link
        ph[-1] = c
        if t < 20:
            continue
        no_gaps = (ph > 0)[::-1].cumprod(axis=0).astype(bool)
        complete = ok & no_gaps[20]

        def gain(j, c=c, ok=ok, no_gaps=no_gaps):
            return np.round(
                100.0 * (np.divide(c, ph[-1 - j], out=np.ones(N), where=ok & no_gaps[j]) - 1.0),
                8,
            )

        r5, r10, r20 = (cross_ranks(gain(j), ok & no_gaps[j]) for j in (5, 10, 20))
        r3 = gain(3)
        ra = cross_ranks(a, ok)
        top = (ra <= 50) & (np.minimum.reduce([r5, r10, r20]) <= 15)
        seen = np.where(top, t, seen)
        ma5, ma10, ma20 = (ph[-j:].mean(0) for j in (5, 10, 20))
        price_ok = c > ma10 + 1e-7
        below = c < ma20 - 1e-7
        after = start >= 0
        d = t - peak_t
        draw = 1.0 - np.divide(c, peak, out=np.ones(N), where=peak > 0)
        meanamt = A[t - 5 : t].mean(0)
        weak = ((draw >= 0.15 - 1e-9) & after) | (below & (a >= meanamt * 1.30))
        upper = H[t] - np.maximum(c, OP[t])
        bar_rng = H[t] - L[t]
        wick = (
            (bar_rng > 0)
            & (upper >= 0.45 * bar_rng - 1e-7)
            & (a >= 1.5 * meanamt)
            & (c >= ph[-20:].max(0) * 0.9)
            & (ratio <= 1.03 + 1e-9)
        )
        hot = wick | (r3 >= np.where(fast, 38.0, 25.0))
        first = (t - seen < 10) & price_ok
        turn = under5 & (c > ma5 + 1e-7) & (c > OP[t])
        rest = after & (d >= 3) & (d <= 9) & (maxdrop < 0.15 - 1e-9) & ~bad & (shrunk < 0.65 - 1e-10)
        reset = rest & turn & (r20 <= 30)
        phase = np.select([~complete, weak, hot, reset, first], [0, 4, 3, 2, 1], default=0)
        good = (phase == 1) | (phase == 2)
        young = (
            after
            & (d >= 1)
            & (d <= 8)
            & (draw >= 0.05 - 1e-9)
            & ~below
            & (a <= pamt)
            & complete
            & ~weak
            & ~hot
        )
        selectable = complete & (ra <= 300)

        if t == T_len - 1:
            counts = {
                "complete": int(complete.sum()),
                "active_wave": int((complete & after).sum()),
                "young_raw": int(young.sum()),
                "young_liquid": int((young & selectable).sum()),
            }
            cand_idx = np.flatnonzero(young & selectable)
            selected = sorted(map(int, cand_idx), key=lambda k: (-a[k], codes[k]))[:max_picks]
            final_draw = draw.copy()
            final_d = d.copy()
            final_ma5 = ma5.copy()
            final_ma20 = ma20.copy()

        # 更新波段状态（严格在 t 末尾推进到 t+1）
        newseg = good & ~after
        start[newseg] = t
        update_peak = newseg | (after & (c >= peak - 1e-7))
        peak[update_peak] = c[update_peak]
        peak_t[update_peak] = t
        pamt[update_peak] = a[update_peak]
        maxdrop[update_peak] = 0.0
        shrunk[update_peak] = 1e8
        bad[update_peak] = False

        cont = after & ~update_peak & ~weak & complete
        maxdrop[cont] = np.maximum(maxdrop[cont], draw[cont])
        shrunk[cont] = np.minimum(
            shrunk[cont],
            np.divide(a[cont], pamt[cont], out=np.ones(cont.sum()), where=pamt[cont] > 0),
        )
        bad[cont] = bad[cont] | (below[cont] & wasbelow[cont])

        stop = weak | ~complete
        start[stop] = -1
        peak[stop] = 0.0
        peak_t[stop] = -1
        pamt[stop] = 0.0
        maxdrop[stop] = 0.0
        shrunk[stop] = 1e8
        bad[stop] = False
        seen[stop] = -100
        wasbelow = below
        under5 = c <= ma5 + 1e-7

    # 计算入选股的 ATR10 止损锚与高波动回撤风险标记（零幸存者实证 ATR/收盘 >= 6.5% 尾部回撤显著）
    raw_candidates: list[dict[str, Any]] = []
    t_last = T_len - 1
    for k in selected:
        trs = []
        for u in range(max(1, t_last - 9), t_last + 1):
            if H[u, k] > 0 and L[u, k] > 0 and P[u, k] > 0:
                trs.append(max(H[u, k] - L[u, k], abs(H[u, k] - P[u, k]), abs(L[u, k] - P[u, k])))
        atr10 = float(np.mean(trs)) if trs else None
        close_px = float(C[t_last, k])
        pre_px = float(P[t_last, k])
        pct_chg = (close_px / pre_px - 1.0) * 100.0 if pre_px > 0 else None
        stop_atr = round(close_px - 0.8 * atr10, 2) if atr10 else None
        atr_pct = (atr10 / close_px) if (atr10 and close_px > 0) else None
        high_vol_trap = bool(atr_pct is not None and atr_pct >= 0.065)
        raw_candidates.append(
            {
                "code": codes[k],
                "name": names.get(codes[k], codes[k]),
                "close": round(close_px, 2),
                "pct": round(pct_chg, 2) if pct_chg is not None else None,
                "amount": float(A[t_last, k]),
                "peak_date": window_days[int(peak_t[k])] if peak_t[k] >= 0 else None,
                "days_from_peak": int(final_d[k]),
                "drawdown_pct": round(float(final_draw[k]) * 100.0, 2),
                "vol_vs_peak": round(float(A[t_last, k] / pamt[k]), 2) if pamt[k] > 0 else None,
                "ma5": round(float(final_ma5[k]), 2),
                "ma20": round(float(final_ma20[k]), 2),
                "atr10": round(atr10, 3) if atr10 is not None else None,
                "atr_pct": round(atr_pct * 100.0, 2) if atr_pct is not None else None,
                "high_vol_trap": high_vol_trap,
                "stop_ref_atr": stop_atr,
            }
        )
    picks = sorted(raw_candidates, key=lambda r: (1 if r["high_vol_trap"] else 0, -r["amount"], r["code"]))

    reg = market_regime_snapshot(bars, asof)
    return {
        "asof": asof,
        "regime": reg,
        "counts": counts,
        "picks": picks,
        "entry_rule": "严禁 09:25 竞价直买！须等次日 09:30–09:40 两根 5 分钟确认：低开/平开探低（-4.5%~+1.5%），两根 5 分钟低点抬高且双双站回昨收与分时均价 VWAP，同业无跌停、守住动态 MA5；跌破首根低点或 0.8×ATR10 止损。",
        "note": "5,311 股零幸存者十年回测证伪“09:25 低开无分时确认直买”（Train/Val/Holdout PF 0.80/0.73/0.96 均负期望，原 5m 策略 97.8% 候选在 09:40 被过滤）；退潮日禁开新仓，非买入建议。",
    }
