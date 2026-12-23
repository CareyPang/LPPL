"""S 续跑前核对基线：和 r02.py 里的 S_v2 完全相同的参数。"""

from research.shortlab.lab import run

run("S_v2", pool="S", label="nlim", sub=600000, note="S 续跑：重跑基线核对")
