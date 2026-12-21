# Stage 4 独立纸面实验

这组脚本复现收盘聚焦池、次日入场、持有期到期估值和影子退出。S、P、O、SHADOW 四组各自从 100 万模拟本金开始。它们与 Stage 7 前瞻组、B+ATR 历史回测分账。这里允许某天名单为空，也允许有观察票但 S 和 SHADOW 均未触发。没有合格数据时应报告缺失，不能据此判定空仓。

## 从仓库根目录运行

Python 3.11 或更新版本，仅用标准库。以下测试直接构造日线和盘中事件，包含空池、触发顺序、时间截断、成交受限、影子减半、到期顺延、费用和摘要链测试，无需下载数据。

```bash
python -B -m unittest discover -s research/leaderlab/stage4 -v
```

准备独立的本地输入和输出目录，下面以仓库外的 `../local-input` 和尚不存在的 `../paper-book` 为例。历史例子的截点必须换成实际输入的截点。请勿提交这些文件。

```bash
python -B -m research.leaderlab.stage4.screen --calendar ../local-input/calendar.csv --daily ../local-input/daily.csv --as-of 2026-12-18T16:01:03+08:00 --book ../paper-book
```

- `calendar.csv` 表头为 `date,expected_rows`。按交易所交易日升序列 27 行，从 T−20 至 T 共 21 个交易日逐日填写沪深可交易普通股总行数，含风险警示，停牌无成交剔除。余下 6 行只填 E 至 E+5 日期，行数留空。用独立清单确认截面覆盖，行数检查本身无法排除选股偏差。
- `daily.csv` 表头为 `date,code,name,pre,c,amt,vol,available_at,st`。仅含前 21 日全市场记录。日期用 YYYY-MM-DD，股票代码保留前导零，名称和风险标记采用当时版本。pre 是当日参考前收，c 是当日未复权收盘，amt 用元，vol 用股。st 取 0 或 1，另排除名称带 ST 或退的股票。available_at 是该数据版本可见的 UTC+8 时间，例如 `2026-12-18T15:10:00+08:00`，不得早于当日收盘或晚于 T 截点。提供者负责验证交易日、时间戳及复权依据。
- 逐股按当日参考前收衔接历史，停牌缺口截断历史。T 日须有 5 日有效历史，5、10、20 日任一涨幅名次不超过 10 且成交额名次不超过 50。名次并列取最小名次，最后按成交额降序、代码升序取至多三只。输出逐层数量、入选名次和 `frozen_sha256`。将摘要独立保留，替换后面命令的 `PIN`。新目录含 `frozen.json`、`input_template.csv`、`evidence/`。不覆盖已有目录。
- `stage_labels.json` 为可选的旧版观察标签文件。阶段、行业和情绪只供展示，不改变入场次序。SHADOW 依赖的盘中同业数据另见下表。

## 盘中及退出

在本地复制模板填写 `../local-input/quotes.csv`。原始凭证放入该账本的 `evidence/`。每行填写 date、code、event、available_at（带 +08:00）、source（来源）、file（证据相对路径）。其余只填对应事件字段。金额用元，数量用股。执行价格用标记在结束时刻的五分钟线开盘价做代理，不能保证实盘可成交。

| 事件 | 最早可见时刻 | 需要的字段 |
|---|---|---|
| OPEN | 09:30 | flag 为 OK、ST 或 HALT。正常交易填 pre、price 开盘、up 和 down 当日涨跌停价。E 日还需要独立核对开盘 check。停牌仅填 HALT |
| B1、B2 | 09:35、09:40 | 各自单根五分钟线 low、price 收盘、amount、volume |
| AM | 09:50 | flag 为 OK，price 取结束标记 09:50 的线的开盘价，代理 09:45。确认无成交时填 NO_FILL，价格留空 |
| TAIL | 14:45 | 截至此刻的日内 low、high、price、累计 amount、volume。按需提供 downs、rival、active |
| PM | 14:55 | 同 AM，使用结束标记 14:55 的开盘价，代理 14:50 |
| CLOSE | 15:00 | price 收盘价和 amount 全天成交额 |

TAIL 的 downs 为同业跌停数。rival 为 1 表示本股下跌且某昨日成交额较低的同行截至 14:45 累计额和涨幅均反超，能排除时填 0。active 表示前一交易日是否处于活跃段。只用当时已知的行业截面和阶段资料，未知则留空，相关判断保留待核。到期无法退出时继续提供后续工作日 OPEN 和必要的 CLOSE，法定休市工作日用 OPEN 的 CLOSED 及休市证明占位。

```bash
python -B -m research.leaderlab.stage4.paper --book ../paper-book --sha256 PIN --ingest ../local-input/quotes.csv --publish
python -B -m research.leaderlab.stage4.paper --book ../paper-book --sha256 PIN
python -B -m research.leaderlab.stage4.paper --book ../paper-book --sha256 PIN --as-of 2026-12-21T17:55:00+08:00
```

默认只读输出 JSON。`--ingest` 检查证据并按日期、股票和事件唯一追加，拒绝改写。`--publish` 在指定账本更新结果和核验 CSV。`--as-of` 只读，按实际入账时间截取账页，晚补的资料不会冒充当时已入账的记录。用历史输入新生成的本地账本应以当前时钟回放，勿把补录结果称为实时记录。SHA-256 可核对文件是否变化，不能证明来源时间真实。

| 组别 | 入场 | 退出 |
|---|---|---|
| S | E 低开，09:35 和 09:40 收盘均高于昨收和截至各自时点的累计均价，且第二根低点抬升。按 T 排序取首个触发者，09:45 尝试一次，受限不递补 | E+1 和 E+3 开盘估算清算净值，E+5 开盘退出，跌停停牌顺延 |
| P | 名单第一只，09:45 无需承接确认 | 同 S |
| O | 名单第一只，E 开盘 | 同 S |
| SHADOW | 同 S | 首次断板或趋势首阴按 14:45 分类，强承接上移防线，待确认减半并次晨复核，转弱清仓。另有早盘防线与尾盘动态 MA5。T+1 或不可售则顺延，最迟按 S 的到期规则尝试退出 |

单票含费不超过本金三分之一，100 股整手，科创板最少 200 股。佣金每侧万三且最低 5 元，过户费每侧十万分之一，滑点每侧 5 bp，卖出印花税万五。这里按本次实验费率固定，跨历史时期使用时不得当成各时期的真实费率。回撤按初始本金、持有期收盘盯市和实际清仓净值计算。未成交不计胜率，未平仓不给出已实现收益。
