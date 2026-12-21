# Stage 7 冻结 A/B 纸面实验

在仓库根目录使用 Python 3.11+、NumPy、pandas、requests。读取 Parquet 时另装 pyarrow。命令默认离线，不需要券商、GitHub 或行情 API 密钥。程序仅新建结果和同名 `.sha256`，已有结果拒绝覆盖。请把各次运行的输入和输出放到仓库外的独立目录。勿使用 `python -O` 关闭校验。

## 先验证有信号时确实会成交

以下命令中的 `DATA` 代表可写的新目录路径，使用前统一换成实际路径。合成数据只是确定性软件测试，交易日期和行情均为虚构。

```sh
python -m research.leaderlab.forward demo --root DATA
python -m research.leaderlab.forward screen --date 2025-02-13 --daily DATA/daily.csv --industry DATA/industries.csv --bars DATA --out DATA/screen.json
python -m research.leaderlab.forward replay --root DATA --calendar DATA/calendar.txt --out DATA/result.json
python -m unittest research.leaderlab.forward.test_forward research.leaderlab.forward.test_feed
```

该例有一只技术候选，最低触发价 13.50 元。次日两个账户各模拟买入 17,200 股，持仓受 T+1 限制，完结笔数仍为 0。演示刻意不提供真实盘口，预期出现缺证告警且 L1 曲线为空。单元测试另行覆盖退潮禁入、V1 缺失/负值、截断、哈希篡改、当日卖出受限与隔日退出。真实市场跑出空池时，应先逐层查看 `counts`、`regime`、`candidates`，再查 `state.observed.tests`、`events` 里的委托、拒单和成交。

## 四层判断

1. T 日收盘的技术池由 `market4.py`、`features5.py` 生成，`closing.py` 独立重算漏斗，若候选排序不一致就报错。沪深非风险警示股需连续 21 日完整价格。活跃段起点要求最近 10 个交易日有成交额前 50 且 5、10、20 日涨幅至少一项前 15 的记录，并站上 MA10，通过弱势与过热排除。峰后 1 至 8 日、按前峰收盘计算回撤 5% 至不足 15%、守住 MA20、未过热、成交额不超过峰日且排名前 300。按成交额降序取前三，同额按代码升序。
2. `decisions.regime` 在上一交易日上涨占比低于 30%，或跌停至少 20 且多于涨停时判退潮。退潮日仍保留技术名单，次日两组都禁止新开仓。A 组次日严格低开且缺口不超过 4.5%，首根下探，第二根低点抬高，09:35、09:40 均收在昨收和当时累计 VWAP 上方，同行有至少五只有效且无跌停，09:40 守住动态 MA5。最低触发价只表达价格限制。
3. B 组还需 V1。 `closebars.py` 与 `factors7.py` 按 T 及此前十日分时计算 HYBRID15。个股相对全市场五分钟超额至少 1.5% 且未封板，随后两根的同伴平均超额构成正向响应，反向以同伴脉冲后个股超额计算。正反向各至少三次、净领先严格为正，次日 09:35 至 09:40 同伴红盘率不降或同期平均收益高于市场。缺数据与负值分别记录。仅 B 需要 V1。
4. `strategy.py`、`engine4.py`、`engine5.py` 与 `config.json` 执行单槽、同波隔离、清仓后一整日冷却、1.5% 风险预算、30% 仓位上限、10 bp 单边滑点及费用。09:40 决策对应 09:45 成交代理，14:45 首次断板或趋势首阴按转弱退出、待确认减半、强承接持有，另有动态五日线判断，14:50 执行。遇 T+1 锁仓或不可成交则按账本规则延后。此处使用原始防线 `min(首根低点, 成交代理价 × 0.94)`。后续 B＋ATR 研究另行运行，不能混用两条止损线。

## 真实数据接口

- `--daily` 支持 CSV 或 Parquet，逐日逐股票一行，`date,code,p,o,h,l,c,v,a,st`，可选 `name`。日期 ISO 格式，六位代码字符串，p 为该日有效前收参考价，未复权价格单位元，v 为股数，a 为成交元，st 为当日风险标记 0/1。停牌无交易的行省略。使用完整历史沪深股票池和足够预热，避免幸存偏差。仅提供当前热门股会改变所有排名、市场宽度、同伴与波次。逐日以前收连接历史价格，T 后日线不进入计算。
- `--industry` 为完整历史快照表 `date,code,industry`，使用严格早于每个交易日的最新已公布快照，未知行业不套用现在的成分。示例 CSV 有意包含 T 日公布的变更，T 日仍用旧归属。两种表的日期列均需使用 `YYYY-MM-DD` 字符串。
- `--bars` 每日一个 `bars_YYYY-MM-DD.csv`，最近 10 个交易日、全市场、字段 `date,code,time,h,l,c,v`。五分钟结束时间为北京时间 `09:35` 至 `11:30`、`13:05` 至 `15:00`。整日缺票或缺截面会令 V1 不可核，孤立缺根不补。若存在同前缀原始归档 `.npz` 则优先读该文件。原矩阵用户可用 `--matrix BASE --tail DIR1 --tail DIR2` 替代两张日频表，BASE 包含 `info.json`、`ind.npy` 及 `c,o,l,h,a,v,p,st` 对应的矩阵，尾部按 `YYYYMMDD.parquet` 追加。
- 每个收盘计划存入 `DATA/plans/YYYY-MM-DD.json`，已有仓位必须以 `--held 代码1 代码2` 传入两账本持股并集以生成次日卖出所需字段。 `calendar.txt` 从初始计划日开始，每行一个连续交易日，须自行核对交易所日历。回放从空仓开始，所有日子的收盘计划和盘口须对应同一实验路径。程序检查日期、阶段、侧车哈希，无法独立证明外部数据商的采集时间或日历完整性。
- 次日起提供 `signals/YYYY-MM-DD_0940.json` 与 `_1445.json`，以及 `samples/YYYY-MM-DD_0930.json`、`_0945.json`、`_1450.json`。格式见演示输出及 `feed.sample`。每份至少含 `date,stage,rows`，stage 为 HH:MM，rows 以代码为键。可另提供 `_0950`、`_1455` 对执行代理开价复核，阶段仍为对应执行时刻。支持原封存的 value 外壳，仅重读观测量，历史预判和真实账本均不作为输入。无侧车的自备快照可显式加 `--allow-unsealed`，已存在的哈希仍须匹配。
- `feed.py` 提供原有瞬时盘口和分时采集函数，只有显式调用采集函数才联网。本工具不注册计划任务。L1 对账只认及时取得且数量足够的买一或卖一，缺失时不伪造。模拟代理净值与 L1 审计分列，代理成交不能证明实盘可成交。请遵循数据源授权，勿将本机行情与账本提交到仓库。
