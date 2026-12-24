"""断板反包两版（D 低位吸筹、H 辨识度）日线回放。规则见 REGISTRY.md。

信号日只到 2024-12-31。输入（环境变量 SHORTLAB_DATA 目录下）：
  ohlc.parquet  全市场日线（release breadth-history-v1 的 daily 合并）
  turn/<code>.csv  腾讯日线的换手率和成交额（date, turn, amt_wan），流通市值 = 成交额 ÷ 换手率
输出 sig.parquet：每个信号一行，kind = Draw（D 的原始池）/ H / Hc（H 的对照）。
"""

import json
import os
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(os.environ.get("SHORTLAB_DATA", "."))

END = "2024-12-31"
COST = 0.003
HOLD = 5
P = dict(pos=0.6, box=0.4, wash=0.04, body=0.03, nl=3, win=3, stop="close", minpx=5)
# 单因素轮次用：SHORTLAB_P='{"win": 5}' 覆盖默认值，SHORTLAB_OUT 另存结果
P.update(json.loads(os.environ.get("SHORTLAB_P", "{}")))
OUT = os.environ.get("SHORTLAB_OUT", "sig.parquet")


def roll(a, n, f):
    return getattr(pd.Series(a).rolling(n, min_periods=n), f)().to_numpy()


def prev(a, k=1):
    return pd.Series(a).shift(k).to_numpy()


NEXT: dict[str, str] = {}


FEAT = "n code o h lo c pc amt st turn cap ao ah al ac lim isdn olim pct streak nl250 pos box gap vol1 trace nl20 mem60 dates".split()


def feat(g):
    """一只股票的全部日线特征（g 要带 turn、amt_wan 两列）。回放和每日名单共用。"""
    n = len(g)
    if n < 300:
        return None
    code = g.code.iloc[0]
    o, h, lo, c, pc, amt = (
        g[k].to_numpy(float) for k in ["open", "high", "low", "close", "preclose", "amount"]
    )
    st = g.isST.to_numpy() == 1
    turn = g.turn.to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        cap = np.where(turn > 0, g.amt_wan.to_numpy(float) * 1e4 / (turn / 100), np.nan) / 1e8
    f = np.cumprod(c / pc) / c  # 复权系数
    ao, ah, al, ac = o * f, h * f, lo * f, c * f
    up = np.round(pc * 1.1 + 1e-6, 2)
    dn = np.round(pc * 0.9 + 1e-6, 2)
    lim = (c >= up - 1e-6) & ~st
    isdn = c <= dn + 1e-6
    olim = o >= up - 1e-6
    pct = c / pc - 1
    streak = np.zeros(n, int)
    for i in range(n):
        streak[i] = (streak[i - 1] + 1 if i else 1) if lim[i] else 0
    limf = lim.astype(float)
    # 截至前一日的滚动量
    hi250, lo250 = prev(roll(ah, 250, "max")), prev(roll(al, 250, "min"))
    hi40, lo40 = prev(roll(ah, 40, "max")), prev(roll(al, 40, "min"))
    nl250 = prev(roll(limf, 250, "sum"))
    pos = (prev(ac) - lo250) / (hi250 - lo250)
    box = hi40 / lo40 - 1
    gap = ao > prev(ah)
    vol1 = amt >= 0.01 * cap * 1e8
    # H 用
    amt60 = prev(roll(amt, 60, "mean"))
    burst = (amt >= 3 * amt60) | (turn >= 20)
    move = lim | ((pct >= 0.07) & (ac >= roll(ac, 60, "max") - 1e-12))
    trace = roll((burst & move).astype(float), 20, "sum") > 0
    nl20 = roll(limf, 20, "sum")
    # 大跌后 3 日内再涨停：事件记在涨停日
    reb = lim & ((prev(pct, 1) <= -0.05) | (prev(pct, 2) <= -0.05) | (prev(pct, 3) <= -0.05))
    mem60 = roll(reb.astype(float), 60, "sum") > 0
    dates = g.date.to_numpy()
    v = locals()
    return {k: v[k] for k in FEAT}


