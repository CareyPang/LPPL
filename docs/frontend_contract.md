# 前端数据契约

页面通过 [window.LPPL](../frontend/app/lppl-data.js) 使用三类来源。静态文件来自 `web/mock/data/` 及构建时合入的已发布结果，在 Pages 上对应 `lab/mock/data/`。个股行情与异步任务见 [Worker API](../workers/stock-query/README.md) 和 [P0 验收](validation/2026-11-13-stock-current-first-p0.md)。国际分析按环境配置使用服务，服务不可用时保留可读的已发布记录并显示截止日。

下表记录各接口的版本口径。旧版字段沿用原含义，新增输出需在对应生产者和适配层约定单位、版本、缺失值、证据及适用场景。初始交接见[产品契约](product_contract.md)和[导出实现](../research/eval/export_contract.py)。

## 1. 文件清单

| 路径（相对站点根） | 内容 | 生成者 | 更新 |
|---|---|---|---|
| `lab/mock/data/<sym>_latest.json` | 单指数最新契约。[指数日更任务](../.github/workflows/index_daily.yml)默认 7 个指数，含科创 50。独立运行 `daily_update.sh` 默认 6 个，可用 `SYMS` 覆盖。前瞻封存范围单独核对 | `research/pipeline/daily.py` → `build_record` | 按指数任务配置更新 |
| `lab/mock/data/sh000001_<date>.json` | 开发段回放（2007-10-12、2015-06-12），同结构，多一个 `movie` 帧数组 | `research/eval/export_contract.py` | 不更新 |
| `lab/mock/data/price_layer/drawdown_table.json` | P1 全样本情景表（报告用；页面**不要**直接读它，读记录内的 `top.drawdown_price`） | `research/price_layer/drawdown_table.py` | 随冻结数据重生成 |
| `lab/mock/data/price_layer/rebound_table.json` | LT 顶→谷后 250 日恢复事件与分位汇总 | `research/price_layer/bottom_cards.py` | 随冻结价格数据重生成 |
| `lab/mock/data/catalog.json`、`stock_names.json` | 资产目录（以实际返回为准，含代码、名称、交易所、板块、所属指数） | 日更脚本 | 日更 |
| `lab/mock/data/universe_*.json` | 指数成分（当前 / 历史 PIT） | 日更脚本 | 日更 |
| `lab/mock/data/stock/breadth_<idx>.json` | 成分股广度（夜间预算库，`stock_nightly` 同一截止日）：`n`（可统计成分股数）、`n_qualified_fit_dev` / `share_qualified_fit_dev`（6–12 月 / 12–24 月任一尺度有合格拟合）、`n_confidence_ge_0_5_dev`、`per_scale_*`、`asof_consistent`。`evidence=descriptive`：只显示比例与 n，文案“描述性统计，不是预测，不进模型”；不得进入报警、置信度或任何模型特征（R8 横截面广度为 Round 2 候选，未登记） | `research/pipeline/stock_batch.py breadth` → `stock-results` 分支 | 工作日 17:40 北京时间 |
| `lab/mock/guide.md` | 用户指南副本（教育页渲染） | `docs/user_guide.md` 复制，CI 校验一致 | 随文档 |
| `forward_log/` | 前瞻日志（追加封存，历史记录只读，封存不等于用户首次可见） | `research/pipeline/forward_log.py` | 日更 |

## 2. 记录结构 `<sym>_latest.json`

顶层：`symbol`、`name`、`asof`、`data_version`、`model_version`、`price_history{dates[],open[],high[],low[],close[],volume[],note}`、`top{…}`、`regime_band`、`bottom`、`validation[]`、`evidence_levels{}`（证据等级代码 → 中文说明）。

`price_history` 各数组与日期按索引严格对齐，且只包含不晚于记录 `asof` 的 bar。

| 路径 | 类型 | 可空 | 含义 | 显示规则 |
|---|---|---|---|---|
| `price_history.dates[]` | string (`YYYY-MM-DD`) | 否 | 交易日期 | 与所有 OHLCV 数组逐项对齐 |
| `price_history.open[]` | number \| null | 是 | 开盘价，保留 3 位小数 | 不晚于 `asof`；缺失时留空 |
| `price_history.high[]` | number \| null | 是 | 最高价，保留 3 位小数 | 不晚于 `asof`；缺失时留空 |
| `price_history.low[]` | number \| null | 是 | 最低价，保留 3 位小数 | 不晚于 `asof`；缺失时留空 |
| `price_history.close[]` | number | 否 | 收盘价，保留 3 位小数 | 不晚于 `asof` |
| `price_history.volume[]` | integer \| null | 是 | 成交量 | 有源数据时整数；缺失时留空 |
| `price_history.note` | string | 否 | 价格历史的说明文字 | 保留原说明 |

