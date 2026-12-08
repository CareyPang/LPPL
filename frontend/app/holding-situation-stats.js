/* 由 research/eval/holding_situation_page.py 生成，不要手改。
   口径见 docs/preregistration_holding_situation.md，结果见 reports/holding_situation/。 */
(function (root, factory) {
  var data = factory();
  if (typeof module === 'object' && module.exports) module.exports = data;
  else root.HoldingSituationStats = data;
})(typeof self !== 'undefined' ? self : this, function () { return {
 "schema": "holding_situation_page_v1",
 "b": 3,
 "window": [
  "2014-11-01",
  "2026-11-09"
 ],
 "judge_window": [
  "2025-10-09",
  "2026-11-09"
 ],
 "stock_days": 10483624,
 "every_stock_day": {
  "n": 10483624,
  "median": -0.0044,
  "q25": -0.0714,
  "q75": 0.0689,
  "down_share": 0.517,
  "dd15_share": 0.2377,
  "rel_median": 0.0,
  "below_market_share": 0.4999
 },
 "cells": {
  "lower|below|down": {
   "n": 1373388,
   "median": 0.0036,
   "q25": -0.0578,
   "q75": 0.0703,
   "down_share": 0.4835,
   "dd15_share": 0.1881,
   "rel_median": 0.0019,
   "below_market_share": 0.4874
  },
  "lower|below|up": {
   "n": 1967372,
   "median": 0.0074,
   "q25": -0.0594,
   "q75": 0.0788,
   "down_share": 0.4692,
   "dd15_share": 0.2048,
   "rel_median": 0.0038,
   "below_market_share": 0.4765
  },
  "lower|inside|down": {
   "n": 402774,
   "median": -0.0038,
   "q25": -0.062,
   "q75": 0.0628,
   "down_share": 0.5163,
   "dd15_share": 0.1796,
   "rel_median": 0.0002,
   "below_market_share": 0.4982
  },
  "lower|inside|up": {
   "n": 559011,
   "median": -0.006,
   "q25": -0.0656,
   "q75": 0.0607,
   "down_share": 0.5258,
   "dd15_share": 0.189,
   "rel_median": 0.0002,
   "below_market_share": 0.4987
  },
  "lower|above|down": {
   "n": 109226,
   "median": -0.0114,
   "q25": -0.0727,
   "q75": 0.0595,
   "down_share": 0.5474,
   "dd15_share": 0.2314,
   "rel_median": -0.0034,
   "below_market_share": 0.5192
  },
  "lower|above|up": {
   "n": 158475,
   "median": -0.0061,
   "q25": -0.0704,
   "q75": 0.0698,
   "down_share": 0.5232,
   "dd15_share": 0.2452,
   "rel_median": -0.0008,
   "below_market_share": 0.5044
  },
  "middle|below|down": {
   "n": 475426,
   "median": -0.0041,
   "q25": -0.0646,
   "q75": 0.0624,
   "down_share": 0.5173,
   "dd15_share": 0.205,
   "rel_median": 0.0013,
   "below_market_share": 0.4922
  },
  "middle|below|up": {
   "n": 427895,
   "median": -0.0011,
   "q25": -0.064,
   "q75": 0.0656,
   "down_share": 0.5047,
   "dd15_share": 0.1945,
   "rel_median": 0.0026,
   "below_market_share": 0.4848
  },
  "middle|inside|down": {
   "n": 665742,
   "median": -0.0082,
   "q25": -0.0707,
   "q75": 0.0614,
   "down_share": 0.5336,
   "dd15_share": 0.2104,
   "rel_median": 0.0001,
   "below_market_share": 0.4994
  },
  "middle|inside|up": {
   "n": 616604,
   "median": -0.0094,
   "q25": -0.071,
   "q75": 0.0594,
   "down_share": 0.5385,
   "dd15_share": 0.2054,
   "rel_median": 0.0003,
   "below_market_share": 0.4982
  },
  "middle|above|down": {
   "n": 708384,
   "median": -0.012,
   "q25": -0.0802,
   "q75": 0.0633,
   "down_share": 0.5458,
   "dd15_share": 0.2701,
   "rel_median": -0.0052,
   "below_market_share": 0.5262
  },
  "middle|above|up": {
   "n": 798865,
   "median": -0.0143,
   "q25": -0.0807,
   "q75": 0.0589,
   "down_share": 0.556,
   "dd15_share": 0.2662,
   "rel_median": -0.0042,
   "below_market_share": 0.5218
  },
  "upper|below|down": {
   "n": 12389,
   "median": -0.0078,
   "q25": -0.0734,
   "q75": 0.0647,
   "down_share": 0.5287,
   "dd15_share": 0.2232,
   "rel_median": 0.0031,
   "below_market_share": 0.4842
  },
  "upper|below|up": {
   "n": 8453,
   "median": -0.0089,
   "q25": -0.0773,
   "q75": 0.0593,
   "down_share": 0.5366,
   "dd15_share": 0.2303,
   "rel_median": 0.0028,
   "below_market_share": 0.4874
  },
  "upper|inside|down": {
   "n": 193405,
   "median": -0.0059,
   "q25": -0.0769,
   "q75": 0.0727,
   "down_share": 0.522,
   "dd15_share": 0.2431,
   "rel_median": 0.0027,
   "below_market_share": 0.4875
  },
  "upper|inside|up": {
   "n": 119521,
   "median": -0.0055,
   "q25": -0.0757,
   "q75": 0.0725,
   "down_share": 0.5205,
   "dd15_share": 0.2356,
   "rel_median": 0.0035,
   "below_market_share": 0.4833
  },
  "upper|above|down": {
   "n": 1155558,
   "median": -0.0141,
   "q25": -0.0959,
   "q75": 0.0793,
   "down_share": 0.545,
   "dd15_share": 0.3541,
   "rel_median": -0.0058,
   "below_market_share": 0.5229
  },
  "upper|above|up": {
   "n": 731136,
   "median": -0.0162,
   "q25": -0.0949,
   "q75": 0.0732,
   "down_share": 0.5536,
   "dd15_share": 0.3397,
   "rel_median": -0.0053,
   "below_market_share": 0.5212
  }
 },
 "rules": [
  {
   "id": "H1",
   "name": "三买位置",
   "cond": "出现三买位置；之后收盘跌回中枢上沿以下，或满 20 个交易日，算结束",
   "passed": false,
   "verdict": "未通过",
   "n": 4913,
   "result": "平均超额 +0.70%（区间 −1.82% 至 +3.62%），超额为正的占 42.9%，门槛是区间下界大于 0 并且占比不低于 55%",
   "detail": "判定段 14 个月、4,913 次可成交的触发，对照是同日没有触发的股票持有 20 个交易日的中位数，扣 0.3% 往返成本。平均超额 +0.70%（区间 −1.82% 至 +3.62%），超额为正的占 42.9%，门槛是区间下界大于 0 并且占比不低于 55%。"
  },
  {
   "id": "H2",
   "name": "三卖位置",
   "cond": "出现三卖位置；看之后 20 个交易日",
   "passed": false,
   "verdict": "未通过",
   "n": 7334,
   "result": "平均超额 −2.08%（区间 −2.63% 至 −1.46%），超额为正的占 47.2%，门槛是区间下界大于 0 并且占比不低于 55%；触发之后 20 个交易日这些股票平均比同日其他股票多涨 2.08%",
   "detail": "判定段 14 个月、7,334 次可成交的触发，对照是同日没有触发的股票持有 20 个交易日的中位数，扣 0.3% 往返成本。平均超额 −2.08%（区间 −2.63% 至 −1.46%），超额为正的占 47.2%，门槛是区间下界大于 0 并且占比不低于 55%；触发之后 20 个交易日这些股票平均比同日其他股票多涨 2.08%。"
  },
  {
   "id": "H3",
   "name": "回踩",
   "cond": "收盘回到 10 日前低上方 1.5 倍日均振幅以内并高于前一日收盘，大盘不是熊市，收盘不在中枢下方；之后收盘跌破 10 日前低，或满 20 个交易日，算结束",
   "passed": false,
   "verdict": "未通过",
   "n": 34765,
   "result": "平均超额 +1.81%（区间 −0.17% 至 +3.63%），超额为正的占 51.2%，门槛是区间下界大于 0 并且占比不低于 55%",
   "detail": "判定段 14 个月、34,765 次可成交的触发，对照是同日没有触发的股票持有 20 个交易日的中位数，扣 0.3% 往返成本。平均超额 +1.81%（区间 −0.17% 至 +3.63%），超额为正的占 51.2%，门槛是区间下界大于 0 并且占比不低于 55%。"
  },
  {
   "id": "H4",
   "name": "跌破中枢下沿",
   "cond": "前一日收盘在中枢内部或上方，当日收盘跌破中枢下沿；看之后 20 个交易日",
   "passed": false,
   "verdict": "未通过",
   "n": 22060,
   "result": "平均超额 −1.28%（区间 −1.96% 至 −0.30%），超额为正的占 52.4%，门槛是区间下界大于 0 并且占比不低于 55%；触发之后 20 个交易日这些股票平均比同日其他股票多涨 1.28%",
   "detail": "判定段 14 个月、22,060 次可成交的触发，对照是同日没有触发的股票持有 20 个交易日的中位数，扣 0.3% 往返成本。平均超额 −1.28%（区间 −1.96% 至 −0.30%），超额为正的占 52.4%，门槛是区间下界大于 0 并且占比不低于 55%；触发之后 20 个交易日这些股票平均比同日其他股票多涨 1.28%。"
  }
 ],
 "note": "四条登记规则在判定段都没有通过，这里只列条件、价位和历史统计。"
}; });
