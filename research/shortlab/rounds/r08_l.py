"""L-R8：R7 的名单（L_bh 分数 ≥ 70% 分位、每天最多 3 只）+ R6 的买入规则（次日开盘涨幅 2%–6% 才买）。"""

import pandas as pd

from research.shortlab.lab import DATA, data
from research.shortlab.rounds.lx import final_list, thr_pick

r = data()
t = pd.read_parquet(DATA / "lab_L_bh.parquet")
t = t.merge(r.loc[r.lim, ["date", "code", "gap"]], on=["date", "code"])
final_list(
    "L_r8_thr70_top3_gap2-6", t, thr_pick(0.7, 3),
    "L-R8：R7 名单 + 次日开盘涨幅 2%–6% 才买（每买入一只的口径）",
    rule=lambda g: (g.gap >= 0.02) & (g.gap < 0.06),
)  # fmt: skip