`top` 子树（每个对象都带 `evidence`，页面必须据它决定显示方式，见 §3）：

| 路径 | 含义 | 可为空 |
|---|---|---|
| `top.lppls_confidence.<scale>` | 六尺度 FCO 置信度（0–1），`<scale>` ∈ 2-4w / 1-3m / 3-6m / 6-12m / 12-24m / 2-6y；`scale_evidence` 给每档等级 | 是（未计算 null） |
| `top.indicators.<scale>` | 各档 pos/neg、合格拟合数、过滤集通过数 | 是 |
| `top.combo.p0.1 / p1 / p10` | Combo 幂平均（公开公式，p 可前端重算） | 是 |
| `top.tc_distribution.<scale>` | t_c 分布分位（交易日，相对 as-of） | 是 |
| `top.scenarios[]` | t_c 情景簇 `{share, dt_range, ahead_mean, ahead_sd, q20, q80}`；`scenarios_note` | 空数组 |
| `top.scale_windows[]` / `top.window` | 顶部时间**区间**（情景 q20–q80），无精确日期 | `window.start` null 表示无情景 |
| `top.bubble` | 当前泡沫：`start`（FCO 起点 t1）、`duration_days`、`size_realized`、`size_model`、`t1_qualified_standard`、`signal_status` | 是 |
| `top.p20` | GSADF/p20，`evidence=fail_i_iii`（不显示数值） | 是 |
| `top.trust` | DS Trust（bootstrap 稳定性） | 是 |
| `top.negative_bubble` | 负泡沫状态，仅 `signal_status`，不预测底部 | — |
| `top.invalidation` | 失效规则文字，`evidence=rule` | — |
| `top.signal_status` | `signal` / `no_qualified_fit` / `t1_not_qualified` | — |
| `top.drawdown_price` | **P1 顶后价格带**（下表） | — |
| `top.drawdown_time`、`top.second_wave` | 恒为 `{value:null, evidence:none}`，显示"无有效预测" | — |

`top.drawdown_price`（描述性；全部按记录自身 `asof` 计算，回放不含未来事件）：

| 路径 | 含义 |
|---|---|
| `value` | 恒为 null（没有目标价） |
| `evidence` | `descriptive`；as-of 可用事件为 0 时 `none` |
| `table_asof`、`table_version` | 情景表截止日 = 记录 asof |
| `n_events`、`n_events_a` | 截至 asof 已确认的事件数（跨市场 / A 股） |
| `bucket`、`n`、`n_a_share` | 当前泡沫匹配到的桶（`全部` / `涨幅 X` / `X × 时长`）及样本数；`bucket_basis` 给匹配依据与 `t1_qualified_standard`（false 时只给 `全部`） |
| `max_dd.q20/q50/q80` | 该桶历史顶→谷回撤分位（负数） |
| `days_to_trough.q20/q50/q80` | 顶→谷交易日分位 |
| `a_share` | A 股单独分位；A 股 n<5 为 null → 显示"n<5 不显示" |
| `table.all / by_run_up / by_duration / by_run_up_x_duration` | 整张桶表（每格 `n, n_a, max_dd, days_to_trough, a_share`），供画表 |
| `valuation_floor` | 估值地板：`n`（底部样本）、`trough_pe{q20,q50,q80}`、`pe_latest`、`pe_date`（as-of 可用、1 个月发布滞后）、`close_ref`、`close_date`、`floor_band_points[q20,q50]`、`band_points`、`rule`；`evidence=none` + `note` 表示不给（深证、创业板：PE 口径与价格指数不一致；底部样本 <3） |

`bottom` 价格层对象（均只使用不晚于记录 `asof` 的数据；不含模型、预测或目标价）：

