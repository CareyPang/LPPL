# 前端数据契约（Open Design 交接）

> 2026-11-13 个股异步 P0 补充：本文件的指数静态契约和 §3–4 证据规则保持不变；个股工作站新增的 `/market`、任务身份、独立 current/history、状态和可见时间见 [Worker API](../workers/stock-query/README.md) 及 [本轮验收报告](validation/2026-11-13-stock-current-first-p0.md)。下文旧版“后端不提供 API”仅描述初始静态交接，不用于否定个股异步接口。所有数据仍通过 `frontend/app/lppl-data.js` 进入页面。

目的：外部前端（Open Design，目录 `frontend/`）只通过本文列出的静态 JSON 与后端对接。后端不提供 API 服务（规划 2027-H2），仓库数据源位于 `web/mock/data/`，GitHub Pages 发布路径为 `lab/mock/data/`（例如 `https://careypang.github.io/LPPL/lab/mock/data/…`）。字段含义以 `docs/product_contract.md` 和 `research/eval/export_contract.py` 为准，本文只是索引；字段改名放在前端适配层，后端 JSON 不为前端改名。

## 1. 文件清单

| 路径（相对站点根） | 内容 | 生成者 | 更新 |
|---|---|---|---|
| `lab/mock/data/<sym>_latest.json` | 单指数最新契约（6 个：sh000001 上证、sh000016 上证50、sh000300 沪深300、sh000905 中证500、sz399001 深证成指、sz399006 创业板指） | `research/pipeline/daily.py` → `build_record` | 日更（`scripts/daily_update.sh`） |
| `lab/mock/data/sh000001_<date>.json` | 开发段回放（2007-10-12、2015-06-12），同结构，多一个 `movie` 帧数组 | `research/eval/export_contract.py` | 不更新 |
| `lab/mock/data/price_layer/drawdown_table.json` | P1 全样本情景表（报告用；页面**不要**直接读它，读记录内的 `top.drawdown_price`） | `research/price_layer/drawdown_table.py` | 随冻结数据重生成 |
| `lab/mock/data/price_layer/rebound_table.json` | LT 顶→谷后 250 日恢复事件与分位汇总 | `research/price_layer/bottom_cards.py` | 随冻结价格数据重生成 |
| `lab/mock/data/catalog.json`、`stock_names.json` | 资产目录（316 标的：代码、名称、交易所、板块、所属指数） | 日更脚本 | 日更 |
| `lab/mock/data/universe_*.json` | 指数成分（当前 / 历史 PIT） | 日更脚本 | 日更 |
| `lab/mock/data/stock/breadth_<idx>.json` | 成分股广度（夜间预算库，`stock_nightly` 同一截止日）：`n`（可统计成分股数）、`n_qualified_fit_dev` / `share_qualified_fit_dev`（6–12 月 / 12–24 月任一尺度有合格拟合）、`n_confidence_ge_0_5_dev`、`per_scale_*`、`asof_consistent`。`evidence=descriptive`：只显示比例与 n，文案“描述性统计，不是预测，不进模型”；不得进入报警、置信度或任何模型特征（R8 横截面广度为 Round 2 候选，未登记） | `research/pipeline/stock_batch.py breadth` → `stock-results` 分支 | 工作日 17:40 北京时间 |
| `lab/mock/guide.md` | 用户指南副本（教育页渲染） | `docs/user_guide.md` 复制，CI 校验一致 | 随文档 |
| `forward_log/` | 前瞻日志（append-only，只读） | `research/pipeline/forward_log.py` | 日更 |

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

- `none` / `fail*` / `dev_failed` / `dev_only`：**不显示裸数字**；显示状态文字（"无证据"、"开发段有信号·校准/测试未通过"等）。
- `descriptive`：显示数字时必须同屏显示 `n` 和“历史分位”。
- `rule`：只显示规则文字。
- 模型结果（LPPLS 拟合、聚类、底分等）只来自后端已发布的数据，前端不重算、不用示意行情或本地拟合替代；后端请求失败就显示“数据未加载”。图表上的行情指标、画线和本机模拟回测由前端按公开公式计算，必须标明是行情工具或模拟，不写进模型结论。

