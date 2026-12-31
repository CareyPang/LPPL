# 产品输出契约（研究层 → 前端；2026-12-20 公开合规修订）

每个标的、每个 as-of 日期一条记录。所有数值字段都带 `evidence`（验证阶段/口径标签）；前端透明展示已计算数值、LPPLS 风险区间、客观技术结构位置（均线、前高前低、中枢 ZG/ZD）及历史统计（对 `fail*` / `dev_failed` 必须在数值旁直接明文写“检验未通过”；历史滚动探索统一标为 `historical_recompute`，目前仓库尚无任何策略达到干净样本外等级，真正的样本外检验只靠每日封存的前瞻日志），同时严守公开站点合规底线（不向公众输出目标价、止损/止盈位、仓位比例、买卖/加减仓操作建议或收益承诺）。

```json
{
  "symbol": "sh000001",
  "asof": "2015-06-12",
  "data_version": "frozen_v20261024",
  "model_version": "prereg_v1.7",
  "top": {
    "p20": {"value": 0.52, "evidence": "dev", "notes": ["依赖 2015 型杠杆牛", "剔除 2015 后无增量"]},
    "window": {"start": "2015-06-12", "end": "2015-07-10", "rule": "p20 首次≥阈值起 20 个交易日", "evidence": "dev"},
    "lppls_confidence": {"1-3m": 0.41, "6-12m": 0.67, "12-24m": 0.24, "evidence": "dev", "scale_evidence": {"1-3m": "none", "6-12m": "dev", "12-24m": "dev"}},  // §17.14 FCO 标签档；1–3 月仅描述性
    "scenarios": [
      {"share": 0.40, "dt_range": [185, 260], "ahead_mean": 42, "ahead_sd": 5, "q20": 39, "q80": 47},
      {"share": 0.30, "dt_range": [125, 180], "ahead_mean": 27, "ahead_sd": 6, "q20": 21, "q80": 34}
    ],
    "scenarios_note": "簇间不平均；簇占比<5% 不列",
    "invalidation": {"rule": "p20 连续 10 日<阈值 或 6–12 月与 12–24 月档置信度均<5%", "evidence": "rule"},
    "drawdown_price": {"value": null, "evidence": "descriptive", "table_version": "p1_v20261031", "table_asof": "2015-06-12",
      "n_events": 30, "n_events_a": 12, "bucket": "涨幅 100–200%", "n": 8, "n_a_share": 4,
      "bucket_basis": {"size_realized": 1.552, "duration_days": 240, "t1_qualified_standard": true},
      "max_dd": {"q20": -0.565, "q50": -0.466, "q80": -0.422}, "days_to_trough": {"q20": 212, "q50": 386, "q80": 720}, "a_share": null,
      "table": {"all": {"n": 30, "n_a": 12, "max_dd": {}, "days_to_trough": {}, "a_share": {}}, "by_run_up": {}, "by_duration": {}, "by_run_up_x_duration": {}},
      "valuation_floor": {"n": 6, "trough_pe": {"q20": 15.23, "q50": 17.96, "q80": 34.0}, "pe_latest": 22.55, "pe_date": "2015-04-30",
        "close_ref": 5166.35, "close_date": "2015-06-12", "floor_band_points": [3489, 4114], "evidence": "descriptive"},
      "rule": "P1 顶后价格带：同类泡沫（PS 标签，A 股 6 指数 + 外部 4 指数）历史顶→谷回撤/时长 20/50/80 分位，只用 as-of 当日已确认（顶、谷、下一合格顶均已过 168 日窗）的事件；A 股单独 n<5 不给；估值地板 = 历次 PS 底部 PE 20–50% 分位 × as-of 收盘 / as-of 可用 PE（1 个月发布滞后）；深证/创业板 PE 口径与价格指数不一致，不给地板；描述性，不是预测，value 恒为 null"},
    "drawdown_time": {"value": null, "evidence": "none"},
    "second_wave": {"value": null, "evidence": "none"}
  },
  "regime_band": {"month": "2015-05", "state": "RALLY", "channel": null, "rule": "FCO 公开定义：月收益/月内最大回撤相对自身前 60 个月的分位（§16.16）", "evidence": "descriptive"},
  "bottom": {
    "state_p": {"value": 0.31, "evidence": "dev", "notes": ["B1 回撤深度在留出年/分层下稳健"]},
    "thrust_p": {"value": 0.12, "evidence": "dev", "notes": ["宽度确认；未做完整留出年"]},
    "entry_rule": {"value": null, "evidence": "none", "fallback": "波动率目标加仓节奏"},
    "cheap": {
      "evidence": "descriptive", "dd_now": 0.0, "peak_date": "2015-06-12", "peak_close": 5166.35,
      "dd_rank": {"all": {"pct": 0.0, "n": 30}, "a_share": {"pct": 0.0, "n": 12}, "note": "历史 30 次顶→谷回撤中，0% 比当前回撤浅（历史分位，不是预测）"},
      "pe_pct": {"value": 0.708, "n_months": 120, "pe_date": "2015-04-30"},
      "floor_ref": "top.drawdown_price.valuation_floor"
    },
    "confirm": {
      "evidence": "rule", "rule": "Lunde–Timmermann 2004：自牛市高点跌 20% 确认熊市；自熊市低点涨 15% 确认熊市结束（滞后确认，不是预测）",
      "state": "bull", "ref_date": "2015-06-12", "ref_close": 5166.35, "threshold": 0.15, "confirmed": true,
      "last_trough_date": "2012-12-03", "last_trough_close": 1959.77, "confirmed_date": "2012-12-31"
    },
    "rebound": {
      "evidence": "descriptive", "n": 150, "recovery": {"q20": 0.483, "q50": 0.82, "q80": 1.628},
      "recovery_log": {"q20": 0.525, "q50": 0.85, "q80": 1.482},
      "rebound_ret": {"q20": 0.229, "q50": 0.351, "q80": 0.742},
      "back_to_peak_share": 0.42, "days_to_high": {"q20": 33.0, "q50": 110.5, "q80": 235.8},
      "a_share": {
        "n": 86, "recovery": {"q20": 0.47, "q50": 0.879, "q80": 1.892},
        "recovery_log": {"q20": 0.511, "q50": 0.901, "q80": 1.669},
        "rebound_ret": {"q20": 0.241, "q50": 0.382, "q80": 0.913},
        "back_to_peak_share": 0.442, "days_to_high": {"q20": 31.0, "q50": 83.0, "q80": 216.0}
      },
      "current": null, "note": "历史分位，不是预测"
    }
  },
  "evidence_levels": {"dev": "开发段 2000–2018 CPCV 通过", "cal": "校准段 2019–2021 固定校准后成立", "test": "最终测试 2022–2025.08 一次性通过", "none": "预登记检验未通过，仅描述", "rule": "执行规则，非预测", "dev_pending": "开发段评估进行中", "descriptive": "描述已完成月份的状态，非预测"}
}
```

