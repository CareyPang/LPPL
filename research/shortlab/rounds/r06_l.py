"""L-R6：名单 = L_bh 每天前 5 只不变，买入规则改成“次日开盘涨幅 2%–6% 才买”。

区间只在调参段选（规则见 REGISTRY.md）。开盘涨幅是次日 9:25 的数据，只决定买不买。
"""

import pandas as pd

from research.shortlab.lab import DATA, data
from research.shortlab.rounds.lx import final_buyrule

r = data()
t = pd.read_parquet(DATA / "lab_L_bh.parquet")
t = t.merge(r.loc[r.lim, ["date", "code", "gap"]], on=["date", "code"])
final_buyrule(
    "L_r6_gap2-6",
    t,
    lambda g: (g.gap >= 0.02) & (g.gap < 0.06),
    "L-R6：L_bh 名单不变，次日开盘涨幅 2%–6% 才买（每买入一只的口径）",
)
