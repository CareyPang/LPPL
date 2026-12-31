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
| `lab/mock/data/stock/breadth_<idx>.json` | 成分股广度（夜间预算库，`stock_nightly` 同一截止日）：`n`（可统计成分股数）、`n_qualified_fit_dev` / `share_qualified_fit_dev`（6–12 月 / 12–24 月任一尺度有合格拟合）、`n_confidence_ge_0_5_dev`、`per_scale_*`、`asof_consistent`。`evidence=descriptive`：同屏标明比例、样本数 `n` 与统计口径；可按 §3–§4 纳入跨模块客观结构观测与研究层 `historical_recompute` 历史重算特征研究（R8 横截面广度历史存档为 Round 2 候选），不伪装为已校准概率或操作建议 | `research/pipeline/stock_batch.py breadth` → `stock-results` 分支 | 工作日 17:40 北京时间 |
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
| `top.p20` | GSADF/p20，历史三段存档 `evidence=fail_i_iii`（按 §3 透明展示已计算数值，并在数值旁直接明文写“检验未通过”，不伪装为已校准概率） | 是 |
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

## 3. 证据等级与显示规则（2026-12-20 公开合规修订）

`evidence` 取值：`historical_recompute` 历史重算 / 滚动探索 · `pass` / `test` 历史三段通过（当前无策略达标） · `cal` 校准段 · `dev` / `dev_only` 开发段观测 · `research_candidate` 研究候选 · `descriptive` 历史统计 · `rule` 客观规则状态 · `dev_failed` / `fail*` 检验未通过 · `none` 无数据或暂无独立检验。

- **证据诚实原则**：**目前仓库尚无任何策略或规则达到干净样本外等级（2019–2025 已有复用，真正的样本外检验只靠每日封存的前瞻日志 `forward_log/`）**；研究层历史滚动探索统一标为 `historical_recompute`，不冠以“干净样本外”。
- **透明展示与失败项明文直标原则**：凡后端已真实计算并发布的指标、区间与分数（包括 `dev_only`、`research_candidate`、`descriptive`、`historical_recompute` 以及 `dev_failed` / `fail*`），前端均可直接展示并配合 `EvidenceBadge` 标明验证阶段与样本数 `n`；**对于 `fail*` / `dev_failed`（检验未通过）的结果，透明展示数值的同时必须在数值旁边直接明文写“检验未通过”，不得只藏在标签或徽章里**；只有数据缺失、未计算或加载失败时才提示“未计算/数据未加载”。
- `descriptive`：显示历史分位数字时同屏标明样本数 `n` 与统计口径。
- **数据来源与前后端分工**：核心后端模型拟合（LPPLS 拟合、聚类、事件库等）仍由后端发布，不用示意行情冒充缺失结果；前端可基于已发布的日线行情与后端指标，按公开固定公式展示**客观技术结构位置（均线、前高前低、缠论中枢 ZG/ZD）、LPPLS 风险区间、启发式结构观测分（未校准、未经回测）与历史统计**，并标明计算来源与截止日。其中所有前端启发式多因子评分（0–100）必须明确标注为**“启发式结构观测分（未校准、未经回测，非回测胜率映射）”**，**页面/工作台严禁对未回测的启发式评分写“附历史回测参考”**。

## 4. 展示边界（2026-12-20 公开合规修订）

面向公众开放访问，定位为**只读量化结构观察与研究辅助工具（非持牌投资顾问）**，与 `frontend/AGENTS.md` 保持一致：

- **允许展示**：
  - 启发式结构观测分（明标“未校准、未经回测，非回测胜率映射”，不写“附历史回测参考”）、LPPLS 顶部风险区间与各尺度拟合状态、底部历史分位与止跌观察检查、客观技术结构位置（均线、前高前低、缠论中枢 ZG/ZD 及距收盘距离）、多因子条件共振提示灯（明标未校准启发式观测）；
  - 历史统计分布（同屏标明样本数 `n`、独立事件簇与基准对照，明确为历史描述统计而非未来预测）；
  - 面向不同持仓视角的只读客观结构观察要点（仅陈述当前技术位与历史统计事实，不给任何买卖/加减仓/止损止盈/仓位建议；本地成本价试算仅做本机只读盈亏距离对照且不进 AI 上下文）。