| 路径 | 含义与显示规则 |
|---|---|
| `bottom.cheap` | `evidence=descriptive`。`dd_now` 为当前收盘相对近 500 个交易日最高收盘的回撤，`peak_date`/`peak_close` 标记该高点；`dd_rank.all{pct,n}` 为截至 as-of 的 P1 已确认顶→谷事件中，回撤比当前更浅的比例与样本数；`a_share{pct,n}` 在 A 股样本 `n<5` 时为 null。`pe_pct{value,n_months,pe_date}` 为最近 120 个月中、按 1 个月发布滞后可用 PE 的经验分位（至少 36 个月）；口径不一致的指数给 null 和说明。`floor_ref` 指向 `top.drawdown_price.valuation_floor`，不复制地板带。数字旁必须显示对应 `n` 和“历史分位，不是预测”。 |
| `bottom.confirm` | `evidence=rule`。LT 状态机：`state`、参考日/收盘；熊市附 `peak_date`、`peak_close`、`rebound_from_low`、`threshold`、`confirmed=false`；已有确认熊市低点的牛市附 `last_trough_date`、`last_trough_close`、`confirmed_date`、`confirmed=true`。状态与反弹/阈值只能作为事实，标注“规则状态，滞后确认，不是预测”。 |
| `bottom.rebound` | `evidence=descriptive`（`n=0` 时为 `none`）。每个 LT 顶→谷事件按谷后完整 250 个交易日窗口计算：`recovery=(close_H-close_T)/(close_P-close_T)` 为主指标，可超过 1；另有 `recovery_log=ln(close_H/close_T)/ln(close_P/close_T)`、`rebound_ret=close_H/close_T-1`、`back_to_peak`（窗口最高收盘是否达到顶价）和 `days_to_peak`（首次达到顶价的交易日数，未达到为 null）。分布含 `recovery{q20,q50,q80}`、`recovery_log{q20,q50,q80}`、`rebound_ret{q20,q50,q80}`、`back_to_peak_share`（比例）及 `days_to_high{q20,q50,q80}`；`a_share` 同结构，样本 `n<5` 时为 null。符合条件时 `current` 含 `recovery_now`、`recovery_log_now`、`rebound_ret_now` 等值，`rank_pct` 始终按价格恢复比例计算。所有描述性数字旁必须显示对应 `n` 和“历史分位，不是预测”。 |

口径：主指标为价格回撤比例（技术分析 retracement 约定，ESWA 2021 / Shanaev–Gibson 2022；无预测力证据，ESWA 2021 三市场 Fibonacci 位与随机位无差异）；对数比例与反弹涨幅对应学术常用对数收益口径（MMS 2012、Goetzmann–Kim 2018、Bec et al. 2015 反弹与深度成正比）；回前高比例对应 Patel–Sarkar 1998 恢复定义。

## 3. 证据等级与显示规则

`evidence` 取值（`web/dashboard.html` 的 `EV` 表）：`dev` 开发段 · `cal` 校准段 · `test` 最终测试 · `none` 无证据 · `rule` 规则非预测 · `dev_failed` · `dev_only` · `fail_i_iii` · `fail_i` · `cal_fragile` · `descriptive` · `dev_pending` · `pending_cal` · `pending_test`。

- 对已发布的观测值和检验结果，显示来源、截止日、适用样本及证据。沿用 [证据徽章](../frontend/app/evidence-badge.js)，分别说明开发、校准、测试、待检验和未通过；阶段名本身不代表通过。未知状态或空值不能转成 0、通过或当日无信号。
- `descriptive` 标明统计口径，有历史样本时列出样本数。`rule` 标明触发条件和确认时间。只有定义相同、适用范围匹配且通过验证的执行规则才可生成对应的买入、卖出、止损或止盈建议。
- 失败、未验证、仅开发段的结果可以在研究视图中带状态呈现，不能升级成已验证的预测或买卖结论。对既有数据中明确为空的字段按原契约显示原因。

## 4. 预测和研究展示

允许开发、评测和展示顶底预测、结构强度、趋势与动量工具。新增预测字段需说明事件、方向、预测期限、数据截止、方法版本和证据状态。候选区间、历史实测高低点、事后确认日分开呈现。单窗 `tc`、簇内分位、窗口合格比例和底部条件分数各有单位，均不能直接用作未来事件概率。概率需要独立校准与样本外评估。

保留旧 `drawdown_price.value = null` 及旧快照语义。后续若接入价格分布、预计回撤和首达结果，需另行定义字段，注明价格基准、期限及条件。新定义不得复用旧原型中无对应生产者的字段造数。

### 模块约定

下列既有模块沿用各自的展示范围和检验结论。原有描述性指标只作行情与复盘信息。新增研究可单独登记、对照和评估，既有模型输入、结论、提示和评分的变化需要对应的新版本与验证记录。

| 页面与模块 | 保留的口径和限制 |
| --- | --- |
| 首页市场状态，市场页成长监控、宽度与资金、顶部风险区 | 涨跌家数、宽度、估值、相对强弱、集中度与融资等按原定义展示。区分当日读数和历史分位，保持各自的证据标签。 |
| 指数与个股图表、行情位置 | 均线、成交量和技术指标属于行情工具。前高低、触发价和止跌条件沿用 `price-position.js` 与[价位登记](preregistration_price_level_rules.md)，保留全市场、分市况和本股样本，标明未通过或未检验。 |
| 个股持有情况及微观分析 | 价位和条件与明细共用公式。按[持有情况](preregistration_holding_situation.md)保留 H1–H4 结果及历史分布。按[微观分析](microstructure_descriptive_v1.md)区分逐笔数据与分钟代理，不推断特定资金意图。 |
| 指数期权与宽基 ETF | 持仓、隐含波动和到期范围作描述。保留[份额背离](preregistration_etf_divergence.md)两个方向均未通过的结论，分钟成交额对比使用同一分钟。 |
| 市场页盘口数字 | 按[盘口数字](price_digits_v1.md)保留对子名单、行业及概念统计和条件警告。明确数字形态未体现增益、对子底未跑赢市场、科技股回测方向不一致。 |
| 市场页宏观及小盘股流动性 | [宏观条件](turning_signals_v1.md)沿用本站阈值和变更提醒，标注未经检验。[流动性对照](smallcap_liquidity_v1.md)只含一次可比事件，不据此估计命中率。 |

