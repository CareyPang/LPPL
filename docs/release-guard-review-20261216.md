# LPPL 数据更新与研究审计复核

基线为 main 上的 `b41e950b`。记录时间为 2026 年 12 月 16 日，北京时间。网站与交易模拟另行审查。附[全部 Devin PR 索引](./devin-inventory-20261216.md)。

## 故障与处置

| 观察 | 本次实现 | 还需要观察 |
|---|---|---|
| [#280](https://github.com/CareyPang/LPPL/issues/280) 首次 [失败](https://github.com/CareyPang/LPPL/actions/runs/48046694269) 为中证名单读取 30 秒超时 | 仅有限重试断连、超时、提前断开的 TLS 流与临时 HTTP 错误。最长三次，长 Retry-After、证书失败和名单校验失败直接停止。日期不允许倒退，三份全部就绪后才进入更新。 | 本机直连出现 TLS EOF。未关闭证书验证，网络结果看远端演练。 |
| 后续[运行](https://github.com/CareyPang/LPPL/actions/runs/49630949751) 已写出 `436b3e81`，创建 PR 被仓库权限拦下 | 名单已单独交到 [#308](https://github.com/CareyPang/LPPL/pull/308)。保留待审 PR，不再强制改写分支。遇到该项限制，在任务摘要给出创建草稿入口与 `manual_required`，其他错误仍失败。 | 成功交接分支不等于已合并更新目录。未更改仓库权限。 |
| [分笔任务](https://github.com/CareyPang/LPPL/actions/runs/49459751309) 盘中索取前一日，300 只全部缺失，281 只明确日期不符 | 按上海时区检查交易日和可采时间，用 19:40 作为 15:40 后的补缺机会，仍对每只股票校验源日期。零条不写，不把今天的数据倒填到昨天。 | 历史缺失仍然缺失。GitHub 排队可能延误，两次都错过不能保证追回。 |
| [#307](https://github.com/CareyPang/LPPL/issues/307) 同日发布与封存哈希不一致，涉及 12 月 14 日上证 50、中证 500、创业板指。该 Issue 后续已由工作流关闭 | 发布前校验标的和截止日，保留已封存原字节和同日首份 g3，拒绝日期回退和不匹配。保留封存后的独立逐字节检查。 | 未对 12 月 14 日异常重新封存。发布与封存跨两个分支，保留事后核验以发现竞态。 |
| [成长监控](https://github.com/CareyPang/LPPL/actions/runs/48527858598) 同时推送 stock-results，被拒绝非快进 | 最多三次，先 fetch，再 rebase 本次变化。有冲突退出，推送成功才通知 Pages。 | 不在本地执行真实发布。 |
| [Pages 部署](https://github.com/CareyPang/LPPL/actions/runs/48716040283) 超时，后续任务已成功 | 仅保留记录。历史取消与当前失败分别统计。 | 本轮不重放历史部署。 |

## 封存原件核查

用原始 Git 对象比对，144 份记录与账本 SHA-256 一致，其中 138 份原始文件使用 LF、6 份使用 CRLF。Windows 自动换行让 138 份在普通工作区误报不一致。现在对封存 JSON 禁用换行转换。没有改写任何一份 Git 封存内容。已存在的旧检出可能需要重新检出这些路径，建议在干净检出中验证。用 stock-results 的 `b2fc118e` 原始对象比对 12 月 15 日六份封存文件，逐字节全部相符。

## #48 逐项复核

- **已核实**　[#51](https://github.com/CareyPang/LPPL/pull/51) 已分开 H3 的未知体制和已知高低体制，保留 H2 基准，样本不足退回 H2。参考池按每项结果的可知日与价格截止日筛选。面板使用收盘后已知的 `known <= asof`，OOS 参考取 `known < entry_date`。两者时钟不能混用。Phi 有输入和环境元数据、种子与非收敛状态。个股拟合键涵盖优化器、有效搜索配置、输入和数值依赖。
- **已核实**　[#79](https://github.com/CareyPang/LPPL/pull/79) 已集成代表解 SSE、唯一窗口、价格快照、按需历史和覆盖清单。现行代码用 `--phase history`。本地运行清单命令得到 621 条，字段只判断列出的产物是否存在。特别是 confirmed 代表标签文件或已确认高点存在，不能据此推断交易有效。
- **本轮修复**　将 [H1 原摘要](../reports/dip_oos_2019.md) 和文末勘误对齐。剔除 2015–16 后 −50% 档的随机游走对照区间跨零且正年 4/7，只有 −60% 同时通过两个对照。原有数字和未通过的总判定保留。
- **待验证**　缺少不可变的完整无条件参考库时，不能声称重做了全部 H1。旧样本已被看过，独立确认需要新观察。Q2、MPL、Ising、Q-DD2、PPE 和 H1/H2/H3 仍依原报告。这里没有放宽筛选、变更模型或启动新的样本外检验。#48 继续保留。
- **保留**　#291 是已生成的人民币信号通知，未替用户关闭。#292、#303–306 与本组修复分别审查。

## 复查方法

```sh
python -m research.pipeline.manifest --out /tmp/lppl-coverage.json
python -m pytest tests/test_constituent_download.py tests/test_universe_refresh.py tests/test_tick_archive.py tests/test_release_guards.py tests/test_market_workflows.py tests/test_forward_log_check.py tests/test_forward_log_seal_workflow.py tests/test_dip.py tests/test_pipeline_manifest.py
ruff check research tests scripts/guard_index_publish.py
```

判断工作流是否恢复应查看下一次主线运行、文件日期和人工交接状态。PR 测试不会把产物发布到 stock-results。
