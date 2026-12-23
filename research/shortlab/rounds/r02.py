from research.shortlab.lab import run

run("S_v2", pool="S", label="nlim", sub=600000, note="基线：标签=次日涨停")
run("S_bh", pool="S", label="bh", sub=600000, note="R1：标签=买得到且涨停")
run("S_win", pool="S", label="win", sub=600000, note="R2a：标签=扣成本为正")
run("S_ret", pool="S", label="net", model="reg", sub=600000, note="R2b：回归扣成本收益")
