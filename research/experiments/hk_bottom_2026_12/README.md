# 港股底部：恒生科技反 LPPL 回放与七项综合指标（2026-12，描述统计）

没有事先登记，全部属于描述统计，不能进页面、不能当提醒。正式检验要先写登记文件。

## 复现

```bash
python research/experiments/hk_bottom_2026_12/fetch_idx.py     # 腾讯日线 -> /tmp/idx.pkl（可用 IDX_PKL 改路径）
python research/experiments/hk_bottom_2026_12/hstech_neg.py    # 滚动窗口负泡沫扫描（30–490 日 35 个窗口，约 10 分钟）
python research/experiments/hk_bottom_2026_12/anchored.py      # 从高点起算的逐周回放 -> anchored.parquet
python research/experiments/hk_bottom_2026_12/ana.py           # 读上面两份结果，三次低点命中 / 误报
python research/experiments/hk_bottom_2026_12/ana2.py
python research/experiments/hk_bottom_2026_12/bot.py           # 大底定义、5% 底部区间天数、跌幅 / 年线偏离之后 120 日
python research/experiments/hk_bottom_2026_12/comp.py          # 七项综合（深度、VHSI、背离、放量、余震、止跌）
```

- `fetch_idx.py` 取到的科创50ETF 只从 2024-04 起（原始 pickle 从 2020-11 起），这些脚本没有用到它；其余 5 条与原始数据逐日一致。
- `scan_恒生科技.parquet`（1.3 MB）没有入库，跑 `hstech_neg.py` 重新生成。
- 脚本是一次性分析时写的，没有测试，没有整理过格式。

## 结论（数字见 docs/handoff_2026_12_14.md）

- 反 LPPL 在恒生科技上不能预测见底时间：三次低点一次日期对但价格差 30%–39%，一次只提前 4 天，一次漏报；另有三段误报。
- 恒生指数上只有“深度”（距两年高点 −40% 或低于 250 日线 20%）单独有区分度；其余六项单独看与全样本无差别，组合没有增量。
- 同样的条件在恒生科技上全部失效（深度满足后 120 日上涨比例 28%，全样本 40%）。
