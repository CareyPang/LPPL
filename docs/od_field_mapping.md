# Open Design 前端 ↔ LPPL 后端字段映射（v1，基于 frontend-for-LPPL.zip）

> 这份文档记录旧原型导入时的取舍。表内删除项针对该原型的实现和示意数据。新功能与共享适配层的开发遵循[前端数据契约](frontend_contract.md)及[协作规则](../frontend/AGENTS.md)。

## 0. 总结论

导出包不是"套在我们后端上的界面"，而是一套**自带的第二模型**：`engine.js` + `critical.js` + `fco-core.js`（自己的 38 窗口 LPPLS、比原文放宽的过滤、t_c 聚类、阶段机、底部 6 项、交易模拟），外加用这套模型预算的快照 `fco-snapshot.js`、`tape-snapshot.js`、`data-snapshot.js`（东方财富 2026-10-23）。`docs/api-contract.md` 描述的是 `CP.run` 的输出，不是我们的契约。

所以大部分字段不是"改名"问题，而是**换数据源 + 删掉后端没有证据的卡**。
（实测：代码里没有 `tcOffset`、`bubbleScore`、`bubbleProgress` 字样；`fco-core.js` 定义了 `tcDensity` 但页面未调用。违规点见 §3。）

标记：**✅ 有对应**（适配层改名）· **🟡 部分对应**（含义不同，按我们的口径显示）· **🔵 后端待补**（旧版待补数据）· **❌ 删除**（后端没有、按规则不能显示）

## 1. 字段映射（index.html / tv.html / mobile.html / ui.js 实际读取的字段）

