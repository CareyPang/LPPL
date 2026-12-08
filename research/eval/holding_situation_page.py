"""把 holding_situation_v1 的判定段结果和全样本情况格子写成个股页读的 holding-situation-stats.js。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

NAMES = {"H1": "三买位置", "H2": "三卖位置", "H3": "回踩", "H4": "跌破中枢下沿"}
CONDS = {
    "H1": "出现三买位置；之后收盘跌回中枢上沿以下，或满 20 个交易日，算结束",
    "H2": "出现三卖位置；看之后 20 个交易日",
    "H3": "收盘回到 10 日前低上方 1.5 倍日均振幅以内并高于前一日收盘，大盘不是熊市，收盘不在中枢下方；之后收盘跌破 10 日前低，或满 20 个交易日，算结束",
    "H4": "前一日收盘在中枢内部或上方，当日收盘跌破中枢下沿；看之后 20 个交易日",
}
HEADER = """/* 由 research/eval/holding_situation_page.py 生成，不要手改。
   口径见 docs/preregistration_holding_situation.md，结果见 reports/holding_situation/。 */
(function (root, factory) {
  var data = factory();
  if (typeof module === 'object' && module.exports) module.exports = data;
  else root.HoldingSituationStats = data;
})(typeof self !== 'undefined' ? self : this, function () { return %s; });
"""


def pct(v: float) -> str:
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v) * 100:.2f}%"


def rule(rid: str, r: dict) -> dict:
    m = r["main"]
    sell = rid in ("H2", "H4")
    lo, hi = m["excess_ci"]
    result = (f"平均超额 {pct(m['excess_mean'])}（区间 {pct(lo)} 至 {pct(hi)}），超额为正的占 "
              f"{m['positive_share'] * 100:.1f}%，门槛是区间下界大于 0 并且占比不低于 55%")
    if sell and m["excess_mean"] < 0:
        result += f"；触发之后 20 个交易日这些股票平均比同日其他股票多涨 {abs(m['excess_mean']) * 100:.2f}%"
    return {"id": rid, "name": NAMES[rid], "cond": CONDS[rid], "passed": bool(r["passed"]),
            "verdict": "通过" if r["passed"] else "未通过", "n": m["n"], "result": result,
            "detail": f"判定段 {m['months']} 个月、{m['n']:,} 次可成交的触发，对照是同日没有触发的股票持有 20 个交易日的中位数，扣 0.3% 往返成本。{result}。"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path, default=Path("reports/holding_situation"))
    parser.add_argument("--out", type=Path, default=Path("frontend/app/holding-situation-stats.js"))
    args = parser.parse_args()
    judge = json.loads((args.dir / "judge.json").read_text(encoding="utf-8"))
    full = json.loads((args.dir / "full.json").read_text(encoding="utf-8"))
    table = full["cells"]["all"]
    rounded = lambda d: {k: (v if k == "n" else round(v, 4)) for k, v in d.items()}  # noqa: E731
    rules = [rule(rid, judge["rules"][rid]) for rid in NAMES]
    data = {
        "schema": "holding_situation_page_v1", "b": full["b"], "window": full["window"], "judge_window": judge["window"],
        "stock_days": full["stock_days"], "every_stock_day": rounded(table["every_stock_day"]),
        "cells": {k: rounded(v) for k, v in table["cells"].items()}, "rules": rules,
        "regimes": [{"name": name, "cells": {k: rounded(v) for k, v in full["cells"][key]["cells"].items()}}
                    for key, name in (("bull", "上证牛市时"), ("range", "上证震荡时"), ("bear", "上证熊市时"))],
        "note": "" if any(r["passed"] for r in rules) else "四条登记规则在判定段都没有通过，这里只列条件、价位和历史统计。",
    }
    args.out.write_text(HEADER % json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