`price_history` 是截至 `asof` 的 OHLCV 序列：`dates`、`open`、`high`、`low`、`close`、`volume` 为等长数组；OHLC 保留 3 位小数，`volume` 为整数或源数据缺失时为 `null`。所有日期均不晚于记录的 `asof`。

`bottom.cheap`、`bottom.confirm`、`bottom.rebound` 是价格层描述量，均按记录自己的 `asof` 截断；它们不调用模型、不作预测，也不提供目标价。`cheap.dd_rank` 只比较当时已确认的 P1 顶→谷事件；PE 分位取满足 1 个月发布滞后的最近 120 个月，至少需要 36 个月。`confirm` 是 LT 规则状态，显示时标注“规则状态，滞后确认，不是预测”。`rebound` 使用 LT 顶→谷对和谷后完整 250 个交易日窗口，价格恢复比例是主指标；`recovery_log` 和 `rebound_ret` 是辅助描述量，`back_to_peak_share` 是样本比例。当前事件的排名始终基于价格恢复比例。所有描述性数字必须同时显示样本数 `n` 与“历史分位，不是预测”。估值地板只通过 `floor_ref` 指向 `top.drawdown_price.valuation_floor`，不得复制或重算。

约束：
1. `asof` 之后的数据不得参与任何字段；前端显示 as-of 与数据冻结版本。
2. 校准段/最终测试段字段在授权运行前一律为 `null` + `evidence: "pending"`。
3. 历史验证面板只展示按样本段汇总的命中率/误报率/Brier；单案例"预测 vs 真实"只能作为图表回放。