| OD 字段 | OD 含义 | 我们的字段 | 处理 |
|---|---|---|---|
| `sym.label / code / isIndex / market` | 标的 | `symbol`、`name`；`catalog.json`（代码、名称、交易所、板块） | ✅ |
| `asof`、`latest` | 截止日 | `asof`；`latest` = 文件是 `<sym>_latest.json` | ✅ |
| `data.source / name / fetchError` | 数据来源 | `data_version`、`model_version` | ✅ |
| `bars[{date,open,high,low,close,volume}]`（含 T 之后） | K 线 | `price_history{dates[], close[]}`，近 756 日，**只到 as-of**，无 OHLV | 🔵 补 open/high/low/volume；T 之后的价格不提供（回放页用 `validation` 与回放文件） |
| `T`（下标） | 截止下标 | 无，用日期 | ✅ 适配层用 `dates.length-1` |
| `scan.total / nq / conf`（38 窗口单一尺度） | 窗口一致度 | `top.lppls_confidence.<6 档>` + `scale_evidence`；`top.indicators.<档>`（合格拟合数） | 🟡 换成六尺度显示 |
| `scan.fits[]` | 每窗口拟合参数 | `top.scenarios[].representative`（t1/t2/tc/m/ω/阻尼/振荡/曲线） | 🟡 只给每个情景的代表拟合 |
| `scan.clusters`、`rm.topW / altW`（t_c 聚类窗口，lo/hi 日期） | 见顶窗口 | `top.window{start,end,rule,evidence}`；`top.scenarios[]{share, q20_date, q80_date, q025_date, q975_date}`；`top.scale_windows[]` | 🟡 topW→`window`，altW→`scenarios[1]`，`conf`→`share`；不显示 `midDate`/`tc_mode_date` 当作单点日期 |
| `rm.level`（none/low/mid/high，阈 0.15/0.3） | 警报等级 | 无；有 `top.signal_status` + 证据徽章 | ❌ 删除自定阈值；显示 `signal_status` |
| `rm.topPx`（窗口中点 1σ 价格区间） | 见顶价位 | 无（契约禁止目标价） | ❌ |
| `rm.crash.depth/days`（q25/50/75，自身 zigzag） | 回落幅度/时间 | `top.drawdown_price.max_dd / days_to_trough`（q20/50/80）+ `n`、`bucket`、`a_share` | 🟡 改用我们的分位与 n，标"历史分位，不是预测" |
| `rm.crash.pxHi / pxLo / pxMid`、`botLoDate / botHiDate` | 回落价格区 / 底部日期 | `drawdown_price.valuation_floor.floor_band_points`（PE 地板带，仅上证/上证50/沪深300/中证500） | 🟡 价格区只能显示估值地板带；**底部日期删除**；前端不得用 max_dd×价格自己算点位 |
| `rm.crash.rebound`、`crash.wave2`（二波参考价） | 二波 | `top.second_wave{value:null, evidence:none}` | ❌ 显示"无有效预测"（W 卡未做） |
| `rm.stats.legs[]` | 历史回撤样本 | `drawdown_price.table`（按涨幅/时长分桶，每格 n、分位） | 🟡 画桶表，不画单条 legs |
| `rm.wellsBelow`（价格井） | 支撑位 | 研究层有，未进契约、无证据 | ❌ |
| `rm.sigma / hi60 / close` | 波动、60 日高 | `price_history` 可直接读收盘 | ✅ 只作图表辅助，不作信号 |
| `phase.k`（acc/accel/crit/crash/base/wave2） | 阶段机 | `regime_band{month,state,channel,rule}`（FCO 公开体制带，描述性）+ `top.signal_status` | ❌ 删阶段机；显示体制带 |
| `chk`（底部 6 项检查、pass） | 抄底条件 | `bottom.state_p / thrust_p`（`fail_i`，不显示）、`bottom.entry_rule`（`none`） | ❌ 显示"底部模型三段未通过 / 无证据"（B 卡做完后再接） |
| `tape[[T,total,nq,c0,c1]]` | 历史信号带 | 无 | 🔵 补 `<sym>_history.json`（每周 as-of 六档置信度 + 窗口，现有扫描导出，不新增模型） |
| `replay.peak / bottom / wave2 / topHit / firstSig` | 事后打分 | `validation[]{split,events,hit,false_alarm,brier,status,note}`；`sh000001_2007-10-12.json` / `_2015-06-12.json`（含 `movie`） | 🟡 回放只开放这两个日期；成绩用 `validation` |
| `replay.sim`（按计划操作净值、acts、ret vs bh、`CP.RULES`） | 交易策略回测 | 无（执行规则只有 dev_only 探索） | ❌ |
| `evalr.recall / precision / randPrecision / medErr` | 命中评估 | `validation[]` + `evidence_levels` | 🟡 |
| `/bench`、`CP.indexBench()`（s16/s19/s24 收益对比） | 策略收益 | 无 | ❌ |
| `/symbols?q=` | 搜索 | `catalog.json`（316 标的，前端本地过滤） | ✅ |
| `/health`、`ping()` | 健康检查 | 静态站无 | ❌ 或改为"数据日期 = asof" |

## 1.1 按尺度聚类区间

- `top.scale_clusters[scale][]` 是当前结果按该尺度单独聚类的区间，只含 `rank`、`share`、`n`、`n_scale`、`q20_date`、`q80_date`。`rank` 为 `main` 或 `secondary`；`share` 是该尺度簇内拟合数占该尺度合格拟合数的比例，不是概率。区间为簇内 t_c 的 20–80% 分位，不是顶部日期。无簇时为空数组；旧结果缺字段时前端可回退到 `scale_windows`。
- `frames[].clusters[scale][]` 是 `*_history.json` 的逐周对应字段，尺度仅含 `6-12m`、`12-24m`，字段和语义与 `top.scale_clusters` 相同。它独立于可选的历史 `scenarios` 字段导出。
- `*_history.json` 顶层 `scale_evidence` 使用与当前结果 `lppls_confidence.scale_evidence` 相同的 `SCALE_EVIDENCE`；目前 `6-12m`、`12-24m` 均为 `dev`。全局 `evidence` 仍为 `dev_only`。历史区间显示按尺度证据判定；旧文件缺少 `scale_evidence` 时回退到全局 `evidence`。

## 1.2 阶段与底分明细（`*_history.json`）

