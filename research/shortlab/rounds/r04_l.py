"""L-R4：R1 + 封板质量的日线近似 + 行业内 / 全市场连板高度名次（14 个特征）。"""

from research.shortlab.rounds.lx import X4, final, fit

final("L_r4_feat", fit(X=X4), "L-R4：R1 + 封板质量日线近似 + 行业内高度名次（14 个特征）")