- **严格禁止（公开站点合规与红队统计底线）**：
  - **严禁向公众输出任何目标价、止损价/止损位、止盈价/止盈位、仓位比例/仓位上限建议，以及买入、卖出、加仓、减仓、清仓、建仓、低吸、抄底、逃顶等操作建议（含带条件的买卖/减仓剧本）**，保留全站简洁免责声明；
  - 严禁绝对化收益承诺（例如“稳赚不赔”“明天必涨”“保本”“保证收益 X%”“收益率可达 X%”）；
  - **页面严禁使用“高胜率”营销表述**（除非具备按独立事件簇去重且在干净样本外显著跑赢同日大盘基准的完整统计证据）；
  - **严禁对未回测的启发式评分写“附历史回测参考”**；对 `fail*` / `dev_failed` 指标透明展示数值时，**必须在数值旁直接明文写“检验未通过”**，不得只藏在徽章/标签里；
  - 任何历史重算（`historical_recompute`）/ 多因子研究战绩在报告或页面呈现时，必须同步给出红队统计口径：**独立事件簇计数（相邻信号间隔 >60 个交易日）**、**按月投票（monthly-vote）与月度分块自助法 90% 置信区间（monthly block-bootstrap 90% CI）**、**同日宽基指数基准对照（如上证指数 `sh000001`）**；若复用了历史测试段（2019–2025）或事后调整了参数/门槛，必须显式披露；
  - 窗口支持率、启发式结构观测分和未校准历史频率如实写明口径，不伪装成已校准的未来必然概率或回测胜率映射；
  - 历史回放严格校验标的身份、截止日（`asof`）与数据可得时间，严禁将未来行情或事后统计回填到历史回放当天的判断中；实时、历史重算、当时发布分开标识。

## 5. 适配层约定

- 页面通过 `frontend/app/lppl-data.js`（`window.LPPL`）访问已发布数据、个股 Worker 和已配置的国际分析服务；页面组件不直接 fetch 数据路径。
- 修改适配层前必须先征得用户明确同意（见 `frontend/AGENTS.md`）：先只读核对当前实现、调用方和开放的 PR，向用户说明改动原因、拟改的接口或字段、受影响页面和兼容性验证方案。获准后修改，保持已有调用和旧存档可读。跨层任务可同步修改对应的生产者与本契约。
- 后端字段改动先改 `docs/product_contract.md` 与本文，再改 JSON；前端字段改名在适配层做。
- 示例：`web/mock/data/sh000001_latest.json`（最新）、`sh000001_2015-06-12.json`（回放，含 movie）。

## 6. 市场背景 market_latest.json

`web/mock/data/market/market_latest.json` 与 `market_<date>.json` 提供市场背景与资金/情绪/估值环境数据（不改变核心 LPPLS 拟合本身，可按 §3–§4 作为大盘环境因子纳入客观结构观察与研究层 `historical_recompute` 历史重算研究）。每个来源独立记录 `url_host`、`fetched_at`、`ok` 和可选 `error`；单源失败时该节数据为空或为 null，其他来源仍写入。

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
- `metrics.<seg>.evidence` 走 §3 的透明展示规则：已计算的各段指标直接展示并附 `EvidenceBadge` 验证状态与样本数 `n_trades`（对 `fail*` / `dev_failed` 必须在数值旁直接明文写“检验未通过”），仅缺失/未计算或 `evidence=none` 且无数值时显示状态文字；所有汇总标明 `n_trades`、交易成本口径与“历史回放”。比例用小数。
- 口径：事前登记规则的历史回放；不开放自由调参。字段示例见 `frontend/docs/strategy-request.md`。

## 模块约定

