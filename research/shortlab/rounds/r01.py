from research.shortlab.lab import run

run("L_v2", label="nlim", note="基线：标签=次日涨停")
run("L_bh", label="bh", note="R1：标签=买得到且涨停")
run("L_win", label="win", note="R2a：标签=买得到且开盘买第三天收盘卖扣成本为正")
run("L_ret", label="net", model="reg", note="R2b：回归扣成本收益")
run("L_bh_noow", label="bh", pre=lambda p: ~p.oneword, note="R1b：信号日一字板剔除")
