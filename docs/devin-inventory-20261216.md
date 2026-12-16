# Devin 改动索引与复核范围

检索快照取到 #306。共 298 个 PR，按作者或 devin/ 分支筛出 263 个，其中 242 个已合并、17 个关闭未合并、4 个开放。表按标题归档，每项只列一次。PR 的状态和描述用来找线索，功能是否在站点可用还要核对代码和浏览器。

## 本轮优先复用

- #51、#79 已修复 #48 中多项计算与溯源问题。修复边界和复测见[本轮记录](./release-guard-review-20261216.md)。
- #158、#166 已有策略和预警评价。#243 的三条价位规则与 #279 的四条情景规则未通过相应检验。#252、#255、#256、#258、#272 已显示空仓与持有线索。后续对照要区分实际成交、给定规则的条件建议和验证结论。
- #303 宽度历史补数、#304 搜索规范化、#305 对数轴和十字线联动、#306 只读重试均在独立 PR 审查。不能把它们提前写成主线已上线。
- #292 属于另一作者的协作契约提案，与网站改动单独核对。

## 买卖条件、底分与策略回放（38）

| PR | 状态 | 主题 |
|---|---|---|
| [#6](https://github.com/CareyPang/LPPL/pull/6) | 已合并 | 开发段探索：报警后执行规则（止损/均线 vs 直接减仓；再入场）dev_only + 下一轮预登记草案（外部市场、负泡沫底部） |
| [#40](https://github.com/CareyPang/LPPL/pull/40) | 已合并 | 抄底面板（描述性）：个股页新增 dip 块 + 相似事件库 + 指数/ETF 环境日更 |
| [#41](https://github.com/CareyPang/LPPL/pull/41) | 已合并 | 主站个股页：逃顶（LPPLS 风险窗口 + 104 周回测）+ 抄底面板；t_c 情景区间标“未校准，仅供参考” |
| [#43](https://github.com/CareyPang/LPPL/pull/43) | 已合并 | 抄底面板：换成全量事件库（含退市股）+ 2019 年以后样本外检验结果（H1/H2/H3 未通过） |
| [#44](https://github.com/CareyPang/LPPL/pull/44) | 已合并 | 个股页重做：主站风格与字体、股票名称提示、逃顶/抄底分析摘要 |
| [#53](https://github.com/CareyPang/LPPL/pull/53) | 已合并 | 国家队 ETF 看板：29 只汇金重仓宽基 ETF 每日申赎估算 + 前十名持有人基准 + 中信期货股指持仓 |
| [#54](https://github.com/CareyPang/LPPL/pull/54) | 已合并 | 个股引擎精度计划 Phase 0–4：四指标基线、优化器/聚合对照、逃顶价格、抄底分型与 B9、前瞻日志硬化（研究 + 报告，不改判据；不合并待审） |
| [#64](https://github.com/CareyPang/LPPL/pull/64) | 未合并已关闭 | 个股页新增浏览器本地自选股：加入/移除，列表显示缓存结果的逃顶/抄底状态 |
| [#65](https://github.com/CareyPang/LPPL/pull/65) | 已合并 | 国家队看板：2026-06-30 机构持有结构（东财 F10）+ 单日异常大额申赎标记 |
| [#95](https://github.com/CareyPang/LPPL/pull/95) | 已合并 | 设计端 3/5：回测页双页签（情景区间 / 策略回测）+ 策略回放报告组件（未发布兜底）+ strategy JSON 契约（基于 #94） |
| [#151](https://github.com/CareyPang/LPPL/pull/151) | 已合并 | 市场页「龙虎榜复盘」：席位买入/卖出明细、机构与北向汇总（东财席位明细，盘后日更） |
| [#158](https://github.com/CareyPang/LPPL/pull/158) | 已合并 | 策略回测引擎 v1：T+1/涨跌停/手续费/次日开盘成交；顶部风险区（R-TR1）与 LPPLS 区间（R-LC1）退出规则，开发段选参、检验段只测一次 |
| [#163](https://github.com/CareyPang/LPPL/pull/163) | 已合并 | 依赖：akshare 限定 &lt;1.20.44，修复日更策略回放取数失败 |
| [#188](https://github.com/CareyPang/LPPL/pull/188) | 已合并 | 研究：底分分档、三定律阈值、分批建仓与底部价格定位回测（开发选阈值、校准检验、测试只报告，附随机基准） |
| [#189](https://github.com/CareyPang/LPPL/pull/189) | 已合并 | 研究：底部修复评分 V2 价格分日频检验（对比现有底分、简单止跌基准与随机回撤日） |
| [#190](https://github.com/CareyPang/LPPL/pull/190) | 已合并 | 底部面板按回测结果收口：只按底分分档（&lt;30 暂不进场 / 30–49 底部观察 / ≥50 底部附近），去掉仓位建议，锁定颜色按当日可见，附分档检验表 |
| [#202](https://github.com/CareyPang/LPPL/pull/202) | 已合并 | 绿柱只在底分 ≥50 时显示；20–49 分改灰柱“回落中 · 条件不足”；历史帧新增阶段与底分明细 |
| [#203](https://github.com/CareyPang/LPPL/pull/203) | 已合并 | 研究：底分 V2 预登记与三段检验（估值必要条件 + 深跌，门槛 60），测试段通过；不改线上底分 |
| [#204](https://github.com/CareyPang/LPPL/pull/204) | 已合并 | 线上底分换成 V2：估值 60% + 回撤深度 40%，绿柱门槛 60（叠在 #203 上） |
| [#205](https://github.com/CareyPang/LPPL/pull/205) | 已合并 | 回测并进指数页：完整历史图 + 预警/底分记录页签；导航改为“方法与证据”；指数页行情工具 |
| [#207](https://github.com/CareyPang/LPPL/pull/207) | 已合并 | 指数页：补齐早期底分事件收益、重算说明、12–24 月档帧的绿柱、KDJ 的 J 值范围 |
| [#209](https://github.com/CareyPang/LPPL/pull/209) | 已合并 | 研究：宽度买卖候选预登记检验（2014–2021），买入样本不足、卖出全部未通过；不改网站 |
| [#217](https://github.com/CareyPang/LPPL/pull/217) | 已合并 | 研究：底分候选“破净率单项”预登记检验，开发段无更优候选；不改线上底分 |
| [#221](https://github.com/CareyPang/LPPL/pull/221) | 已合并 | 个股页：更新分析被后台复用时给出反馈，无聚类 / 无底分写清楚；市场页宽度卡片上移 |
| [#232](https://github.com/CareyPang/LPPL/pull/232) | 已合并 | 市场页：时间写北京时间、快讯默认 20 条可展开、指数表现日期只写一次；指数页标题与行情条“底分”标签 |
| [#234](https://github.com/CareyPang/LPPL/pull/234) | 已合并 | 宽基ETF 页：页顶加板块跳转；ETF 明细里逐行重复的机构持有说明改为表下写一次 |
| [#236](https://github.com/CareyPang/LPPL/pull/236) | 已合并 | 指数页：结论先讲顶部状态，底分放进说明；研究判断面板顶部区间排在底分前 |
| [#238](https://github.com/CareyPang/LPPL/pull/238) | 已合并 | 底分为 0 时写明原因：估值未达门槛 / 未回落，不评分（不改分数与门槛） |
| [#241](https://github.com/CareyPang/LPPL/pull/241) | 已合并 | 预登记：价位规则（回踩 / 突破 / 反弹减仓）检验；前端规则登记“行情位置”例外（只有文档，未跑数据） |
| [#243](https://github.com/CareyPang/LPPL/pull/243) | 已合并 | 研究：价位规则（回踩 / 突破 / 反弹减仓）预登记检验结果——测试段三条均未通过；不改网站 |
| [#246](https://github.com/CareyPang/LPPL/pull/246) | 已合并 | 个股页：新增“行情位置”板块（前高前低与均线价位、登记规则触发价位、成本与仓位计算） |
| [#248](https://github.com/CareyPang/LPPL/pull/248) | 已合并 | 首页汇总区分“待更新”与“没有聚类”；策略回放分开显示读取中 / 未发布 / 读取失败 |
| [#252](https://github.com/CareyPang/LPPL/pull/252) | 已合并 | 个股页：三行结论下加“空仓看什么 / 持有看什么”两栏，逐尺度写明有区间 / 算过没有 / 没有计算 |
| [#255](https://github.com/CareyPang/LPPL/pull/255) | 已合并 | 查标的页：第一屏显示三行结论和“空仓看什么 / 持有看什么”两栏（与完整图表页同一份文字） |
| [#256](https://github.com/CareyPang/LPPL/pull/256) | 已合并 | 指数页与指数历史回放：结论下加“空仓看什么 / 持有看什么”两栏 |
| [#258](https://github.com/CareyPang/LPPL/pull/258) | 已合并 | 指数页：新增“条件清单”（空仓 / 持有各看几条、现在满足几条、历史频率、证据等级） |
| [#260](https://github.com/CareyPang/LPPL/pull/260) | 已合并 | 查标的页：查到股票后结论排最前；首页：没有顶部区间时换成各指数收盘、涨跌、回撤和底分 |
| [#272](https://github.com/CareyPang/LPPL/pull/272) | 已合并 | 个股页：“空仓看什么 / 持有看什么”直接写出价位和条件，止跌检查写明每项怎样才算通过 |

## 图表、交互与导航（80）

| PR | 状态 | 主题 |
|---|---|---|
| [#3](https://github.com/CareyPang/LPPL/pull/3) | 已合并 | 工作台：多资产扫描备用数据链（腾讯限流）+ 2026-10-28 契约/报告重导 |
| [#7](https://github.com/CareyPang/LPPL/pull/7) | 已合并 | 用户指南：报警确认结束前不建议重新加仓（dev_only 探索结论） |
| [#11](https://github.com/CareyPang/LPPL/pull/11) | 已合并 | FCO 补齐 A：F03 资产目录/搜索 + F06 六尺度选择器与正/负方向切换 |
| [#17](https://github.com/CareyPang/LPPL/pull/17) | 已合并 | 前端整合：Open Design 主页 + 终端接入后端静态 JSON + 回测页（旧站移至 /lab/） |
| [#60](https://github.com/CareyPang/LPPL/pull/60) | 已合并 | A 股事件日历：未来 30 日解禁、除权除息，近 30 日业绩预告（市场页 + 个股页“近期事件”） |
| [#62](https://github.com/CareyPang/LPPL/pull/62) | 未合并已关闭 | 个股页顶部新增后复权日 K 线与成交量（60/120/250/全部，悬停看当日 OHLCV） |
| [#72](https://github.com/CareyPang/LPPL/pull/72) | 未合并已关闭 | 个股页浏览器本地自选股（#64 改到 #67 上）：只读已发布结果，不触发新计算 |
| [#84](https://github.com/CareyPang/LPPL/pull/84) | 已合并 | 蓝白首页上线（od/nav-tabs）+ 手机端修复：日期滑块读数、K 线双指缩放、热力图点按、更新记录改读静态数据 |
| [#85](https://github.com/CareyPang/LPPL/pull/85) | 已合并 | 个股页与顶栏搜索：股票名称 / 拼音首字母 / 代码前缀候选（全 A 股清单日更） |
| [#90](https://github.com/CareyPang/LPPL/pull/90) | 已合并 | 科创50（sh000688）加入指数日更：workflow / 过期检查 / 前端指数清单 / 目录 + 11-13 种子结果 |
| [#92](https://github.com/CareyPang/LPPL/pull/92) | 已合并 | 通用回看：任选 7 个站点指数 + 任意交易日的 as-of 现算（index_replay 工作流 + Worker /replay + 图表页轮询，结果存 stock-results） |
| [#93](https://github.com/CareyPang/LPPL/pull/93) | 已合并 | 设计端 1/5：全站导航（首页/图表/市场/回测/标的）+ 居中搜索弹窗 + 全局 ☆ 自选抽屉 + 子页签下划线与「更多 ▾」 |
| [#94](https://github.com/CareyPang/LPPL/pull/94) | 已合并 | 设计端 2/5：标的目录（317 标的活表格）+ 标的页吸顶头部与页签（基于 #93） |
| [#96](https://github.com/CareyPang/LPPL/pull/96) | 已合并 | 设计端 4/5：首页升级 — 首屏搜索框、指数面板「指数 / 我的自选」切换、「查看全部 ›」、「最近更新」提示条（基于 #95） |
| [#97](https://github.com/CareyPang/LPPL/pull/97) | 已合并 | 设计端 5/5：全站 390 宽复核 — 图表页头部不再撑宽页面、目录表格隐藏标签不再越界（基于 #96） |
| [#98](https://github.com/CareyPang/LPPL/pull/98) | 已合并 | 实时报价：Worker GET /quote（腾讯行情，60 秒缓存）+ 标的页头部盘中价 + 自选抽屉实时行情（与模型收盘价分开标注） |
| [#101](https://github.com/CareyPang/LPPL/pull/101) | 已合并 | 首页指数面板与「我的自选」：优先显示腾讯实时价（不复权，不参与模型），取不到时回退日更收盘 |
| [#108](https://github.com/CareyPang/LPPL/pull/108) | 已合并 | 体验报告第一批：分开标报价时间与模型截止日、个股主价改为成交价、无合格拟合写明“分析已完成”、K 线滚轮不再劫持页面 |
| [#109](https://github.com/CareyPang/LPPL/pull/109) | 已合并 | 市场页新增「成长监控」页签：核心条件满足 N/3 + 成长相对强弱确认项（工作日日更，仅描述） |
| [#112](https://github.com/CareyPang/LPPL/pull/112) | 已合并 | 未来交易日日期换算扣除 A 股休市日（后端 _to_cal + 前端 dateAt/idxOf） |
| [#113](https://github.com/CareyPang/LPPL/pull/113) | 已合并 | 图表页：六尺度情景区间选择条 + 主图区间联动 + 历史背景折叠（基于 #112） |
| [#115](https://github.com/CareyPang/LPPL/pull/115) | 已合并 | 个股页：主 K 线叠加情景区间 + 六尺度选择条联动（未来交易日只留空位，不画行情） |
| [#116](https://github.com/CareyPang/LPPL/pull/116) | 已合并 | 个股页事件：「图上查看」只移动 K 线；「回到当时」跳到最近一周历史补算（不画补算截止日以后的行情） |
| [#118](https://github.com/CareyPang/LPPL/pull/118) | 未合并已关闭 | 图表库对比试验页：现有个股 K 线 vs Lightweight Charts 5.2.1（不链入导航，不改线上图表） |
| [#119](https://github.com/CareyPang/LPPL/pull/119) | 已合并 | 市场页：快讯前置到事件日历之前（区块顺序 + 子页签顺序） |
| [#120](https://github.com/CareyPang/LPPL/pull/120) | 已合并 | 顶部聚类时间：按尺度导出主簇/次级簇，个股页、指数页、回测页改为展示聚类区间 |
| [#121](https://github.com/CareyPang/LPPL/pull/121) | 已合并 | 个股页：切换股票时清空上一只股票的事件并按新代码重载（#116 复审跟进） |
| [#123](https://github.com/CareyPang/LPPL/pull/123) | 已合并 | 研究助手（DeepSeek）：Worker POST /ai 流式接口 + 个股/图表/回测/市场页侧栏对话框与常用问题 |
| [#126](https://github.com/CareyPang/LPPL/pull/126) | 已合并 | 体验改进：今日摘要、自选相关快讯、新快讯提示、缺数据原因分开、目录返回恢复、主簇变化行 |
| [#129](https://github.com/CareyPang/LPPL/pull/129) | 已合并 | 研究助手入口更醒目 + 顶栏搜索框加宽（聚类区间旁“问研究助手”） |
| [#130](https://github.com/CareyPang/LPPL/pull/130) | 已合并 | 图表迁移第 1 步：锁定 Lightweight Charts 5.2.1 + 官方插件，共用图表组件 LPPLChart，新旧对照页（不接入线上页面） |
| [#131](https://github.com/CareyPang/LPPL/pull/131) | 已合并 | 图表迁移第 2 步：任意资产的完整图表页 chart.html（指数与个股共用新图表，只读已发布结果） |
| [#134](https://github.com/CareyPang/LPPL/pull/134) | 已合并 | CI 新增浏览器冒烟测试：首页、个股、指数、回测、市场、工具 主流程（Playwright，离线 fixture） |
| [#135](https://github.com/CareyPang/LPPL/pull/135) | 未合并已关闭 | 指数页手机 390 宽不再横向溢出：顶栏右侧控件在 ≤520px 换到第二行 |
| [#136](https://github.com/CareyPang/LPPL/pull/136) | 已合并 | 研究助手 Worker：/ai 接受首页（home）和工具页（tools） |
| [#137](https://github.com/CareyPang/LPPL/pull/137) | 已合并 | 整站导航改为 5 个入口：左侧导航目录 + 研究助手常驻左栏（首页 / 标的 / 市场 / 历史检验 / 工具） |
| [#138](https://github.com/CareyPang/LPPL/pull/138) | 已合并 | 历史检验：三段验证从指数页移到回测页第三个视图，加白话说明；证据标签旁加“证据等级是什么？” |
| [#139](https://github.com/CareyPang/LPPL/pull/139) | 已合并 | 首页研究助手加开关，默认关闭（宽屏不再默认占左侧 340px） |
| [#140](https://github.com/CareyPang/LPPL/pull/140) | 已合并 | 首页指数缩略图：统一纵轴（起点归零涨跌幅）+ 1月/3月/1年 切换 |
| [#142](https://github.com/CareyPang/LPPL/pull/142) | 已合并 | 完整图表：支持历史截止日 asof、无模型结果也能看行情；研究助手各页可开关；证据栏按容器宽度折叠 |
| [#145](https://github.com/CareyPang/LPPL/pull/145) | 已合并 | 个人研究工作台（#144）接入主线：统一空状态口径、共用 5 入口导航、移除提交的截图 |
| [#147](https://github.com/CareyPang/LPPL/pull/147) | 已合并 | 完整图表画线工具：趋势线/水平线/矩形/文字/斐波那契，本机保存，历史视图默认隐藏，截图默认不含标注 |
| [#148](https://github.com/CareyPang/LPPL/pull/148) | 已合并 | 导航与页面标题：“国家队ETF”改名为“宽基ETF” |
| [#152](https://github.com/CareyPang/LPPL/pull/152) | 已合并 | e2e：工作台→完整图表回放用例改为显式进入 2025-05-23 回放（当前结果链接不带 asof） |
| [#153](https://github.com/CareyPang/LPPL/pull/153) | 已合并 | 画线工具：跨标签页保存不再复活已删画线；删除编辑中的文字标注时关闭编辑框 |
| [#160](https://github.com/CareyPang/LPPL/pull/160) | 已合并 | 个股完整图表：按需分钟线（30/60 分钟）+ OBV 副图与顶底背离标注（Worker /kline 单只股票，新浪为主、腾讯备用） |
| [#164](https://github.com/CareyPang/LPPL/pull/164) | 已合并 | 去掉网站上的开发过程文字和“不是预测”类声明；研究助手可给出预测性判断 |
| [#185](https://github.com/CareyPang/LPPL/pull/185) | 已合并 | 市场页子页签改为 5 组 + 宽基ETF 入口；证据标签中文化、研究助手默认收起、数据延迟提示折叠 |
| [#195](https://github.com/CareyPang/LPPL/pull/195) | 已合并 | 仓库瘦身：删除未使用的滚动帧首页及素材、配图原图 png（约 65MB、853 个文件） |
| [#198](https://github.com/CareyPang/LPPL/pull/198) | 已合并 | 个股回放：锁定颜色只按当日可见；图表切换尺度不再重置视口 |
| [#210](https://github.com/CareyPang/LPPL/pull/210) | 已合并 | 首页改版：TradingView 式浅色首页（今日结论、上证全历史主图、侧栏历史回放） |
| [#211](https://github.com/CareyPang/LPPL/pull/211) | 已合并 | 首页：标题改为“A 股泡沫监测”、文案改写；指数圆标改用交易所标志与数字标 |
| [#219](https://github.com/CareyPang/LPPL/pull/219) | 已合并 | 指数页与个股页精简：图表控件收成菜单，成交量下方加 MACD / RSI / KDJ 副图 |
| [#227](https://github.com/CareyPang/LPPL/pull/227) | 已合并 | 首页：新增“当前顶部区间”表，主按钮不再直接跳到历史三段验证 |
| [#228](https://github.com/CareyPang/LPPL/pull/228) | 已合并 | 个股页：分析与历史回放任务显示进度条、已等待时间和通常耗时 |
| [#230](https://github.com/CareyPang/LPPL/pull/230) | 已合并 | 首页：每日结果新出现顶部聚类时，页顶红色提示并在“当前顶部区间”表里标出 |
| [#233](https://github.com/CareyPang/LPPL/pull/233) | 已合并 | 宽基ETF 页：份额图日期标签不再互相压住、ETF 明细行高收紧；个股页断网报错改中文 |
| [#235](https://github.com/CareyPang/LPPL/pull/235) | 已合并 | 首页：新增“市场状态”一行（上涨占比、站上 20 日线占比、破净占比分位、股债利差分位） |
| [#237](https://github.com/CareyPang/LPPL/pull/237) | 已合并 | 删掉英文装饰小标题；9–10.5 像素的界面小字统一提到 12 像素 |
| [#239](https://github.com/CareyPang/LPPL/pull/239) | 已合并 | 指数页：尺度格子只显示 6–12 月和 12–24 月，其余收进“更多尺度” |
| [#240](https://github.com/CareyPang/LPPL/pull/240) | 已合并 | 指数页：“顶部聚类时间”只单列 6–12 月和 12–24 月，其余没有区间的尺度合并成一行 |
| [#242](https://github.com/CareyPang/LPPL/pull/242) | 已合并 | 指数页：新增“ETF 期权持仓”面板（各行权价持仓、认沽认购比、平值隐含波动率） |
| [#249](https://github.com/CareyPang/LPPL/pull/249) | 已合并 | 个股页：第一屏三行结论、不再请求个股评分记录、历史回放汇总、时间尺度收成按钮 |
| [#250](https://github.com/CareyPang/LPPL/pull/250) | 已合并 | 图表页：画线工具（趋势线、斐波那契等）只在全屏图表里显示 |
| [#253](https://github.com/CareyPang/LPPL/pull/253) | 已合并 | 个股页：新增“微观分析”按钮（成交量、OBV、分钟线净买比例、VPIN、方向熵；描述统计，默认收起） |
| [#259](https://github.com/CareyPang/LPPL/pull/259) | 已合并 | 指数页：新增“行情位置”（只列前高、前低、均线点位）；回放时行情条注明是最新行情 |
| [#261](https://github.com/CareyPang/LPPL/pull/261) | 已合并 | 指数页：结论改白话；手机宽度结论排在图表前 |
| [#262](https://github.com/CareyPang/LPPL/pull/262) | 已合并 | 左侧栏：屏幕不够高时整栏滚动，导航不再压住“历史回放”和帮助链接 |
| [#263](https://github.com/CareyPang/LPPL/pull/263) | 已合并 | 个股页：前高写明是近一年最高收盘；没有数据的检查项合成一句；内部字样改白话 |
| [#266](https://github.com/CareyPang/LPPL/pull/266) | 已合并 | 查标的页：目录并入个股库全部股票；示例股票先放最近看过的；手机宽度隐藏 Ctrl K |
| [#268](https://github.com/CareyPang/LPPL/pull/268) | 已合并 | 标的目录：补上中证500 成分股，“所属指数 · 中证500”不再是空的 |
| [#274](https://github.com/CareyPang/LPPL/pull/274) | 已合并 | 个股页：R1 / R2 / R3 规则表上方写明每条规则的条件和“本股历史”“未通过”的含义 |
| [#275](https://github.com/CareyPang/LPPL/pull/275) | 已合并 | 个股页：没有历史回放时写明“还没有计算”，不是过去没有出现过顶部区间 |
| [#278](https://github.com/CareyPang/LPPL/pull/278) | 已合并 | 市场页：盘口数字单独开页签；“还剩几日”改为“观察期还剩 N 个交易日” |
| [#279](https://github.com/CareyPang/LPPL/pull/279) | 已合并 | 个股页：当前情况与几种走法（区间位置、日线中枢、历史统计）；H1–H4 四条规则判定段未通过 |
| [#281](https://github.com/CareyPang/LPPL/pull/281) | 已合并 | 盘口数字：名单默认显示全部状态，可查找；点一行展开日 K 线并定位到那根 K 线；保留天数放长 |
| [#301](https://github.com/CareyPang/LPPL/pull/301) | 已合并 | 盘口数字：对子顶 / 对子底不再要求创新高（新低）和 CCI，两项改成名单上的筛选按钮 |
| [#302](https://github.com/CareyPang/LPPL/pull/302) | 已合并 | 盘口数字：冲高回落警告里的股票名可点开 K 线，名单内上一只 / 下一只和键盘左右键切换 |
| [#304](https://github.com/CareyPang/LPPL/pull/304) | 开放 | 个股搜索：代码输入规范化（全角数字、sh/sz/bj 前缀、.SH/.SZ/.BJ 后缀、代码内空格） |
| [#305](https://github.com/CareyPang/LPPL/pull/305) | 开放 | 图表：对数坐标切换；个股 K 线与后复权历史图十字光标按日期联动 |

## 市场、全球与事件（49）

| PR | 状态 | 主题 |
|---|---|---|
| [#24](https://github.com/CareyPang/LPPL/pull/24) | 已合并 | 市场背景数据层：板块资金流 / 涨停池 / 北向成交额 / 中证估值 / 两融（descriptive）+ 修复深交所两融单位 |
| [#31](https://github.com/CareyPang/LPPL/pull/31) | 已合并 | 市场背景页 market.html：板块资金流热力图 / 涨停情绪 / 北向 / 两融 / 估值（descriptive） |
| [#33](https://github.com/CareyPang/LPPL/pull/33) | 已合并 | 市场背景：板块资金流新浪回退（东财 502 时） |
| [#45](https://github.com/CareyPang/LPPL/pull/45) | 已合并 | 个股名称：名称表缺失时从腾讯行情取名称 |
| [#52](https://github.com/CareyPang/LPPL/pull/52) | 已合并 | 市场页复盘补全：板块强度、市场情绪、连板天梯、强势股与人气、盘后龙虎榜、快讯 + 市场数据日更 |
| [#56](https://github.com/CareyPang/LPPL/pull/56) | 已合并 | 板块强度：东财 clist 502 / 非 JSON 时依次回退 push2delay → 新浪概念板块 |
| [#58](https://github.com/CareyPang/LPPL/pull/58) | 已合并 | 市场数据源修复：两融单日失败不拖垮整份、地域板块降级说明、资金流历史在新浪快照下改用参考板块 |
| [#59](https://github.com/CareyPang/LPPL/pull/59) | 已合并 | 市场页新增全球宏观：美债收益率曲线、SOFR/EFFR、美联储 H.10 汇率（只用官方源）+ 工作日日更 |
| [#61](https://github.com/CareyPang/LPPL/pull/61) | 已合并 | 市场页新增异动提醒（离交易所异常波动标准还差多少）与板块 5/10/20 日区间统计 |
| [#73](https://github.com/CareyPang/LPPL/pull/73) | 已合并 | 市场页新增底部区间信号：股债利差 + 破净股占比（descriptive，历史回测） |
| [#75](https://github.com/CareyPang/LPPL/pull/75) | 已合并 | 市场页新增“数据更新状态”：各日更数据的日期、生成时间、滞后天数、失败来源 |
| [#76](https://github.com/CareyPang/LPPL/pull/76) | 已合并 | 日更数据按“最近已收盘交易日”标日期；国家队 ETF 接续上一份快照，深交所失败时沿用旧份额并标注 |
| [#80](https://github.com/CareyPang/LPPL/pull/80) | 已合并 | 市场复盘：东财地域板块失败时回退新浪（省份成分 × 全市场个股资金流聚合） |
| [#81](https://github.com/CareyPang/LPPL/pull/81) | 已合并 | W8：日更失败自动开 Issue、每日数据过期检查、市场页延迟横幅 |
| [#86](https://github.com/CareyPang/LPPL/pull/86) | 已合并 | 市场页对标开盘啦：11 档涨跌分布、量能对比前一交易日、涨停分板/炸板/跌停明细、热力图下资金榜 |
| [#87](https://github.com/CareyPang/LPPL/pull/87) | 已合并 | 市场页快讯实时化：Worker GET /news（财联社+东财，60 秒缓存）+ 页面 60 秒轮询，失败回退日更快照 |
| [#91](https://github.com/CareyPang/LPPL/pull/91) | 已合并 | 市场页快讯重排：双源合并时间流、按日分组、相对时间 + 来源标签、同题去重、来源筛选（保留 60 秒实时刷新） |
| [#114](https://github.com/CareyPang/LPPL/pull/114) | 已合并 | 日更数据改为只追加的版本记录：市场/异动/底部信号/区间/事件/宏观/ETF/成长监控不再覆盖旧版本 |
| [#149](https://github.com/CareyPang/LPPL/pull/149) | 已合并 | 市场页「宽度与资金」面板（红盘率/P20-P250/MCL/TRIN/股指期货升贴水）+ 涨停情绪、连板天梯配色 |
| [#150](https://github.com/CareyPang/LPPL/pull/150) | 已合并 | 日更提前到收盘后：Worker 定时 15:45 起（指数/市场 15:45，宽度 16:30，升贴水 16:45，龙虎榜 17:30，补跑 19:00） |
| [#154](https://github.com/CareyPang/LPPL/pull/154) | 已合并 | 市场页「顶部风险区」：集中度≥30%、融资余额与指数位置 252 日分位、宽度回落（辅助）+ 历史触发时段 |
| [#155](https://github.com/CareyPang/LPPL/pull/155) | 已合并 | 龙虎榜游资别名：117 个营业部按公开对照表标注游资名，附来源链接 |
| [#206](https://github.com/CareyPang/LPPL/pull/206) | 已合并 | 市场页宽度状态解释：每日状态 + 顶/底背离、极端超卖/过热标记（只作状态描述） |
| [#208](https://github.com/CareyPang/LPPL/pull/208) | 已合并 | 宽度状态：“恐慌出清 · 高位首跌”改名为“恐慌出清 · 指数未破位”（条件不变） |
| [#212](https://github.com/CareyPang/LPPL/pull/212) | 已合并 | 宽基ETF：份额与规模图；份额抓取断连重试，缺口日自动重抓 |
| [#213](https://github.com/CareyPang/LPPL/pull/213) | 已合并 | 宽基ETF：披露持仓已被更新一期报告取代时标为“已过期”，不再按现价算持仓市值 |
| [#214](https://github.com/CareyPang/LPPL/pull/214) | 已合并 | 宽基ETF：份额与规模图延长到 2020 年（一次性归档），份额折算日不计申赎估算 |
| [#218](https://github.com/CareyPang/LPPL/pull/218) | 已合并 | 市场页：TRIN 读数悬停 / 点按显示涨跌家数与成交额拆解 |
| [#220](https://github.com/CareyPang/LPPL/pull/220) | 已合并 | 宽基ETF：新增“期指席位与基差”面板（当日读数、近 60 日图、登记检验的历史次数） |
| [#222](https://github.com/CareyPang/LPPL/pull/222) | 已合并 | 宽基ETF：每日净流入与累计图、分类每日净流入热力表、当日成交额与占比 |
| [#223](https://github.com/CareyPang/LPPL/pull/223) | 已合并 | 宽基ETF：新增“ETF 融资余额”按分类汇总（沪深交易所融资融券明细） |
| [#225](https://github.com/CareyPang/LPPL/pull/225) | 已合并 | 宽基ETF页：新增“主题 ETF 成交额”（11 个主题各一只，腾讯收盘行情，逐日累积） |
| [#226](https://github.com/CareyPang/LPPL/pull/226) | 已合并 | 市场页宏观：新增 CFTC 持仓（COT）描述性面板（黄金、纳指、标普、10 年美债、美元指数） |
| [#264](https://github.com/CareyPang/LPPL/pull/264) | 已合并 | 市场页宽度状态：最近 20 日状态和标记记录默认展开，最近 20 日排在数字格子前面 |
| [#265](https://github.com/CareyPang/LPPL/pull/265) | 已合并 | 宽基 ETF 页：份额图叠加上证指数，新增“全部宽基 ETF 合计”和第三方看板链接 |
| [#267](https://github.com/CareyPang/LPPL/pull/267) | 已合并 | 市场页宽度状态：“恐慌出清”三种改用描述性名称，状态和标记旁写明之后涨跌的检验结论 |
| [#270](https://github.com/CareyPang/LPPL/pull/270) | 已合并 | 宽基 ETF 页：份额与指数背离度（先登记后检验，两个方向都未通过，只作描述统计） |
| [#271](https://github.com/CareyPang/LPPL/pull/271) | 已合并 | 宽基 ETF 页：每分钟成交额存档，对照此前同一分钟均值（描述统计，只在收盘后更新） |
| [#273](https://github.com/CareyPang/LPPL/pull/273) | 已合并 | 市场页：新增“盘口数字”（对子顶 / 对子底名单、行业分布、行业集体新高报警；描述统计，每日收盘后更新） |
| [#276](https://github.com/CareyPang/LPPL/pull/276) | 已合并 | 盘口数字：行业报警可点开创新高名单；加概念板块记录（光模块 / 存储芯片 / CPO）；回测脚本入库 |
| [#277](https://github.com/CareyPang/LPPL/pull/277) | 已合并 | 盘口数字：概念不再固定为光模块 / 存储 / CPO，按对子顶 / 对子底只数给全部概念板块排名 |
| [#282](https://github.com/CareyPang/LPPL/pull/282) | 已合并 | 全球宏观：四个转折信号对照表，状态变化时新建提醒（未经检验） |
| [#285](https://github.com/CareyPang/LPPL/pull/285) | 已合并 | 盘口数字：新增“当日最高价对子（不要求新高）”名单和行业集体冲高回落警告 |
| [#286](https://github.com/CareyPang/LPPL/pull/286) | 已合并 | 盘口数字：电子、计算机、通信合并成一条“科技股集体冲高回落警告” |
| [#288](https://github.com/CareyPang/LPPL/pull/288) | 已合并 | 全球宏观：四个转折信号变成“部分符合”时也新建提醒 |
| [#289](https://github.com/CareyPang/LPPL/pull/289) | 已合并 | 市场页：新增小盘股流动性对照表（中证1000 隐含波动率、IM 贴水、跌停只数，对照 2024 年 1–2 月；未经检验） |
| [#290](https://github.com/CareyPang/LPPL/pull/290) | 已合并 | 研究：短线情绪、连板高度、龙头 / 中军 / 跟风次日买入 1–5 日，7 个主检验无一可参与 |
| [#300](https://github.com/CareyPang/LPPL/pull/300) | 已合并 | 研究：港股背景数据存档（估值、股息率与美债收益率之差、南向资金），写明来源和最早日期；不进页面 |
| [#303](https://github.com/CareyPang/LPPL/pull/303) | 开放 | 研究：全市场宽度历史补数 v1（新高新低、站上均线、涨跌与成交结构、EMA、期货基差、融资），只存档 |

## 数据、计算与交付（45）

| PR | 状态 | 主题 |
|---|---|---|
| [#1](https://github.com/CareyPang/LPPL/pull/1) | 已合并 | 研究层：数据/标签/阶梯 + LPPLS v2 原版复现（多尺度置信度、情景聚类、FBE 评价）与开发段结果 |
| [#5](https://github.com/CareyPang/LPPL/pull/5) | 已合并 | GitHub Pages：main 的 web/ 自动发布 |
| [#10](https://github.com/CareyPang/LPPL/pull/10) | 已合并 | Round 2 §2.0：外部市场数据冻结（恒生/标普500/纳指100/日经225，Yahoo 日线）——只冻结不评价 |
| [#15](https://github.com/CareyPang/LPPL/pull/15) | 已合并 | 教育页数据源同步：daily_update.sh 复制 user_guide.md → web/mock/guide.md + CI 一致性校验（#14 Review 跟进） |
| [#19](https://github.com/CareyPang/LPPL/pull/19) | 已合并 | 修复 PR #17 审查的 3 个问题：空值显示 0%、回测漏标最后确认顶、加载失败残留旧图 |
| [#23](https://github.com/CareyPang/LPPL/pull/23) | 已合并 | 个股引擎：任意 A 股代码 → 后复权取数 → LPPLS v2 当前预测 + 104 周历史参考（research_candidate） |
| [#25](https://github.com/CareyPang/LPPL/pull/25) | 已合并 | 按需个股计算：GitHub Actions stock_query → stock-results 分支 → Pages（叠在 #23 上） |
| [#27](https://github.com/CareyPang/LPPL/pull/27) | 已合并 | stock_nightly：固定截止日分片预算沪深300 + 成分股广度（descriptive）+ 批量发布到 stock-results（叠在 #25 上） |
| [#28](https://github.com/CareyPang/LPPL/pull/28) | 已合并 | 个股引擎数学审计：修 grid_profile 窗内 t_c 网格与 _to_cal 日历截断 + 文献综述 + 审计报告（不合并） |
| [#29](https://github.com/CareyPang/LPPL/pull/29) | 已合并 | 公开个股查询入口：Cloudflare Worker 队列 + stock.html 自动排队/轮询（Worker 待部署） |
| [#30](https://github.com/CareyPang/LPPL/pull/30) | 已合并 | 个股引擎 WP0 收尾 + WP1 零假设误报率标定 + §20 开发段 _g2 重扫工作流（待审） |
| [#32](https://github.com/CareyPang/LPPL/pull/32) | 已合并 | stock_nightly：加中证500 成分股夜间预算（18:40，10 片）+ 广度按所属指数 |
| [#35](https://github.com/CareyPang/LPPL/pull/35) | 未合并已关闭 | 公开查询：轮询上限 15→40 分钟 + 首次计算耗时提示 |
| [#37](https://github.com/CareyPang/LPPL/pull/37) | 已合并 | 公开查询两阶段：当前结果约 1–2 分钟先发布，104 周历史回测后台补上 |
| [#42](https://github.com/CareyPang/LPPL/pull/42) | 已合并 | dip_env：上交所份额接口 403 时降级并沿用上次快照，不再整任务失败 |
| [#51](https://github.com/CareyPang/LPPL/pull/51) | 已合并 | Issue #48 PR-A：H3 未知体制、面板成熟门、拟合缓存版本、Markov 缓存绑定（只修实现，不改判定） |
| [#55](https://github.com/CareyPang/LPPL/pull/55) | 已合并 | 预登记 §22 Q3（窗口级循环平移零对照）：草案 + 合成门通过（box、α=0.10、无 f*）+ §20.1 _g3 登记 + 开发段重扫开关/工作流/评价脚本（不合并待审） |
| [#69](https://github.com/CareyPang/LPPL/pull/69) | 已合并 | Phase 4：forward_log_seal.yml 工作日定时封存前瞻日志并提交 forward_log/ 到 main（恢复自 2026-10-30 起停更的前瞻日志；不合并待审） |
| [#70](https://github.com/CareyPang/LPPL/pull/70) | 未合并已关闭 | #57 拆分改到 #67 上：代表解按 SSE 选、窗口去重、个股价格快照封存、覆盖清单生成器 |
| [#71](https://github.com/CareyPang/LPPL/pull/71) | 未合并已关闭 | #68 C1/C2：收盘后已发布的个股结果直接返回、历史任务按周数去重、nightly 与查询共用索引（不上数据库） |
| [#74](https://github.com/CareyPang/LPPL/pull/74) | 已合并 | stock_nightly：分片失败时自动用同一截止日重跑一次 |
| [#77](https://github.com/CareyPang/LPPL/pull/77) | 已合并 | 数据源：新版 AkShare 去掉 stock_zh_a_hist 后，东财日线源按普通失败处理，交给后备源继续 |
| [#79](https://github.com/CareyPang/LPPL/pull/79) | 已合并 | P0 查询链路合到 main（#67 内容 + 解决与 #74/#60/#61 的冲突；不改 #67 分支，不部署） |
| [#82](https://github.com/CareyPang/LPPL/pull/82) | 已合并 | W9：6 指数 LPPLS 工作日日更，发布到 stock-results 并纳入过期检查 |
| [#83](https://github.com/CareyPang/LPPL/pull/83) | 未合并已关闭 | 底部信号新增中证A500 版：500 只成分股合成滚动市盈率日更，与沪深300 并列 |
| [#103](https://github.com/CareyPang/LPPL/pull/103) | 未合并已关闭 | 研究工作流：LPPLS B0 分片扫描（手动触发，只产出 artifact，不改网站与模型） |
| [#107](https://github.com/CareyPang/LPPL/pull/107) | 已合并 | 指数日更改为 7 指数并行拟合：修复串行超过 90 分钟被取消、从未发布的问题 |
| [#111](https://github.com/CareyPang/LPPL/pull/111) | 已合并 | 日更准点触发：Worker 定时 repository_dispatch + GitHub 错峰 cron 备份（指数补跑在当日结果已发布时跳过） |
| [#122](https://github.com/CareyPang/LPPL/pull/122) | 已合并 | LPPLS 优化器按标的分流：指数 tcgrid_lm+de_lbfgsb 取小 SSE，个股只用 de_lbfgsb（模型版本 v2.2） |
| [#132](https://github.com/CareyPang/LPPL/pull/132) | 已合并 | 前瞻日志漏封存报警：每日新鲜度检查加入前瞻日志，封存工作流失败开 issue |
| [#157](https://github.com/CareyPang/LPPL/pull/157) | 已合并 | 底部信号新增中证A500 版（在最新 main 上重做 #83）：成分股合成滚动市盈率日更，与沪深300 并列 |
| [#159](https://github.com/CareyPang/LPPL/pull/159) | 已合并 | E2E：600519 个股结果改用固定 fixture，不再依赖 stock-results 实时数据 |
| [#183](https://github.com/CareyPang/LPPL/pull/183) | 已合并 | 修复主线 CI：ruff 两处 + 指数切换 E2E 等待报价请求 |
| [#184](https://github.com/CareyPang/LPPL/pull/184) | 已合并 | 前瞻封存：6 指数矩阵并行拟合，再统一封存（避免 240 分钟超时缺日） |
| [#186](https://github.com/CareyPang/LPPL/pull/186) | 已合并 | 前瞻封存时限改为“下一个 A 股交易日 09:15 前”（方案 v1.1） |
| [#194](https://github.com/CareyPang/LPPL/pull/194) | 已合并 | Pages 部署拆成 build / deploy 两个 job，修复“找不到 github-pages artifact”的间歇性失败 |
| [#196](https://github.com/CareyPang/LPPL/pull/196) | 已合并 | 研究脚本护栏：forward_log 按 A 股交易日算缺日/停更、置换检验忽略 NaN、a90s 空表与脏数据硬门 |
| [#229](https://github.com/CareyPang/LPPL/pull/229) | 已合并 | history_extend_weekly：安装 dev 依赖，修复每周历史延续任务失败 |
| [#245](https://github.com/CareyPang/LPPL/pull/245) | 已合并 | 预登记草案：LPPLS 个股粗筛（A 股负泡沫做多 / 港股、美股泡沫做空）；只有文档，未跑数据 |
| [#251](https://github.com/CareyPang/LPPL/pull/251) | 已合并 | 分笔每日存档：收盘后限速取沪深300 分笔，逐股存当日汇总；登记微观分析指标口径（描述统计） |
| [#254](https://github.com/CareyPang/LPPL/pull/254) | 已合并 | 底部信号：股债利差改读接口现有字段，恢复日更（线上停在 12-01）；取数失败在工作流里报错 |
| [#257](https://github.com/CareyPang/LPPL/pull/257) | 已合并 | 个股历史回放：每晚分批预先计算；回放页显示截止日之后 20 / 60 / 120 日实际涨跌 |
| [#293](https://github.com/CareyPang/LPPL/pull/293) | 已合并 | 前瞻封存：15:30 前不取数不封存，账本记录展示价格序列的哈希，12-11 六条盘中记录加标注 |
| [#298](https://github.com/CareyPang/LPPL/pull/298) | 已合并 | 前瞻封存：直接封存指数日更已发布的文件，不再另算一遍；账本记录全部入模价格的指纹和来源提交 |
| [#306](https://github.com/CareyPang/LPPL/pull/306) | 开放 | 数据读取：只读请求遇到断网或 502/503/504 自动重试两次 |

## 模型、评估与研究（51）

| PR | 状态 | 主题 |
|---|---|---|
| [#2](https://github.com/CareyPang/LPPL/pull/2) | 已合并 | reports: 对 LPPLS 文献综述的独立对抗性审稿 |
| [#4](https://github.com/CareyPang/LPPL/pull/4) | 已合并 | 开发段探索：t_c 分布稳定性在置信度分级之上无增量（dev_only，不加顶部卡） |
| [#8](https://github.com/CareyPang/LPPL/pull/8) | 已合并 | 文献综述三份 + Round 1 顶部标签漏顶诊断；下一轮预登记：标签改 PS/LT/FBE 事件级，加 M1、年级面板、R8、二波、回撤表、底部两层 |
| [#9](https://github.com/CareyPang/LPPL/pull/9) | 已合并 | docs: 临界点 2.0 战略规划 v1（产品终态契约 → 模型层 Round 2/3 → 价格层 → 工程/治理/时间表） |
| [#12](https://github.com/CareyPang/LPPL/pull/12) | 未合并已关闭 | FCO 补齐 B：F11 情景多选 + F07 Combo 权重滑块 |
| [#13](https://github.com/CareyPang/LPPL/pull/13) | 已合并 | FCO 补齐 C：F12 教育页 + F10 Movie 双面板独立日期 + F13 深/浅色主题 |
| [#14](https://github.com/CareyPang/LPPL/pull/14) | 已合并 | FCO 补齐 B+C：F11 情景多选 + F07 Combo 滑块 + F12 教育页 + F10 Movie 双面板 + F13 主题（重开 #12/#13） |
| [#16](https://github.com/CareyPang/LPPL/pull/16) | 已合并 | 价格层 P1：回撤情景表 + 估值地板带（描述性，A 股 6 指数 + 外部 4 指数，PS 标签顶）——契约 drawdown_price 改为 P1 字段 |
| [#18](https://github.com/CareyPang/LPPL/pull/18) | 已合并 | 文献综述：价格层四问（回撤幅度 / 止跌确认 / 二波 / 时间层）证据矩阵——只综述，不实现 B/W 卡 |
| [#20](https://github.com/CareyPang/LPPL/pull/20) | 已合并 | Open Design: unify backtest page visuals + shared scenario-range drawing + remove home mp4 probe |
| [#21](https://github.com/CareyPang/LPPL/pull/21) | 已合并 | Price layer B/W cards: cheap layer + LT confirmation state + historical rebound recovery percentiles (descriptive, no model) |
| [#22](https://github.com/CareyPang/LPPL/pull/22) | 已合并 | docs: Web 应用总规划 + 当前进度/交接 + t_c 聚类紧密度探索（dev_only，未登记） |
| [#34](https://github.com/CareyPang/LPPL/pull/34) | 已合并 | 个股：支持北交所（bj 路由 + 新浪原始日线回退 × 比例复权因子） |
| [#36](https://github.com/CareyPang/LPPL/pull/36) | 已合并 | 预登记 §21 v1.8 框架升级草案：Q2 泡沫/强趋势判据、MPL t_c 区间、扩样本、Ising 序参量、价格层条件分位与首次触及（待确认） |
| [#38](https://github.com/CareyPang/LPPL/pull/38) | 已合并 | §21 v1.8 框架升级 a–e：研究实现 + 合成/开发段结果登记（均未通过，线上不变）+ 冻结修正版 v20261104 |
| [#39](https://github.com/CareyPang/LPPL/pull/39) | 已合并 | v20261024 冻结版 README 标注 1990–92/1995 段已知缺陷；project_full_plan 补 §21 a–e 结果进度（只改文档，不合并待审） |
| [#57](https://github.com/CareyPang/LPPL/pull/57) | 未合并已关闭 | Issue #48 P2：代表解传入 SSE、daily 窗口去重、只跑历史回测入口、覆盖清单 |
| [#63](https://github.com/CareyPang/LPPL/pull/63) | 已合并 | 美股个股（观察清单 24 只）：新浪日线 + 拆股/分红乘数复权 → LPPLS 当前结果与 104 周历史，工作日夜间预计算 |
| [#78](https://github.com/CareyPang/LPPL/pull/78) | 已合并 | project_full_plan：补 11-05→11-14 网站后端与产品进度，更新后续路线 W1–W8 / R1–R7 与待拍板项 |
| [#88](https://github.com/CareyPang/LPPL/pull/88) | 已合并 | §23 底部体制代理开发段运行（未过门）+ WP4 广度 + WP6 物理背景层（描述性）+ LPPLS 拟合准确性专项草案（不合并待审） |
| [#89](https://github.com/CareyPang/LPPL/pull/89) | 已合并 | forward_log_seal：timeout 60→240 分钟（首次运行超时取消，前瞻日志仍未恢复；不合并待审） |
| [#99](https://github.com/CareyPang/LPPL/pull/99) | 未合并已关闭 | LPPLS 拟合准确性专项 F1–F4：预登记 §25 + F1 漏找地图 + F2/F3/F4 合成门均未通过（不改生产，不合并待审） |
| [#102](https://github.com/CareyPang/LPPL/pull/102) | 未合并已关闭 | LPPLS 研究 A（#100 T00–T02）：冻结基线、future-only 拟合契约、两级首次提醒评分（Draft，不合并） |
| [#104](https://github.com/CareyPang/LPPL/pull/104) | 未合并已关闭 | LPPLS 研究 B（#100 T06a/T07a + T03）：冻结预登记、B0 扫描器与 B0/W1/C1 评分（Draft，不合并） |
| [#106](https://github.com/CareyPang/LPPL/pull/106) | 未合并已关闭 | LPPLS 拟合准确性专项第二轮 §26：F2&#x27; 白化剖面范围 / F3&#x27; 精确似然确认 / F4&#x27; 拐点法起点——合成门均未通过（基于 #99，不改生产，不合并待审） |
| [#117](https://github.com/CareyPang/LPPL/pull/117) | 已合并 | 回测页情景区间：新增「提醒明细」列表（每次区间一行，点一行图上跳到当时） |
| [#124](https://github.com/CareyPang/LPPL/pull/124) | 已合并 | 泡沫顶标签（主标签）：确认日 = 去重窗口结束，期间不再创新高 |
| [#125](https://github.com/CareyPang/LPPL/pull/125) | 已合并 | 工具页：汇率、时差、单位、金银、金价汇率情景、房贷 6 个本地计算工具 |
| [#133](https://github.com/CareyPang/LPPL/pull/133) | 已合并 | 冻结前瞻检验方案 v1.0：主指标、评分、样本门槛、判定与时间表（经用户确认） |
| [#141](https://github.com/CareyPang/LPPL/pull/141) | 已合并 | 回测页历史改用 v2.2 事后重算（标“事后重算，不是样本外”，v2.1 存档） |
| [#143](https://github.com/CareyPang/LPPL/pull/143) | 已合并 | 口径说明：标出区间/占比与合格拟合数各用哪套过滤规则；“没有区间”分 4 种原因；7 个指数文案 |
| [#156](https://github.com/CareyPang/LPPL/pull/156) | 已合并 | 指数估值：PE 10 年分位改用乐咕月度历史（最新值仍取中证官方），每日官方值开始累积 |
| [#166](https://github.com/CareyPang/LPPL/pull/166) | 已合并 | 预警段事件级回测报告（分段 + 循环平移基准） |
| [#191](https://github.com/CareyPang/LPPL/pull/191) | 已合并 | 纳指长窗严格 PIT 回测与面板结论：IXIC 约 900 日窗口显示“大跌风险窗口”，6600 日只作研究展示 |
| [#192](https://github.com/CareyPang/LPPL/pull/192) | 已合并 | 余震口径统一：A 股指数发布 aftershock_v1，删除网页重复计算，bottom_feats 冻结 σ_ref |
| [#193](https://github.com/CareyPang/LPPL/pull/193) | 已合并 | LPPLS 口径定稿：research/lppls/spec.py 记录普通窗口与长窗口规则，一致性测试防止各流水线分叉 |
| [#197](https://github.com/CareyPang/LPPL/pull/197) | 已合并 | 文档更正：LPPLS 合格框开发段精度是 32%（零对照 22%），不是 87% |
| [#199](https://github.com/CareyPang/LPPL/pull/199) | 已合并 | 研究：价格势阱首次触及补充分析，补回约 1/3 被丢掉的样本后仍无增量 |
| [#200](https://github.com/CareyPang/LPPL/pull/200) | 已合并 | 余震统计：逐日 0/1 改用 Bernoulli、20 日次数改用 Binomial(20, p)，替换无上界的 Poisson |
| [#201](https://github.com/CareyPang/LPPL/pull/201) | 已合并 | 指数口径统一到 g3（窗口 130–500 步长 5）+ box 头条；7 个指数 live 帧重算到 11-26 |
| [#215](https://github.com/CareyPang/LPPL/pull/215) | 已合并 | 研究：“国家队动向”席位与基差状态预登记检验（2015–2026），6 个事件全部未通过；不改网站 |
| [#216](https://github.com/CareyPang/LPPL/pull/216) | 已合并 | 红柱：2025-09 之前的历史帧补算泡沫强度，图例改为“红柱 · 泡沫结构” |
| [#224](https://github.com/CareyPang/LPPL/pull/224) | 已合并 | 研究：“深跌后首个涨停”次日买入之后 20 日预登记检验（2014–2021），结论偏弱；不改网站 |
| [#231](https://github.com/CareyPang/LPPL/pull/231) | 已合并 | history_extend_weekly：推送被拒时变基后重试 |
| [#244](https://github.com/CareyPang/LPPL/pull/244) | 已合并 | 顶栏“方法与证据”换成“预警”页；三段验证与冷却期挪进“帮助” |
| [#269](https://github.com/CareyPang/LPPL/pull/269) | 已合并 | 成分名单定期刷新：每周核对上证50 / 沪深300 / 中证500 成分，有增减时自动开 PR |
| [#283](https://github.com/CareyPang/LPPL/pull/283) | 已合并 | 研究：负泡沫 LPPLS 底部方向按阻尼 0.5（主）/ 1.0（严格对照）重做，主门槛未通过，维持“无证据” |
| [#287](https://github.com/CareyPang/LPPL/pull/287) | 未合并已关闭 | 研究：负泡沫 LPPLS 阻尼臂接入指数每日任务，只做记录（不进页面、不发提醒） |
| [#294](https://github.com/CareyPang/LPPL/pull/294) | 已合并 | 前瞻复核评分 v2：未知标签不再算作顶，分母只含有完整预警机会的事件（旧口径保留为 review-v1） |
| [#296](https://github.com/CareyPang/LPPL/pull/296) | 已合并 | 顶部状态：“有窗口通过规则但没有成簇”单独标为候选窗口，不和“没有合格拟合”“未计算”混在一起 |
| [#299](https://github.com/CareyPang/LPPL/pull/299) | 已合并 | 研究：港股底部七项登记检验（国企指数，按独立事件计数），三个主检验均未通过，不进页面 |

## 其他可见分支

在 168 个以 devin/ 开头的远端分支里，以下 8 个分支名没有直接对应的 PR。只比较分支末次提交改过的文件与本次主线。不同可能来自后续编辑，不能据此推断未实现。

| 分支末次提交 | 主题 | 同内容文件 / 改动文件 |
|---|---|---:|
| [f209968b](https://github.com/CareyPang/LPPL/commit/f209968b0bdcbc0e97b68e674542de69beaa3c28) | lppls_scan: add window range filters | 0 / 3 |
| [da46268e](https://github.com/CareyPang/LPPL/commit/da46268e2b25b4a8598ded7047a78e0de4f5222e) | Use verified Shenwan data fallbacks for fund growth | 0 / 7 |
| [34ce3ce9](https://github.com/CareyPang/LPPL/commit/34ce3ce972199b9bd46b866c36db705e4ea73bb8) | 登记拟合准确性专项结果：F2/F3/F4 合成门未通过，F1 跳过 | 0 / 5 |
| [386a8826](https://github.com/CareyPang/LPPL/commit/386a8826dd0ccb1ed5f93368be11114e8509d08c) | 价格势阱原型开发段检验结果：检验 A、B 均未通过，登记归档 | 0 / 2 |
| [b9c7cad6](https://github.com/CareyPang/LPPL/commit/b9c7cad653e73ed5bec74c3a1412470d602eb1c1) | 优化器一致性审计 v1 结果（判据 b5260713afd0）：g3 vs tcgrid 过门，de_trf vs g3 过门，de_trf vs tcgrid 未过（6–12 月报警日重合度 0.765 < 0.80） | 0 / 3 |
| [9c76ee21](https://github.com/CareyPang/LPPL/commit/9c76ee215e1ce26c33e24691d4a2a51cb4882b4a) | docs: 预登记草稿——个股持有情况分析（区间位置 + 缠论结构 + 环境）与四条改写规则 | 0 / 1 |
| [52d23fd6](https://github.com/CareyPang/LPPL/commit/52d23fd6122da2500c41bbe7a19b162f79b28147) | holding_situation_v1：开发段选定 B=3，写死后再跑后面各段 | 0 / 1 |
| [814a04ee](https://github.com/CareyPang/LPPL/commit/814a04eeaed0a5b90d2d4af78267d503c8829439) | 交接：港股底部研究脚本（恒生科技反 LPPL 回放、底部区间、七项综合）与 2026-12-14 交接说明 | 10 / 10 |
