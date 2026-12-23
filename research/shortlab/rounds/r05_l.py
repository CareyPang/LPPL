"""L-R5：名单 = L_bh 每天前 5 只不变，买入规则加“次日开盘不低于信号日收盘 −3% 才买”。

开盘涨幅（gap）是次日 9:25 的数据，只用来决定买不买，不进特征和排序。
"""

import pandas as pd

from research.shortlab.lab import DATA, data
from research.shortlab.rounds.lx import final_buyrule

r = data()
t = pd.read_parquet(DATA / "lab_L_bh.parquet")
t = t.merge(r.loc[r.lim, ["date", "code", "gap"]], on=["date", "code"])
final_buyrule(
    "L_r5_gap-3",
    t,
    lambda g: g.gap >= -0.03,
    "L-R5：L_bh 名单不变，次日低开超过 3% 不买（每买入一只的口径）",
)
