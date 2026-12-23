"""S-R5：S-R4 不变，模型换成 5 个随机种子（各自抽 60 万训练样本）取平均。"""

import time

from research.shortlab.slab import final, gate, pool, score

t0 = time.time()
t = score(pool(False), seeds=(0, 1, 2, 3, 4), keep=400, cols=("lastlim",))
final("S_r5_seeds5", t, gate(t, 0.8), note="S-R5：5 个种子取平均 + 80% 分数门槛", t0=t0)
