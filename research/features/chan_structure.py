"""日线缠论结构的固定写法：包含处理 → 分型 → 笔 → 中枢 → 三买 / 三卖位置。

算法登记在 docs/preregistration_holding_situation.md。逐根 K 线向前推进，每一天的输出只用到当天及以前的数据；
已确认的笔和已形成的中枢之后不再改动。
"""

from __future__ import annotations

import numpy as np

TOP, BOTTOM = 1, -1


def chan(high, low, b: int = 3) -> dict:
    """返回逐日数组和已确认的笔。

    zg / zd：当天最近一个中枢的上沿 / 下沿（没有中枢为 nan）；direction：最近一笔已确认的笔的方向（1 上，-1 下，0 无）；
    buy3 / sell3：当天确认出三买 / 三卖位置；strokes：(方向, 低点, 高点, 起点日序号, 终点日序号, 确认日序号)；
    pending：最后一个端点（还没有被反向分型确认），(类型, 价格, 日序号) 或 None。
    """
    n = len(high)
    zg_out, zd_out = np.full(n, np.nan), np.full(n, np.nan)
    direction = np.zeros(n, dtype=np.int8)
    buy3, sell3 = np.zeros(n, dtype=bool), np.zeros(n, dtype=bool)
    merged: list[list] = []  # [高, 低, 高点日序号, 低点日序号]
    ends: list[tuple] = []  # (类型, 合并后序号, 价格, 日序号)
    strokes: list[tuple] = []
    zg = zd = np.nan
    active, floor = False, 0

    def on_stroke(t: int) -> None:
        nonlocal zg, zd, active, floor
        i = len(strokes) - 1
        s = strokes[i]
        if active:
            p = strokes[i - 1]
            if p[0] == 1 and p[2] > zg and s[0] == -1 and s[1] > zg:
                buy3[t], active, floor = True, False, i
            elif p[0] == -1 and p[1] < zd and s[0] == 1 and s[2] < zd:
                sell3[t], active, floor = True, False, i
        if not active and i - 2 >= floor:
            top = min(x[2] for x in strokes[i - 2:])
            bottom = max(x[1] for x in strokes[i - 2:])
            if top > bottom:
                zg, zd, active = top, bottom, True

    def on_fractal(kind: int, k: int, price: float, day: int, t: int) -> None:
        if not ends:
            ends.append((kind, k, price, day))
            return
        last = ends[-1]
        if kind == last[0]:
            if (price - last[2]) * kind > 0:
                ends[-1] = (kind, k, price, day)
            return
        if k - last[1] < b + 1 or (price - last[2]) * kind <= 0:
            return
        ends.append((kind, k, price, day))
        if len(ends) >= 3:
            a, e = ends[-3], ends[-2]
            strokes.append((e[0], min(a[2], e[2]), max(a[2], e[2]), a[3], e[3], t))
            on_stroke(t)

    for t in range(n):
        h, lo = float(high[t]), float(low[t])
        m = merged[-1] if merged else None
        if m is not None and ((h <= m[0] and lo >= m[1]) or (h >= m[0] and lo <= m[1])):
            pick = max if len(merged) < 2 or m[0] > merged[-2][0] else min
            nh, nl = pick(h, m[0]), pick(lo, m[1])
            merged[-1] = [nh, nl, t if nh != m[0] else m[2], t if nl != m[1] else m[3]]
        else:
            merged.append([h, lo, t, t])
            if len(merged) >= 3:
                x, y, z = merged[-3], merged[-2], merged[-1]
                k = len(merged) - 2
                if y[0] > x[0] and y[0] > z[0] and y[1] > x[1] and y[1] > z[1]:
                    on_fractal(TOP, k, y[0], y[2], t)
                elif y[0] < x[0] and y[0] < z[0] and y[1] < x[1] and y[1] < z[1]:
                    on_fractal(BOTTOM, k, y[1], y[3], t)
        zg_out[t], zd_out[t] = zg, zd
        direction[t] = strokes[-1][0] if strokes else 0
    pending = (ends[-1][0], ends[-1][2], ends[-1][3]) if ends else None
    return {"zg": zg_out, "zd": zd_out, "direction": direction, "buy3": buy3, "sell3": sell3,
            "strokes": strokes, "pending": pending}