- `frames[].dd_52w`：当周收盘相对过去 52 周最高周收盘的回撤（负数）；不足 20 帧时为 `null`。
- `frames[].phase`：页面该显示哪一侧。`top` = 当周有 6–12 月顶部区间，或 `dd_52w > -0.12`；`pullback` = 回撤已达 12% 且没有顶部区间。这是事后确认，不是顶部预测；文案用“回落中”，不写“顶部已确认”。
- `frames[].bottom_detail`：回落中且估值已覆盖时的底分 V2 明细，含 `score`（0–100）、`version`（`v2`）、`dd_52w`、`erp_pct`、`pbn_pct`、`valuation`、`clearing`。底分 = 60%·`valuation` + 40%·`clearing`；`valuation` 低于 0.3 时 `score` 为 0，分项仍照实输出；`clearing` 从回撤 20% 起算、40% 满分。有顶部区间、回撤不足 12% 或估值未覆盖时无此字段。
- `frames[].fco_neg_intensity` = `score`/100；回落中但估值未覆盖时为 `null`（未评分），不在回落中时为 0；`bottom_factors` 为同一组分项（不含 `score`）；`bottom_first_alert_flag` = 底分 ≥ 60 且距上次事件 ≥ 12 周。
- `frames[].bottom_bar`：`green` = 底分 ≥ 60，画绿柱；`weak` = 0 < 底分 < 60，画灰柱并标“回落中 · 条件不足”；无此字段 = 不画。前端按此字段上色，不自行比较分数。
- 顶层 `score_version`（`bottom_v2`）：底分自己的版本号。底分不用 LPPLS 拟合，页面核对评分记录时按它比较，不因指数结果的 `model_version` 不同而拒用。
- 顶层 `bottom_score`：底分 V2 的规则（`version`、`green_min`、`weights`、`valuation_min`、`depth_range`）和事前登记的三段检验结果 `segments.dev|cal|test`（`lift_50w`、`old_lift_50w`、`relapse_24w`、`coverage`、`n_events`、`shift_p`）。登记与结果见 `docs/preregistration_bottom_score_v2.md`。校准段新旧底分结果相同；测试段只有一个下跌—反弹周期，各指数同涨同跌。
- 顶层 `phase_rule`：该指数开发段内“回撤首次达到 12%”之后的统计：`n_episodes`、`share_reaching_20pct`（最终回撤达到 20% 的比例）、`median_further_decline`（触发后再跌的中位数）。只作描述，样本数随 `n_episodes` 一并显示。

## 2. home.html

| OD 字段 | 我们的字段 | 处理 |
|---|---|---|
| `FCO_SNAP` 三尺度 s/m/l（7 窗口/档，自己的筛选） | `top.lppls_confidence` 六档（2-4w…2-6y） | 🟡 换成六档 |
| `FC.conf().comboTop / comboBot`（"本站合成规则，未校准"） | `top.combo["p0.1"/"p1"/"p10"]`（公开幂平均） | ❌ 删自定 combo，用我们的 |
| 负泡沫 `bot` 置信度 | `top.negative_bubble.signal_status`（只回放契约有数值） | 🟡 |
| 三大指数 | 我们 6 个 A 股指数 | ✅ |

## 3. 旧原型导入时移除的内容

- `app/engine.js`、`app/critical.js`、`app/fco-core.js`：前端模型，全部移除（含 `api.js` 的 `fallback` 回退到 `CP.run`）。
- `app/fco-snapshot.js`、`app/tape-snapshot.js`、`app/data-snapshot.js`：第二模型的输出与另一份行情，移除。
- 所有"按计划操作 / 净值 / 跑赢持有"、`topPx`、二波价、底部日期、阶段标签、`level` 阈值。
- `review.html`（V2588 框架评审）是静态文档，不读数据；建议不放进产品导航。
- `assets/` 解压 50 MB：只留页面实际用到的那组帧。

## 4. 接入方式

1. 使用共享适配层 [window.LPPL](../frontend/app/lppl-data.js)。现有入口包括 `LPPL.load`、`LPPL.replay`、`LPPL.catalog` 和 `LPPL.history`。
2. 原型导入时移除本地模型回退。缺数据时显示相应状态并保留可用内容。
3. 旧字段映射见上表。新增研究字段按[前端数据契约](frontend_contract.md)登记和展示。
4. 日线与历史记录分别核对 `price_history` 和 `<sym>_history.json`，按实际覆盖范围提供回放。
