"""L-R10：R7 名单，卖点改成 b（没涨停次日开盘卖，涨停拿到第一个不涨停日的次日开盘，最多 5 天）。卖法定义见 lx.exits。"""

import pandas as pd

from research.shortlab.lab import DATA
from research.shortlab.rounds.lx import exits, final_exit, thr_pick

# 卖出价从整张 dev.parquet 取（到 2024-12-31 为止）；lab.data() 去掉了最后一个信号日的行
t = pd.read_parquet(DATA / "lab_L_bh.parquet").merge(
    exits(pd.read_parquet(DATA / "dev.parquet")), on=["date", "code"]
)
final_exit(
    "L_r10_exit_b",
    t,
    thr_pick(0.7, 3),
    "xb",
    "L-R10：R7 名单，卖点改成 b（没涨停次日开盘卖，涨停拿到第一个不涨停日的次日开盘，最多 5 天）",
)
