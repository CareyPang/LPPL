"""S-R6：S-R4 的模型不变，只在“最近一次涨停在 5 个交易日以内，或当天触板”的票里排名，再过 80% 分数门槛。"""

import time

from research.shortlab.slab import final, gate, pool, refilter, score

t0 = time.time()
t = score(pool(False), keep=400, cols=("lastlim",))
t = refilter(t, lambda t: (t.lastlim <= 5) | t.touch)
final(
    "S_r6_recent", t, gate(t, 0.8), note="S-R6：S-R4 + 只在近5日涨停过或当天触板的票里排名", t0=t0
)