## 4. 展示边界

2026-12-16 更新（用户确认）：原“禁止项”改为下列边界，与 `frontend/AGENTS.md` 一致。

- 可以显示有来源的结构分数、趋势指标、模型时间分布和研究候选区间，并用 `frontend/app/evidence-badge.js` 标明用途和检验状态：行情工具、描述统计、研究候选、样本外验证结果、交易规则分开标；未检验、未通过、数据不足各用准确文字。
- 窗口支持率、拟合优度、条件分数和历史频率不能写成未来事件概率。概率必须对应已定义的事件、期限和可核验的校准结果。
- 交易结论另看对应执行规则的检验；未验证的效果不写成未来胜率或收益保证。
- 仍然不显示：精确顶部日期（时间窗只显示为区间）、目标价（`drawdown_price.value` 恒 null）。
- 实时、历史重算、当时已发布的记录分开标识；后来的行情只用于对照，不回填当时的判断；首次可见时间缺失就保持未知。

## 5. 适配层约定

- 页面通过 `frontend/app/lppl-data.js`（`window.LPPL`）访问已发布数据、个股 Worker 和已配置的国际分析服务；页面组件不直接 fetch 数据路径。
- 修改适配层前必须先征得用户明确同意（见 `frontend/AGENTS.md`）：先只读核对当前实现、调用方和开放的 PR，向用户说明改动原因、拟改的接口或字段、受影响页面和兼容性验证方案。获准后修改，保持已有调用和旧存档可读。跨层任务可同步修改对应的生产者与本契约。
- 后端字段改动先改 `docs/product_contract.md` 与本文，再改 JSON；前端字段改名在适配层做。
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

## 模块约定

以下各模块的口径、标注和负结果是用户逐条确认的，由原 `frontend/AGENTS.md` 的例外清单移入，继续有效。

