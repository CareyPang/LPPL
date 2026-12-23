"""L-R9：名单规则同 R7（分数 ≥ 调参段 70% 分位、每天最多 3 只），特征换成 R1 + R4 + 股性 + 晋级环境 + 池内名次。"""

from research.shortlab.rounds.lx import (
    E_COLS,
    H_COLS,
    K_COLS,
    R4_COLS,
    XC,
    final_list,
    fit,
    pool,
    thr_pick,
)

pool()
t = fit(X=XC(H_COLS, E_COLS, K_COLS, R4_COLS))
final_list(
    "L_r9_allfeat_thr70_top3",
    t,
    thr_pick(0.7, 3),
    "L-R9：R7 的名单规则，特征换成 R1 + 48 个（R4 + 股性 + 晋级环境 + 池内名次）",
)