以下各模块保留原有数据源、计算口径、文档引用与历史负结果存档。**2026-12-20 公开合规修订（用户确认）**：解除原“不得进入跨模块汇总/提示文字”的孤岛限制，允许各模块在严守 §3–§4 边界的前提下，汇总展示**客观技术结构位置（均线、前高前低、缠论中枢 ZG/ZD）、LPPLS 风险区间、启发式结构观测分（明标未校准、未经回测，不得写“附历史回测参考”）与历史统计**；**公开页面严禁输出任何目标价、止损/止盈位、仓位比例或买入/卖出/加仓/减仓/低吸/抄底/逃顶操作建议，历史检验未通过（`fail*` / `dev_failed`）规则须在数值旁直接明文写“检验未通过”**。

- 市场页「成长监控」（原用户确认口径）：成长相对强弱确认项显示国证芯片/沪深300 比值、20 日均线、连续站上天数和最近上穿日期；可按 §3–§4 纳入跨模块风格强弱客观观察。
- 市场页「宽度与资金」与「顶部风险区」（原用户确认口径）：「宽度与资金」显示 MCL 及连续升降天数、TRIN、P20/P60/P250；「顶部风险区」显示集中度前 100 占比、融资余额与指数位置的 252 日历史分位、宽度回落的 MCL 250 日分位、离 250 日低点涨幅及给定的历史样本统计。展示时保留样本口径与历史统计，可按 §3–§4 纳入大盘环境与顶部风险客观观察，不作买卖建议。
- 首页「市场状态」（原用户确认口径）：显示上涨股票占比、涨跌停家数、P20/P60、破净股占比分位和股债利差分位，保留“描述统计”徽章，可按 §3–§4 纳入市场环境客观摘要与启发式结构观测（未校准、未经回测）。
- 指数页与个股页图表指标（原用户确认口径）：指数页图表支持用户自设均线，指数页与个股页图表支持在成交量 / MACD / RSI / KDJ 间切换副图；用户自设视图仍标注行情工具口径，按公开固定公式提取的客观量价状态可按 §3–§4 纳入启发式结构观测（未校准、未经回测）。
- 个股页与指数页「行情位置」（2026-12-01 口径，2026-12-20 公开合规修订）：显示前高、前低、均线等客观技术结构位置，以及 `docs/preregistration_price_level_rules.md` 登记的回踩 / 突破 / 反弹规则价位表。价位必须由登记/公开的固定公式严格用当日及以前的数据算出（无未来函数），不得人工填写；历史存档保留全市场检验结论、分牛市 / 熊市 / 震荡表现和本股历史触发统计及样本数 `n`。展示这些客观价位与规则时，**必须在数值旁直接明文写“检验未通过”或“未经回测检验”，严禁输出止损/止盈位、目标价或买入/卖出/减仓/低吸操作建议**。
- 指数页「ETF 期权持仓」（2026-12-01 口径，2026-12-20 公开合规修订）：显示对应 ETF 期权各行权价的认购 / 认沽持仓、持仓最多的行权价、认沽认购持仓比、平值隐含波动率及由它换算的到期前涨跌范围，保留“描述统计”徽章；可按 §3–§4 作为行权价持仓分布与隐含波动的客观结构观测，不写目标价或买卖建议，不将隐含波动区间伪装为已校准概率。
- 个股页「微观分析」（2026-12-03 口径，2026-12-20 公开合规修订）：图表下默认收起，点开后显示日线成交量、OBV、按 30 分钟线估算的净买比例、VPIN 和方向熵，以及存档累积后的逐笔主动买卖净额、大中小单净额，口径以 `docs/microstructure_descriptive_v1.md` 为准，保留“描述统计”徽章；可按 §3–§4 纳入短线量价客观观察，明确区分估算值与交易所官方数据，不写操作建议。
- 宽基 ETF 页「份额背离与分钟成交额」（2026-12-06 口径，2026-12-20 公开合规修订）：显示“份额与指数背离度”（口径和历史检验见 `docs/preregistration_etf_divergence.md`，历史存档：两个方向预登记检验均未通过，展示时须在数值旁直接明文写“检验未通过”）和“每分钟成交额”与此前同一分钟均值的对照，保留“描述统计”徽章，不臆测具体交易主体（不写是谁在买卖），不写买卖建议。
- 个股页“空仓看什么 / 持有看什么”（2026-12-07 口径，2026-12-20 公开合规修订）：“价位”一行引用「行情位置」板块离收盘最近的前高、前低、均线等客观技术结构位置和登记规则触发条件，“止跌检查”一行列出各项通过条件；文字由 `price-position.js` 使用公开固定公式（严格无未来函数）生成，**必须在数值旁直接明文写明登记规则“检验未通过”或“未经回测检验”**，严禁写出止损/止盈位、目标价、仓位建议或买入/卖出/减仓/低吸操作建议。
- 市场页「盘口数字」对子顶 / 对子底与行业新高（2026-12-07 口径，2026-12-20 公开合规修订）：显示对子顶 / 对子底名单（最高价或最低价的数字形态、区间极值、CCI、九转标注、放量跌破 / 放量突破状态）、行业分布和“行业集体新高报警”，口径和回测以 `docs/price_digits_v1.md` 为准。保留“描述统计”徽章与历史负结果明文披露（数字形态在回测里没有带来差别、对子底规则未跑赢市场），可按 §3–§4 纳入市场短线热度客观观察，严禁输出买卖/抄底/逃顶建议。
- 个股页「行情位置」与“持有看什么”日线笔/中枢及 24 格统计（2026-12-08 口径，2026-12-20 公开合规修订）：显示近 120 日区间位置、日线笔和中枢的客观价位（含中枢上沿 ZG、下沿 ZD 及“三买位置 / 三卖位置”结构名称）、几种走法对应的客观价位，以及同一种情况在全市场历史上之后 20 个交易日的涨跌分布，口径和检验以 `docs/preregistration_holding_situation.md` 为准。文字由 `holding-situation.js` 按固定算法生成，统计数字来自检验脚本生成的 `holding-situation-stats.js`（历史回放严格隔离事后统计，杜绝未来函数）；保留“描述统计”徽章及历史 H1–H4 检验存档（未通过项须明文写“检验未通过”），不做背驰，仅作客观技术结构位置与历史统计展示，严禁输出止损/止盈位、目标价或买卖/减仓操作建议。
- 市场页「全球宏观」四个转折信号（2026-12-10 口径，2026-12-20 公开合规修订）：显示美元与美联储、人民币同比、央行扩表、信用压力四项转折信号表，口径以 `docs/turning_signals_v1.md` 为准。保留“未经检验”徽章并明文写明数字标准为本站自定义、未经历史检验，状态变化时在仓库新建提醒；可按 §3–§4 纳入宏观流动性客观观察，不作买卖建议。
- 市场页「盘口数字」当日最高价对子与行业冲高回落警告（2026-12-10 口径，2026-12-20 公开合规修订）：显示“当日最高价对子（不要求新高）”名单、“行业集体冲高回落警告”和电子 / 计算机 / 通信合并的“科技股集体冲高回落警告”，口径和回测以 `docs/price_digits_v1.md` 为准。保留历史负结果明文披露（最高价是否对子在回测里没有带来差别；科技股合并警告回测方向不一致）；可按 §3–§4 纳入短线拥挤度客观观察，不作买卖建议。
- 市场页「小盘股流动性对照」（2026-12-10 口径，2026-12-20 公开合规修订）：显示中证1000 近 20 日涨跌及相对沪深300 的强弱和 250 日位置、中证1000 股指期权隐含波动率、IM 年化贴水、沪深 A 股跌停与跌超 7% 只数、成交额，并与 2024 年 1–2 月同一批读数并列，口径以 `docs/smallcap_liquidity_v1.md` 为准。保留“描述统计”徽章与样本局限明文说明（未做完整历史检验、只有一次可比事件）；可按 §3–§4 纳入小盘股流动性压力客观观察，不作买卖建议。
