"""L-R7：分数还是 L_bh，名单改成“每天最多 3 只，分数不低于调参段前 5 名分数的 70% 分位才进”。"""

import pandas as pd

from research.shortlab.lab import DATA
from research.shortlab.rounds.lx import final_list, thr_pick

t = pd.read_parquet(DATA / "lab_L_bh.parquet")
final_list(
    "L_r7_thr70_top3", t, thr_pick(0.7, 3), "L-R7：L_bh 分数 ≥ 调参段 70% 分位才出，每天最多 3 只"
)
