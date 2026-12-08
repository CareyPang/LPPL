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
 "regimes": [
  {
   "name": "上证牛市时",
   "cells": {
    "lower|below|down": {
     "n": 566733,
     "median": -0.0027,
     "q25": -0.0616,
     "q75": 0.0567,
     "down_share": 0.5126,
     "dd15_share": 0.1634,
     "rel_median": 0.0006,
     "below_market_share": 0.496
    },
    "lower|below|up": {
     "n": 772832,
     "median": -0.004,
     "q25": -0.0667,
     "q75": 0.0574,
     "down_share": 0.5176,
     "dd15_share": 0.1718,
     "rel_median": 0.0025,
     "below_market_share": 0.4835
    },
    "lower|inside|down": {
     "n": 185149,
     "median": -0.0057,
     "q25": -0.0599,
     "q75": 0.0538,
     "down_share": 0.5271,
     "dd15_share": 0.1552,
     "rel_median": -0.0001,
     "below_market_share": 0.501
    },
    "lower|inside|up": {
     "n": 247190,
     "median": -0.0098,
     "q25": -0.0656,
     "q75": 0.0512,
     "down_share": 0.5457,
     "dd15_share": 0.1615,
     "rel_median": -0.0011,
     "below_market_share": 0.507
    },
    "lower|above|down": {
     "n": 49489,
     "median": -0.0087,
     "q25": -0.0655,
     "q75": 0.0561,
     "down_share": 0.54,
     "dd15_share": 0.1898,
     "rel_median": -0.0038,
     "below_market_share": 0.5225
    },
    "lower|above|up": {
     "n": 70018,
     "median": -0.0074,
     "q25": -0.0676,
     "q75": 0.0614,
     "down_share": 0.53,
     "dd15_share": 0.1986,
     "rel_median": -0.0016,
     "below_market_share": 0.5096
    },
    "middle|below|down": {
     "n": 234370,
     "median": 0.001,
     "q25": -0.0586,
     "q75": 0.0673,
     "down_share": 0.4948,
     "dd15_share": 0.1625,
     "rel_median": 0.0046,
     "below_market_share": 0.4739
    },
    "middle|below|up": {
     "n": 207008,
     "median": 0.0034,
     "q25": -0.0574,
     "q75": 0.0698,
     "down_share": 0.4848,
     "dd15_share": 0.1518,
     "rel_median": 0.0058,
     "below_market_share": 0.4657
    },
    "middle|inside|down": {
     "n": 388950,
     "median": -0.0058,
     "q25": -0.068,
     "q75": 0.0637,
     "down_share": 0.5235,
     "dd15_share": 0.1971,
     "rel_median": 0.0015,
     "below_market_share": 0.4915
    },
    "middle|inside|up": {
     "n": 339672,
     "median": -0.0088,
     "q25": -0.0687,
     "q75": 0.0605,
     "down_share": 0.5359,
     "dd15_share": 0.1881,
     "rel_median": 0.001,
     "below_market_share": 0.4938
    },
    "middle|above|down": {
     "n": 432115,
     "median": -0.0058,
     "q25": -0.0721,
     "q75": 0.0697,
     "down_share": 0.5224,
     "dd15_share": 0.246,
     "rel_median": -0.0033,
     "below_market_share": 0.5169
    },
    "middle|above|up": {
     "n": 476462,
     "median": -0.0109,
     "q25": -0.0751,
     "q75": 0.0623,
     "down_share": 0.5433,
     "dd15_share": 0.242,
     "rel_median": -0.003,
     "below_market_share": 0.5154
    },
    "upper|below|down": {
     "n": 6245,
     "median": -0.002,
     "q25": -0.0684,
     "q75": 0.0724,
     "down_share": 0.5062,
     "dd15_share": 0.1976,
     "rel_median": 0.007,
     "below_market_share": 0.4655
    },
    "upper|below|up": {
     "n": 4298,
     "median": -0.001,
     "q25": -0.0648,
     "q75": 0.0662,
     "down_share": 0.5033,
     "dd15_share": 0.1992,
     "rel_median": 0.0082,
     "below_market_share": 0.467
    },
    "upper|inside|down": {
     "n": 125936,
     "median": -0.0034,
     "q25": -0.0765,
     "q75": 0.0792,
     "down_share": 0.5115,
     "dd15_share": 0.2497,
     "rel_median": 0.0045,
     "below_market_share": 0.4796
    },
    "upper|inside|up": {
     "n": 76889,
     "median": -0.0038,
     "q25": -0.0761,
     "q75": 0.0796,
     "down_share": 0.5129,
     "dd15_share": 0.2448,
     "rel_median": 0.0049,
     "below_market_share": 0.4775
    },
    "upper|above|down": {
     "n": 840295,
     "median": -0.0117,
     "q25": -0.0965,
     "q75": 0.0881,
     "down_share": 0.5356,
     "dd15_share": 0.3702,
     "rel_median": -0.0041,
     "below_market_share": 0.5156
    },
    "upper|above|up": {
     "n": 519467,
     "median": -0.0137,
     "q25": -0.0943,
     "q75": 0.0823,
     "down_share": 0.5434,
     "dd15_share": 0.3525,
     "rel_median": -0.0032,
     "below_market_share": 0.5122
    }
   }
  },
  {
   "name": "上证震荡时",
   "cells": {
    "lower|below|down": {
     "n": 587692,
     "median": 0.0043,
     "q25": -0.0571,
     "q75": 0.0706,
     "down_share": 0.4805,
     "dd15_share": 0.1891,
     "rel_median": 0.0026,
     "below_market_share": 0.4828
    },
    "lower|below|up": {
     "n": 929801,
     "median": 0.0125,
     "q25": -0.0557,
     "q75": 0.086,
     "down_share": 0.4498,
     "dd15_share": 0.2105,
     "rel_median": 0.0042,
     "below_market_share": 0.4736
    },
    "lower|inside|down": {
     "n": 148472,
     "median": -0.0073,
     "q25": -0.0652,
     "q75": 0.0605,
     "down_share": 0.5318,
     "dd15_share": 0.1891,
     "rel_median": 0.0002,
     "below_market_share": 0.4987
    },
    "lower|inside|up": {
     "n": 230696,
     "median": -0.0046,
     "q25": -0.0661,
     "q75": 0.0639,
     "down_share": 0.519,
     "dd15_share": 0.1984,
     "rel_median": 0.0008,
     "below_market_share": 0.4948
    },
    "lower|above|down": {
     "n": 39333,
     "median": -0.0092,
     "q25": -0.069,
     "q75": 0.0642,
     "down_share": 0.5372,
     "dd15_share": 0.2294,
     "rel_median": -0.0026,
     "below_market_share": 0.5137
    },
    "lower|above|up": {
     "n": 61130,
     "median": -0.0027,
     "q25": -0.0671,
     "q75": 0.0746,
     "down_share": 0.51,
     "dd15_share": 0.2339,
     "rel_median": 0.0,
     "below_market_share": 0.4998
    },
    "middle|below|down": {
     "n": 196810,
     "median": -0.0096,
     "q25": -0.068,
     "q75": 0.0548,
     "down_share": 0.542,
     "dd15_share": 0.2296,
     "rel_median": -0.0012,
     "below_market_share": 0.5064
    },
    "middle|below|up": {
     "n": 187065,
     "median": -0.0067,
     "q25": -0.0697,
     "q75": 0.0581,
     "down_share": 0.5283,
     "dd15_share": 0.2164,
     "rel_median": -0.0007,
     "below_market_share": 0.504
    },
    "middle|inside|down": {
     "n": 211922,
     "median": -0.0134,
     "q25": -0.0733,
     "q75": 0.0533,
     "down_share": 0.5565,
     "dd15_share": 0.2113,
     "rel_median": -0.0018,
     "below_market_share": 0.5099
    },
    "middle|inside|up": {
     "n": 220944,
     "median": -0.0128,
     "q25": -0.074,
     "q75": 0.0524,
     "down_share": 0.5551,
     "dd15_share": 0.2134,
     "rel_median": -0.0007,
     "below_market_share": 0.5045
    },
    "middle|above|down": {
     "n": 211226,
     "median": -0.0219,
     "q25": -0.089,
     "q75": 0.0518,
     "down_share": 0.5821,
     "dd15_share": 0.289,
     "rel_median": -0.0079,
     "below_market_share": 0.5377
    },
    "middle|above|up": {
     "n": 257541,
     "median": -0.0197,
     "q25": -0.0861,
     "q75": 0.0516,
     "down_share": 0.5765,
     "dd15_share": 0.281,
     "rel_median": -0.0053,
     "below_market_share": 0.5273
    },
    "upper|below|down": {
     "n": 5271,
     "median": -0.0138,
     "q25": -0.0772,
     "q75": 0.0571,
     "down_share": 0.5521,
     "dd15_share": 0.2474,
     "rel_median": 0.0013,
     "below_market_share": 0.4936
    },
    "upper|below|up": {
     "n": 3673,
     "median": -0.0214,
     "q25": -0.0876,
     "q75": 0.0468,
     "down_share": 0.5805,
     "dd15_share": 0.2608,
     "rel_median": -0.0004,
     "below_market_share": 0.5004
    },
    "upper|inside|down": {
     "n": 54248,
     "median": -0.0101,
     "q25": -0.0767,
     "q75": 0.06,
     "down_share": 0.5428,
     "dd15_share": 0.2227,
     "rel_median": 0.0005,
     "below_market_share": 0.497
    },
    "upper|inside|up": {
     "n": 34674,
     "median": -0.0095,
     "q25": -0.0751,
     "q75": 0.0577,
     "down_share": 0.5398,
     "dd15_share": 0.2162,
     "rel_median": 0.0025,
     "below_market_share": 0.4879
    },
    "upper|above|down": {
     "n": 259120,
     "median": -0.0183,
     "q25": -0.092,
     "q75": 0.0597,
     "down_share": 0.5675,
     "dd15_share": 0.3066,
     "rel_median": -0.0084,
     "below_market_share": 0.5352
    },
    "upper|above|up": {
     "n": 175372,
     "median": -0.0221,
     "q25": -0.0959,
     "q75": 0.0524,
     "down_share": 0.5823,
     "dd15_share": 0.3072,
     "rel_median": -0.0089,
     "below_market_share": 0.5379
    }
   }
  },
  {
   "name": "上证熊市时",
   "cells": {
    "lower|below|down": {
     "n": 218963,
     "median": 0.0233,
     "q25": -0.0484,
     "q75": 0.1138,
     "down_share": 0.4161,
     "dd15_share": 0.2494,
     "rel_median": 0.0037,
     "below_market_share": 0.4775
    },
    "lower|below|up": {
     "n": 264739,
     "median": 0.0312,
     "q25": -0.0471,
     "q75": 0.1305,
     "down_share": 0.3958,
     "dd15_share": 0.2811,
     "rel_median": 0.006,
     "below_market_share": 0.4657
    },
    "lower|inside|down": {
     "n": 69153,
     "median": 0.0124,
     "q25": -0.06,
     "q75": 0.0975,
     "down_share": 0.4542,
     "dd15_share": 0.2246,
     "rel_median": 0.0016,
     "below_market_share": 0.4895
    },
    "lower|inside|up": {
     "n": 81125,
     "median": 0.0037,
     "q25": -0.0642,
     "q75": 0.0849,
     "down_share": 0.4845,
     "dd15_share": 0.246,
     "rel_median": 0.0024,
     "below_market_share": 0.4844
    },
    "lower|above|down": {
     "n": 20404,
     "median": -0.0255,
     "q25": -0.1017,
     "q75": 0.0606,
     "down_share": 0.5849,
     "dd15_share": 0.3359,
     "rel_median": -0.004,
     "below_market_share": 0.5221
    },
    "lower|above|up": {
     "n": 27327,
     "median": -0.0108,
     "q25": -0.0871,
     "q75": 0.0852,
     "down_share": 0.535,
     "dd15_share": 0.3901,
     "rel_median": -0.0003,
     "below_market_share": 0.5016
    },
    "middle|below|down": {
     "n": 44246,
     "median": -0.0074,
     "q25": -0.0855,
     "q75": 0.0719,
     "down_share": 0.5261,
     "dd15_share": 0.3212,
     "rel_median": -0.0044,
     "below_market_share": 0.5257
    },
    "middle|below|up": {
     "n": 33822,
     "median": 0.0012,
     "q25": -0.0786,
     "q75": 0.0846,
     "down_share": 0.4953,
     "dd15_share": 0.3349,
     "rel_median": 0.0008,
     "below_market_share": 0.4954
    },
    "middle|inside|down": {
     "n": 64870,
     "median": -0.0053,
     "q25": -0.0812,
     "q75": 0.0747,
     "down_share": 0.5188,
     "dd15_share": 0.2868,
     "rel_median": -0.0023,
     "below_market_share": 0.5129
    },
    "middle|inside|up": {
     "n": 55988,
     "median": 0.0029,
     "q25": -0.0749,
     "q75": 0.0856,
     "down_share": 0.4888,
     "dd15_share": 0.279,
     "rel_median": -0.0001,
     "below_market_share": 0.5003
    },
    "middle|above|down": {
     "n": 65043,
     "median": -0.0247,
     "q25": -0.1137,
     "q75": 0.0576,
     "down_share": 0.5836,
     "dd15_share": 0.3687,
     "rel_median": -0.0108,
     "below_market_share": 0.5501
    },
    "middle|above|up": {
     "n": 64862,
     "median": -0.0201,
     "q25": -0.1076,
     "q75": 0.0631,
     "down_share": 0.5681,
     "dd15_share": 0.3854,
     "rel_median": -0.0095,
     "below_market_share": 0.5472
    },
    "upper|below|down": {
     "n": 873,
     "median": -0.0147,
     "q25": -0.0895,
     "q75": 0.0515,
     "down_share": 0.5487,
     "dd15_share": 0.26,
     "rel_median": -0.0144,
     "below_market_share": 0.5613
    },
    "upper|below|up": {
     "n": 482,
     "median": 0.0,
     "q25": -0.0997,
     "q75": 0.0785,
     "down_share": 0.5,
     "dd15_share": 0.2759,
     "rel_median": -0.0141,
     "below_market_share": 0.5705
    },
    "upper|inside|down": {
     "n": 13221,
     "median": -0.0101,
     "q25": -0.0843,
     "q75": 0.0703,
     "down_share": 0.5369,
     "dd15_share": 0.2636,
     "rel_median": -0.0044,
     "below_market_share": 0.5234
    },
    "upper|inside|up": {
     "n": 7958,
     "median": -0.0028,
     "q25": -0.0726,
     "q75": 0.0803,
     "down_share": 0.5099,
     "dd15_share": 0.2302,
     "rel_median": -0.0042,
     "below_market_share": 0.5197
    },
    "upper|above|down": {
     "n": 56143,
     "median": -0.0239,
     "q25": -0.1065,
     "q75": 0.0603,
     "down_share": 0.5831,
     "dd15_share": 0.3325,
     "rel_median": -0.0171,
     "below_market_share": 0.5747
    },
    "upper|above|up": {
     "n": 36297,
     "median": -0.0174,
     "q25": -0.0984,
     "q75": 0.0674,
     "down_share": 0.5601,
     "dd15_share": 0.3124,
     "rel_median": -0.0151,
     "below_market_share": 0.5684
    }
   }
  }
 ],
 "note": "四条登记规则在判定段都没有通过，这里只列条件、价位和历史统计。"
}; });
