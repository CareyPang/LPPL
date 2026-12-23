"""S-R4：S_v2 排序不变，分数不低于调参段前 5 名分数的 80% 分位才出，可以不出。"""

import time

from research.shortlab.slab import final, gate, pool, score

t0 = time.time()
t = score(pool(False))
final("S_r4_thr80", t, gate(t, 0.8), note="S-R4：S_v2 + 分数≥调参段前5名分数80%分位才出", t0=t0)
