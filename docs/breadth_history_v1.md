# 全市场宽度历史补数 v1

研究用，本地运行。不接页面、模型、每日任务和提醒。2014–2026 的逐股数据此前的宽度实验
（`~/amr` 的 bt3–bt11、`docs/preregistration_breadth_signal.md`）都用过，全部算已见历史，
不能当样本外。

## 交付

`reports/breadth_history_v1/`

| 文件 | 内容 |
|---|---|
| `breadth_daily.csv` | 2013-10-08 至 2026-12-14，3209 个交易日，每日一行 |
| `roster.csv` | code、listed、last、first_row、last_row、rows、name、hash（该股逐日文件的 SHA-256） |
| `calendar.csv` | date、listed_n、suspended_n、zero_amount_n、eligible_n |
| `chain_breaks.csv` | 前收与上一有效日收盘不相等的记录（除权除息等） |
| `gaps.csv` | 首末行之间缺行的股票 |
| `verification.json` | 名册、日历、家数、缺档、截断重算、EMA 初值与末值、源文件哈希、失败记录 |
| `futures_basis.csv` | 股指期货各合约收盘、结算、现指、到期日、基差，2014-01-02 至 2026-12-14 |
| `census_reconcile.csv` | 每年最后一个交易日：逐股文件只数对比沪深交易所官网 A 股挂牌只数 |
| `margin_total.csv` | 融资余额，沪深合计，2010-03-31 至 2026-12-14 |

逐股逐日文件 `daily/<code>.csv`（5487 只，约 1.1 GB）放在 GitHub Release 附件里，
字段：date、code、open、high、low、close、preclose、volume、amount、tradestatus、isST、source。

## 口径

- 范围：沪深 A 股（sh.60/68、sz.00/30），含 ST、含退市股。**不含北交所**（baostock 没有），不含 B 股。
- 来源：2013-10-08 至 2026-12-07 为 baostock 不复权日线；2026-12-08 起为通达信盘后包。
  `source` 列逐日标明。通达信段的 isST 按证券名称含“ST”判断。
- 单位：成交额元，成交量股。
- 有效日：tradestatus = 1、成交量 > 0、收盘 > 0、前收 > 0。停牌日不占 K 线根数。
- `listed_n` 当日有行的股票数；`eligible_n` 当日有效股票数；`suspended_n` 两者之差。
- 涨跌：收盘对前收，`adv` / `dec` / `flat`。成交额、成交量按三组分列。
- `ret_equal` 等权收益，`ret_amount_weighted` 按当日成交额加权。
- `top50_share`、`top100_share`：成交额最大的 50 / 100 只占全市场成交额的比例。
- 新股没有另外的资格门槛，从上市首个有效日起计数；k 根不足时不进 `valid{k}`。

## 均线和新高新低

每项都有两种价格：

- `adj`（研究口径）：按 收盘 ÷ 前收 连乘得到的价格，除权除息不产生假跳空。从每只股票的
  第一根有效 K 线向后累乘，所以截掉未来数据不改变已算出的值。
- `raw`（原始交易口径）：不复权收盘价。

| 字段 | 定义 |
|---|---|
| `P{k}_{basis}_n` | 收盘严格高于含当日的 k 根有效收盘均值的只数 |
| `NH{k}_{basis}_n` | 收盘严格高于此前 k−1 根有效收盘最高值的只数（只看收盘，不看盘中高低） |
| `NL{k}_{basis}_n` | 对称 |

比较带 1e-9 的相对容差，价格相等不算突破。
| `valid{k}_{basis}` | 当日有效且已有 k 根有效 K 线的只数，是上面三项的分母 |
| `missing{k}_{basis}` | `eligible_n − valid{k}` |

k = 20、60、250。序列从 2013-10-08 起算，没有预热段：250 日各项到 2014-10 之后分母才接近完整。

## 净上涨家数的两条 EMA

