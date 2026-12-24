"""断板反包（通用定义）开发段摸底：前一天收盘是 2 连板以上，当天没涨停也没跌停，只含涨跌幅限制 10% 的股票。

这不是任何人的原始规则，只是最通用的日线定义；只用开发段（2017–2024），留存段不动。
输入是 short_term_types 的特征表（每行一只股票一天）。
用法：python -m research.eval.broken_board 特征表.parquet
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

DEV = ("2017-01-01", "2024-12-31")
COST = 0.003
VERSION = "broken_board_draft_v0"
MIN_STREAK = 2
TOP_N = 5


def pool(r: pd.DataFrame) -> pd.Series:
    return (r.pstreak >= MIN_STREAK) & ~r.lim & ~r.isdn & (r.pct < 0.15)


def top(r: pd.DataFrame, n: int = TOP_N) -> pd.DataFrame:
    """每天断板前连板数最高的 n 只；同板数取成交额大的。"""
    p = r[pool(r)]
    return p.sort_values(["date", "pstreak", "amt"], ascending=[True, False, False]).groupby("date").head(n)


def stats(r: pd.DataFrame) -> dict:
    """x2：次日开盘买、第三天收盘卖的收益；次日开盘就涨停的买不到，不计入。"""
    r = r.sort_values(["code", "date"])
    same = r.code.eq(r.code.shift(-1)) & r.nxt
    r = r.assign(next_lim=r.lim.shift(-1).where(same))
    r = r[(r.date >= DEV[0]) & (r.date <= DEV[1])]
    out = {}
    for name, part in (("all", r[pool(r)]), ("top", top(r)), ("base", r[~r.lim & ~r.isdn & (r.pct < 0.15)])):
        judged = part.dropna(subset=["next_lim"])
        net = part[~part.open_lim].x2.dropna() - COST
        out[name] = {
            "n": int(len(part)),
            "per_day": round(len(part) / r.date.nunique(), 2),
            "hit": round(float(judged.next_lim.mean()), 4),
            "net_mean": round(float(net.mean()), 5),
            "net_win": round(float((net > 0).mean()), 4),
        }
    return {"version": VERSION, "range": list(DEV), "cost": COST, **out}


if __name__ == "__main__":
    result = stats(pd.read_parquet(sys.argv[1]))
    out = Path("reports/broken_board")
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