## 5. 适配层约定

- 通过 `frontend/app/lppl-data.js` 统一读取业务数据，适配层可以随任务修改。保留旧调用、标的身份和回放日期。字段变化需同步更新生产者、适配层、相关契约及测试。
- 页面可以计算显示格式、图表指标和已有登记规则的确定性条件。模型结果由对应生产者提供。接口失败时保留可用模块，展示失败原因或过期时间，禁止切换到原型模型。
- 复盘只使用截止日可获得的记录。原始发布、历史重算、后来走势分开，首次实际可见时间缺失时保留未知。
- 示例：`web/mock/data/sh000001_latest.json`（最新）、`sh000001_2015-06-12.json`（回放，含 movie）。

## 6. 市场背景 market_latest.json

`web/mock/data/market/market_latest.json` 与 `market_<date>.json` 是描述性市场背景，不参与 LPPLS 拟合、报警或任何模型。每个来源独立记录 `url_host`、`fetched_at`、`ok` 和可选 `error`；单源失败时该节数据为空或为 null，其他来源仍写入。

| 路径 | 内容与单位 |
|---|---|
| `board_flow.industry / concept / region[]` | 东财行业、概念、地域板块；资金流列为人民币元，涨跌幅和资金流占比为百分数。包含当日、5 日、10 日口径；东财订单规模分类资金流是估算值，不是交易所官方数据。每日原始快照另存 `data/market/board_flow/<date>.csv.gz`，固定 15 列。 |
| `board_flow.history_sample` | 一个行业板块的日度历史样本；`date`、主力及超大/大/中/小单净额，单位人民币元。字段顺序以 `f51` 日期、`f52` 主力、`f53` 小单、`f54` 中单、`f55` 大单、`f56` 超大单解析；仅用于描述。 |
| `limit_pools` | 涨停 (`zt`)、炸板 (`zb`)、跌停 (`dt`) 数量；`break_rate=zb/(zt+zb)` 为比例；连板梯度与前 20 项包含代码、名称、连板数/时间。 |
| `northbound.data` | `sse_nb_turnover`、`szse_nb_turnover`、`sse_nb_trades`、`szse_nb_trades` 及 ETF 成交额；成交额保留 HKEX 原值、不缩放。2024-08 起北向数据不含买入、卖出或净额，不得称为“净流入”。缺少当日 HKEX 文件时为 null。 |
| `valuation.indices.<code>` | 中证指数 `000300`、`000905`、`000016`、`000852` 最新日期、PE1、PE2、股息率 DY1/DY2，以及文件历史可用时的滚动 10 年 PE1 分位。PE 倍数为倍，股息率为百分数。 |
| `margin.data` | 用 `research/data/margin.py` 的上交所/深交所官方 fetcher 刷新近期数据；`fin_balance_sse`、`fin_balance_szse`、`fin_balance_all` 和变化值统一为人民币元。包含 `latest_date`、T+1 `available_date`、`stale`（距 asof 超过 5 个交易日为 true）。刷新失败、stale 或 SZSE/SSE 融资余额比率超出 `[0.3, 3]` 时 `sources.margin.ok=false`，仍展示可用数据。 |

所有市场背景数值均带 `evidence: "descriptive"`；不得转成目标价。

## 7. 策略回放 strategy/<sym>.json

前端组件 `frontend/app/strategy-panel.js`，适配层 `LPPL.strategy(sym)`（未发布返回 `null`，页面显示“策略回测结果未发布”，不得填充任何数字）。

- 顶层：`rule_id`（事前登记规则 id，必填）、`prereg_doc`、`asof`、`segments{dev,cal,test:[start,end]}`、`metrics{dev|cal|test|all}`、`equity[{date,nav,bh_nav?}]`、`trades[{entry,exit|null,side,bars,ret,segment}]`、`properties{t_plus_1,limit_lock,fee_bps,stamp_bps,slippage_bps}`、`note`。
- `metrics.<seg>.evidence` 走 §3 的门控：`show=false` 的等级只显示状态文字；所有汇总显示 `n_trades` 与“历史回放”。比例用小数。
- 口径：事前登记规则的历史回放；不开放自由调参。字段示例见 `frontend/docs/strategy-request.md`。