def one(g):
    code = g.code.iloc[0]
    fp = DATA / "turn" / f"{code}.csv"
    if not fp.exists():
        return None
    t = pd.read_csv(fp, dtype={"date": str})
    g = g.merge(t[["date", "turn", "amt_wan"]], on="date", how="left")
    v = feat(g)
    if v is None:
        return None
    n, o, c, cap, ao, al, ac = (v[k] for k in ("n", "o", "c", "cap", "ao", "al", "ac"))
    st, lim, isdn, olim, streak = (v[k] for k in ("st", "lim", "isdn", "olim", "streak"))
    nl250, pos, box, gap, vol1 = (v[k] for k in ("nl250", "pos", "box", "gap", "vol1"))
    trace, nl20, mem60, dates = (v[k] for k in ("trace", "nl20", "mem60", "dates"))
    out = []

    def trade(T, stop):
        e = T + 1
        if dates[T] not in NEXT:  # 开发段最后一个交易日，次日在留存段
            return None
        if e >= n or dates[e] != NEXT[dates[T]]:  # 次日停牌，买不到，算没中
            return dict(nlim=False, buy=False, bh=False, net=np.nan, stopped=False, days=np.nan)
        r = dict(
            nlim=bool(lim[e]),
            buy=not olim[e],
            bh=bool(lim[e] and not olim[e]),
            net=np.nan,
            stopped=False,
            days=np.nan,
        )
        if olim[e]:
            return r
        last = e + HOLD - 1
        for k in range(e, last + 1):
            if k >= n:
                return r
            if k == last:
                r["net"], r["days"] = ac[k] / ao[e] - 1 - COST, HOLD
            elif P["stop"] == "close" and ac[k] < stop:
                if k + 1 >= n:
                    return r
                r["net"], r["stopped"], r["days"] = ao[k + 1] / ao[e] - 1 - COST, True, k + 2 - e
                break
        return r

    for T in range(260, n):
        if dates[T] > END or dates[T] < "2015-06-01" or st[T] or lim[T] or isdn[T]:
            continue
        if not (20 <= cap[T] <= 150):  # 缺失自动不入选
            continue
        # 最近 win 日内最后一个涨停日
        L = next((T - k for k in range(1, P["win"] + 1) if lim[T - k]), None)
        if L is None:
            continue
        base = dict(date=dates[T], code=code, cap=cap[T], close=c[T], streak=streak[L], gapT=T - L)
        # ---- H 及对照 ----
        if vol1[L]:
            tr = trade(T, al[L])
            if tr:
                out.append(
                    {
                        **base,
                        "kind": "H" if (trace[T] and nl20[T] >= P["nl"] and mem60[T]) else "Hc",
                        "nl20": nl20[T],
                        "trace": bool(trace[T]),
                        "mem": bool(mem60[T]),
                        **tr,
                    }
                )
        # ---- D ----
        if L != T - 2 or c[T] < P["minpx"]:
            continue
        s = streak[L]
        A, B = L - s + 1, L + 1
        if s > 2 or not gap[A] or not vol1[A]:
            continue
        d = dict(
            pos=pos[A],
            box=box[A],
            nl250=nl250[A],
            wash=c[B] / o[B] - 1,
            body=abs(c[T] / o[T] - 1),
            hold_low=min(al[B], al[T]) >= al[A],
        )
        tr = trade(T, al[A])
        if tr:
            out.append({**base, "kind": "Draw", **d, **tr})
    return out


if __name__ == "__main__":
    o = pd.read_parquet(DATA / "ohlc.parquet")
    o = o[(o.tradestatus == 1) & (o.date <= END) & o.code.str.match(r"sh\.60|sz\.00")]
    # 只读到 END：卖出日落在留存段的信号没有收益
    cal = sorted(o.date.unique())
    nxt = dict(zip(cal[:-1], cal[1:], strict=True))
    gs = [g.reset_index(drop=True) for _, g in o.sort_values("date").groupby("code")]
    print(len(gs), "stocks")
    with Pool(6, initializer=NEXT.update, initargs=(nxt,)) as pool:
        res = pool.map(one, gs, chunksize=20)
    print("有换手率数据", sum(r is not None for r in res))
    df = pd.DataFrame([x for r in res if r for x in r])
    df.to_parquet(DATA / OUT)
    print(df.kind.value_counts())
