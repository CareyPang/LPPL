# 短线候选迭代台（shortlab）

只做研究记录，不进页面，不是买入建议。四份名单分开迭代、分开登记：

| 代号 | 名单 | 状态 |
|---|---|---|
| L | 连板候选（当天涨停的股票里选） | 迭代中 |
| S | 首板候选（当天没涨停的股票里选） | 迭代中 |
| D | 断板反包·低位吸筹版（陈学长总结图） | 等历史流通市值 |
| H | 断板反包·辨识度版（爆量 + 异动 + 资金记忆，不要求龙头） | 等历史流通市值 |

## 规则（每一轮都要守）

1. 主指标 **BH**：名单里“次日开盘买得到（不是一字涨停开盘）并且当天收盘涨停”的比例。同时报告开盘买、第三天收盘卖扣 0.3% 的平均收益和胜率。
2. 数据分三段：调参段 2017–2022；验证段 2023–2024；留存段 2025–2026。`build.py` 默认不写出留存段。门槛、分位数、参数只能在调参段定。
3. 先在 `REGISTRY.md` 写假设和要改的那一件事，再跑。一轮只改一件事。
4. 每跑一次 `lab.run` 就往 `registry.jsonl` 追加一行，等于看了一次验证段。不删行；作废的写 `invalid` 原因。
5. 通过标准：验证段 BH 比该名单基线高 3 个百分点以上，2023、2024 两年都高于基线，收益不比基线差。看验证段的次数越多越不可信，最终以留存段一次检验和上线后的逐日留存为准。
6. 特征只能用信号日及以前的数据。`N_` 开头的列是次日的，只能用于事后归因。训练样本的标签日必须早于检验年的第一天（代码里有断言）。
7. 留存段只在某个版本登记“冻结”后跑一次，结果不再用于调参。

## 怎么跑

```bash
gh release download breadth-history-v1 -p '*.tar.zst' -D /tmp/bh && tar --zstd -xf /tmp/bh/*.tar.zst -C /tmp/bh
python -m research.shortlab.build --daily <解压出的 daily 目录> --calendar <calendar.csv> --out /tmp/shortlab
SHORTLAB_DATA=/tmp/shortlab python -m research.shortlab.rounds.r01
python -m research.shortlab.tab            # 汇总表；可加名字前缀筛选
```

模型训练会用满所有 CPU，两个进程同时跑会互相拖慢，一次只跑一个。

## 断板反包每日存档（dh_daily）

`python -m research.shortlab.dh_daily --previous <已发布目录> --out <输出目录>`，由 `.github/workflows/shortlab_dh_daily.yml` 每个交易日 15:40、18:25（北京时间）各跑一次，结果发布到 `stock-results` 分支的 `shortlab/`：

- `dh_<日期>.json`：当天收盘的 D、H 名单和每项条件是否符合。股价不作门槛，条件符合越多排越前。
- `dh_ledger.csv`：只在末尾追加的名单账本。
- `dh_min_<日期>.json`：最近 4 个名单日里出现过的股票当天的 1 分钟线；第一次没取到的由第二次运行补进 `dh_min_<日期>_fill.json`。

特征和回放共用 `broken.feat`。只做记录：分时买点没有回测，攒够 60 个交易日再登记假设、检验。ST 按当天名称判断，历史回放用的是当时的 ST 标记。