`net_adv = adv − dec`；`ema_010`、`ema_005` 系数 0.10、0.05，`adjust=False`，
初值是 2013-10-08 当天的 `net_adv`；`mcl = ema_010 − ema_005`，`mcl_prev` 是前一日的值。
初值、末值、记录数在 `verification.json` 的 `ema` 里。没有缺日。

2025-11-12：本序列 `mcl` 为 9.69（前一日 117.16），没有跨零；`~/amr/breadth_full.csv`
同日为 6.19。两者范围不同（那份 2021-08 起含北交所）。清单提到的“跨零案例”在这个口径下没有复现。

## 60 日新低的两种口径和比例口径 MCL

- `nl60_strict_n`：收盘低于此前 59 根的最低收盘（`<`），与 `NL60_adj_n` 相同。
- `nl60_touch_n`、`nl60_touch_raw_n`：等于前低也算（`<=`）。全样本平均每天比严格口径多 16 只，最多 165 只。
- `ratio_net_adv` = (上涨 − 下跌) ÷ (上涨 + 下跌) × 1000；`ratio_mcl` 是它的 10% EMA 减 5% EMA。
- `mcl_warm`：EMA 递推满 300 个交易日后为 1（2014-12-24 起）。之前的 `mcl`、`ratio_mcl` 受初值影响，值仍保留。
- 只在这份研究存档里并列，没有接入每日任务。

## 在册只数对账

`census_reconcile.csv`，官方只数 2026-12-15 抓取。

- 上交所（主板 A 股 + 科创板）：2021–2026 六个年末全部一致。官网接口 2021 年之前不返回数据，没有对。
- 深交所（主板 A 股 + 中小板 + 创业板）：2013–2018 文件多 3 只，2019–2024 多 1 只，2025 一致，2026-12-14 少 2 只。差的是哪几只没有逐只查。
- 停牌与零成交逐行对：停牌且零成交 340,762 行；停牌却有成交 6 行；在交易却零成交 1 行。

## 核对结果

- 名册：按 baostock 证券资料应有 5486 只，全部有文件；另有 1 只（sz.301661）是通达信段新出现的。
- 与 `data/market/breadth_state_2013_2021_baostock.csv` 逐日比：股票只数相同，上涨占比和成交额
  差在 1e-6 以内（1950 天）。
- 截断重算：数据截到 2015-06-30、2018-12-28、2021-09-30、2025-11-12 各重算一次，
  截止日及之前所有字段与全量结果完全相同。
- 缺行：1 只 1 天（sz.000972，2026-12-11）。
- 停牌但有成交量的行：8 行，按停牌处理。
- 收益链不连续 41158 条，逐条在 `chain_breaks.csv`，没有逐条对公告。
- 代码重用：证券资料里没有重复代码。

## 没有的

- 源端发布时间、用户首次可见时间：历史上没有记录，全部标 unknown。抓取时间取文件修改时间。
- 交易所在册数、停复牌公告：没有对。
- 2005–2013 预热段：baostock 2026-12-14 返回“黑名单用户”，没有下成，见 `verification.json` 的 failures。
- 融资余额只有沪深合计，没有分交易所原始值。
- 到期日按第三个周五顺延，没有对交易所公告。
- `r8_pit_ingest.py` 不在本仓库，没有跑。

## 重算

```bash
python -m research.eval.breadth_history --src ~/work/breadth_bao --out ~/work/breadth_hist/v1
python -m research.eval.breadth_history_aux --amr ~/amr --out ~/work/breadth_hist/v1
python -m research.eval.breadth_history_census --out ~/work/breadth_hist/v1 --official official_counts.json
```

## Release 附件

`breadth_history_v1_daily.tar.zst`（约 295 MB），SHA-256
`b6847a5905d0cf34e42713b94a1798d3fb2d1b9b58a01a23c9cbf12750531cbe`。
解开后 `daily/<code>.csv` 的哈希与 `roster.csv` 的 `hash` 列逐个对应。
