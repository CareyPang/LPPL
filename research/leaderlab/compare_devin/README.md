# 核对网站短线页的空名单

本工具直接调用 [网站选股函数](../../data/style_picks.py) 的 `select`，读取它生成的 `sig_b_loose`、`amt_rank` 和 `sig_b`，保留 [原版规则](../../eval/short_term_styles.py) 的全部门槛。它只读本地数据，输出 JSON 到终端。它不操作网站、账本或交易账户。

网站 [PR #325](https://github.com/CareyPang/LPPL/pull/325) 的 B 是日线回调低吸，见高点后首次回到 MA10，次日开盘价计入，按固定持有期评估。LeaderLab 原 B＋ATR 另有盘中确认和退出逻辑。网站的「当天没有符合条件的股票」只说明该规则当日列表为空。「检验未通过」来自历史回测，与当日是否选出股票分开计算。

## 用法

在已安装仓库依赖的项目根目录执行。只运行合成测试不需要真实行情。

```bash
python -B -m pytest -p no:cacheprovider research/leaderlab/compare_devin
python -B -m research.leaderlab.compare_devin --asof 2026-12-21 --bars data/cache/styles/bars.parquet --published style_picks_latest.json
```

- `--bars` 读取网站四组规则使用的本地日线缓存或同字段 CSV。字段为 `date,market,code,name,prev_close,open,high,low,close,volume,amount`，日期采用 YYYY-MM-DD，市场用 sh 或 sz，股票代码六位，成交额单位元。请使用与网站相同的全市场范围和有效交易日，提供截至当天约 120 至 140 个交易日的完整数据。单个板块或候选池会改变行业排名。程序只取截至当日最近最多 140 日，低于 61 日或缺少指定日期会报错。它不能独立证明全市场覆盖完整。
- 行业沿用仓库 `data/market/sw_industry_history.csv` 与 `sw_industry_codes.csv`，按截至当天生效的归属进行申万二级行业分组。
- `--published` 可选，使用从 `stock-results` 分支取得的**同日** `market/style_picks_latest.json`。未提供时 `comparison` 为 null。提供后按组逐个核验股票代码，差异列在 `diff` 中并返回退出码 1，日期、版本或结构错误会报错。对照范围仅为名单，不涉及模拟收益或成交状态。

## 2026-12-21 的复核

用 120 个交易日的本地全市场数据重放，与[当日公开记录](https://github.com/CareyPang/LPPL/blob/d63e756c6b1d2715c891e9f78b7526f4cf20b4a5/market/style_picks_latest.json)逐组核对，A、B、C、D 分别有 10、0、4、1 条，15 条代码全部一致。

当日 5,016 只合资格股票中，321 只满足 20 日均成交额至少 10 亿元，3 只同时满足回调形态。精测电子、新泉股份、屹唐股份在各自行业的排名分别为 6、7、40，均未进入前 3。`B.blocked` 会区分排名不够与缺少行业归属。这些计数仅描述本次复核，脚本没有预置日期、代码或数量。
