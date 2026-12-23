"""S-R3：候选池缩小到有资金痕迹的子池（近 10 日涨停过，或当天触板），池内训练和排序。"""

import time

from research.shortlab.slab import final, pool, score

t0 = time.time()
t = score(pool(False, lambda p: (p.limcnt10 > 0) | p.touch))
final("S_r3_sub", t, note="S-R3：子池=近10日涨停过或当天触板，池内训练排序", t0=t0)
