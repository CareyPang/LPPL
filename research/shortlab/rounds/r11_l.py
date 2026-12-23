"""L-R11：R7 名单，卖点改成 c（收盘跌破买入日最低价次日开盘卖，否则第 5 天收盘卖）。卖法定义见 lx.exits。"""

import pandas as pd

from research.shortlab.lab import DATA, data
from research.shortlab.rounds.lx import exits, final_exit, thr_pick

t = pd.read_parquet(DATA / "lab_L_bh.parquet").merge(exits(data()), on=["date", "code"])
final_exit(
    "L_r11_exit_c",
    t,
    thr_pick(0.7, 3),
    "xc",
    "L-R11：R7 名单，卖点改成 c（收盘跌破买入日最低价次日开盘卖，否则第 5 天收盘卖）",
)
