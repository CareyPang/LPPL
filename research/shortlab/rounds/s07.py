"""S-R7：S-R4 的特征从 X1 换成 slab.X2（加波动、K 线形状、截面名次、个股历史四组），其余不变。"""

import time

from research.shortlab.slab import X2, final, gate, pool, score

t0 = time.time()
t = score(pool(False), X=X2)
final("S_r7_x2", t, gate(t, 0.8), note="S-R7：S-R4 + 四组日线特征（X2）", t0=t0)