- 例外（用户确认）：市场页「成长监控」的“成长相对强弱”确认项可显示国证芯片/沪深300 比值、20 日均线、连续站上天数和最近上穿日期，仅作条件状态描述；其他页面不适用。
- 例外（用户确认）：市场页「宽度与资金」面板可显示 MCL 及连续升降天数、TRIN、P20/P60/P250；「顶部风险区」面板可显示集中度前100占比、融资余额与指数位置的252日历史分位、宽度回落的MCL 250日分位、离250日低点涨幅及给定的历史样本统计。两者仅作市场状态描述，不作买卖信号；其他页面不适用。
- 例外（用户确认）：首页「市场状态」一行可显示上涨股票占比、涨跌停家数、P20/P60、破净股占比分位和股债利差分位，必须带“描述统计”徽章，只作市场状态描述，不作买卖信号，不得进入结论、评分或提示文字。
- 例外（用户确认）：指数页图表可显示用户自设的均线，指数页与个股页图表可显示在成交量 / MACD / RSI / KDJ 间切换的副图，必须标注“行情工具、不作信号”，不得进入任何结论、评分或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-01）：个股页与指数页「行情位置」板块可显示前高、前低、均线价位，以及 `docs/preregistration_price_level_rules.md` 登记的回踩 / 突破 / 反弹减仓规则的价位表。价位只能由登记的固定公式用当日及以前的数据算出，不得人工填写。“买入 / 卖出 / 止损 / 止盈”字样只用于测试段判定为通过的规则；未通过或未检验的规则只显示价位和触发条件，并标“未通过”或“未检验”。每条规则旁显示全市场检验结论、分牛市 / 熊市 / 震荡的结果和本股历史触发统计（描述统计）。不得进入顶部聚类、底分、结论或提示文字，不显示概率；其他页面不适用。
- 例外（用户确认，2026-12-01）：指数页「ETF 期权持仓」面板可显示对应 ETF 期权各行权价的认购 / 认沽持仓、持仓最多的行权价、认沽认购持仓比、平值隐含波动率及由它换算的到期前涨跌范围，必须带“描述统计”徽章；不写支撑 / 压力 / 买卖，不显示概率，不进入结论、评分或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-03）：个股页图表下的「微观分析」按钮点开后可显示日线成交量、OBV、按 30 分钟线估算的净买比例、VPIN 和方向熵，以及存档累积后的逐笔主动买卖净额、大中小单净额，口径以 `docs/microstructure_descriptive_v1.md` 为准。默认收起，必须带“描述统计”徽章；不写吸筹 / 出货 / 买卖，不显示概率，不进入顶部聚类、底分、结论或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-06）：宽基 ETF 页可显示“份额与指数背离度”（口径和检验见 `docs/preregistration_etf_divergence.md`，两个方向都未通过）和“每分钟成交额”与此前同一分钟均值的对照，必须带“描述统计”徽章；不写是谁在买卖，不写买入 / 卖出，不进入结论、评分或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-07）：个股页“空仓看什么 / 持有看什么”两栏的“价位”一行可直接写出「行情位置」板块里离收盘最近的前高、前低、均线价位和登记规则的触发条件，“止跌检查”一行可写每项的通过条件。文字只能由 `price-position.js` 用同一套登记公式生成，必须写明登记规则未通过检验，不写买入 / 卖出 / 止损 / 止盈，不显示概率；不进入三行结论、顶部聚类和底分；其他页面不适用。
- 例外（用户确认，2026-12-07）：市场页「盘口数字」板块可显示对子顶 / 对子底名单（最高价或最低价的数字形态、区间极值、CCI、九转标注、放量跌破 / 放量突破状态）、行业分布和“行业集体新高报警”，口径和回测以 `docs/price_digits_v1.md` 为准。必须带“描述统计”徽章，并写明数字形态在回测里没有带来差别、对子底规则未跑赢市场；不写买入 / 卖出 / 抄底 / 逃顶 / 见顶 / 见底，不显示概率，不进入结论、评分或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-08）：个股页「行情位置」板块和“持有看什么”的“情况”一行可显示近 120 日区间位置、日线笔和中枢的价位（含“三买位置 / 三卖位置”这两个结构名称）、几种走法对应的价位，以及同一种情况在全市场历史上之后 20 个交易日的涨跌分布，口径和检验以 `docs/preregistration_holding_situation.md` 为准。文字只能由 `holding-situation.js` 用登记的固定算法生成，统计数字只能来自检验脚本生成的 `holding-situation-stats.js`；必须带“描述统计”徽章。H1–H4 四条规则只有判定段通过的才可以写操作用语，未通过的只写条件和价位并标“未通过”。不做背驰，不显示概率，不进入三行结论、顶部聚类和底分；其他页面不适用。
- 例外（用户确认，2026-12-10）：市场页「全球宏观」可显示“四个转折信号”表（美元与美联储、人民币同比、央行扩表、信用压力），口径以 `docs/turning_signals_v1.md` 为准。必须带“未经检验”徽章并写明数字标准是本站定的；状态变化时在仓库新建提醒；不写买入 / 卖出 / 见顶 / 见底，不显示概率，不进入顶部聚类、底分、结论或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-10）：市场页「盘口数字」板块可显示“当日最高价对子（不要求新高）”名单、“行业集体冲高回落警告”和电子 / 计算机 / 通信合并的“科技股集体冲高回落警告”（必须写明回测方向不一致），口径和回测以 `docs/price_digits_v1.md` 为准。必须写明最高价是不是对子在回测里没有带来差别；不写买入 / 卖出 / 见顶，不显示概率，不进入结论、评分或提示文字；其他页面不适用。
- 例外（用户确认，2026-12-10）：市场页「小盘股流动性对照」可显示中证1000 近 20 日涨跌及相对沪深300 的强弱和 250 日位置、中证1000 股指期权隐含波动率、IM 年化贴水、沪深 A 股跌停与跌超 7% 只数、成交额，并与 2024 年 1–2 月的同一批读数并列，口径以 `docs/smallcap_liquidity_v1.md` 为准。必须带“描述统计”徽章并写明没有做过历史检验、只有一次可比事件；不写买入 / 卖出 / 见顶 / 见底，不显示概率，不进入顶部聚类、底分、结论或提示文字；其他页面不适用。