4. `regime_band` 严格按已完成月 PIT 口径计算（研究层 `research/features/regime_bands.py`），展示时标明“已完成月描述性体制”；可作为大盘周期环境因子纳入前端启发式结构观测（未校准、未经回测）与研究层 `historical_recompute` 历史重算对照，同时保留独立来源标识、不伪装成已校准的未来概率或操作建议。

## 市场背景 `market_latest.json`

`web/mock/data/market/market_latest.json` 提供市场基准与资金/情绪/估值环境信息（不改变核心 LPPLS 拟合本身，可作为大盘环境因子纳入前端客观结构观察与研究层 `historical_recompute` 历史重算研究，严格遵守 PIT/T+1 可得日期与无未来函数）。顶层包含 `asof`、`generated_at`、逐来源状态 `sources`、`board_flow`、`limit_pools`、`northbound`、`valuation`、`margin` 和 `notes`。每个市场数据节标记 `evidence: "descriptive"`，并保留数据来源与可得时间说明。

- `board_flow.industry/concept/region` 每行严格包含 `code,name,pct_chg,main_net,main_pct,super_net,large_net,medium_net,small_net,pct_5d,main_net_5d,main_pct_5d,pct_10d,main_net_10d,main_pct_10d`。净额单位为人民币元，涨跌幅与占比为百分数。东方财富资金流按订单规模分类估算，不是交易所官方数据；日快照写入 `data/market/board_flow/<date>.csv.gz`。
- `limit_pools` 包含涨停、炸板、跌停数，`break_rate` 是 `zb/(zt+zb)` 的比例，另有连板梯度和各池前 20 名。
- `northbound` 只保存 HKEX 北向成交额、交易笔数与 ETF 成交额，成交额保留 HKEX 原值、不缩放。2024-08 后官方文件不提供买卖额或净额；字段名只能使用 turnover/trades，不得出现“净流入”。文件缺失返回 null。
- `valuation.indices` 包含四个指定中证指数的日期、PE1/PE2、DY1/DY2 和可用时的滚动十年 PE1 分位；PE 为倍数，股息率为百分数。
- `margin.data` 用 `research/data/margin.py` 的上交所/深交所官方 fetcher 刷新近期数据，`fin_balance_sse`、`fin_balance_szse`、`fin_balance_all` 与变化值均为人民币元，并遵循 T+1 可用日期；提供 `latest_date`、`stale` 和 `trading_days_stale`。距 asof 超过 5 个交易日、刷新失败或 SZSE/SSE 融资余额比率超出 `[0.3, 3]` 时，`sources.margin.ok=false`，但仍展示已有数据。

## 底部区间信号 `bottom_signal_latest.json`

该文件保留原沪深300顶层字段，并新增 `a500`。`a500` 成功时与原信号使用相同的事件、摘要、基准和当前读数结构；`a500` 数据不可用时为 `null`，并可附带简短的 `a500_error`，不影响沪深300结果。A500 股债利差使用成分股合成滚动市盈率的倒数减去 10 年国债收益率，市盈率为有效成分股总市值除以按市盈率推导的总盈利；零市盈率不计入，负市盈率保留。2026-11-13 前的 PE 历史来自研究重建，之后按当前成分股日更，只有成分覆盖达到 95% 的新日期才追加，已存历史不重写。历史回测仅作描述，不构成预测。
