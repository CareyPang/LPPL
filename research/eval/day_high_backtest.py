"""当日最高价数字（不要求新高）与冲高回落的回测；结果见 docs/price_digits_v1.md。

用法：python -m research.eval.day_high_backtest --stocks DIR [DIR ...]
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from research.data import price_digits as pdg
from research.eval import price_digits_backtest as bt

UP, BACK, MIN_MEMBERS, SHARE = (pdg.SPIKE[k] for k in ("up", "back", "min_members", "alert"))


# 电子、计算机、通信的申万一级代码前两位；2021 年改版前的旧代码在名称表里查不到，按代码归类
TECH_PREFIX = ("27", "71", "73")


def _by_period(frame: pd.DataFrame) -> list[tuple[str, int, float]]:
    stats = frame.groupby("period")["x"].agg(["size", "mean"])
    return [(p, int(r["size"]), round(r["mean"] * 100, 2)) for p, r in stats.iterrows()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    d = bt.load_panel(parser.parse_args().stocks).sort_values(["code", "date"]).reset_index(drop=True)
    factor = (d["preclose"] / d.groupby("code")["close"].shift(1)).fillna(1.0).groupby(d["code"]).cumprod()
    d["ac"] = d["close"] / factor
    d["f20"] = d.groupby("code")["ac"].shift(-20) / d["ac"] - 1
    d["pat"] = bt.is_pattern(d["high"])
    d["rnd"] = np.rint(d["high"] * 100).astype(int) % 100 == 0
    d["spike"] = (d["high"] / d["preclose"] - 1 >= UP - 1e-9) & (d["close"] / d["high"] - 1 <= -BACK + 1e-9)
    d = d.loc[d["date"] >= "2015-01-01"].copy()
    d["x"] = d["f20"] - d.groupby("date")["f20"].transform("mean")
    d["period"] = bt.period(d["date"])
    kinds = (("形态", d["pat"]), ("整数", d["rnd"]), ("普通", ~d["pat"] & ~d["rnd"]))
    for label, mask in (("任何一天", pd.Series(True, index=d.index)), ("冲高回落", d["spike"])):
        for kind, k in kinds:
            print(label, kind, _by_period(d.loc[mask & k]))

    ind = pdg.load_industry()
    hist = ind.assign(_d=pd.to_datetime(ind["start"]))[["code", "_d", "l2"]].sort_values("_d")
    e = pd.merge_asof(d.assign(_d=pd.to_datetime(d["date"])).sort_values("_d"), hist, on="_d", by="code").dropna(subset=["l2"])
    ind1 = ind.assign(_d=pd.to_datetime(ind["start"]))[["code", "_d", "ind"]].sort_values("_d")
    t = pd.merge_asof(d.assign(_d=pd.to_datetime(d["date"])).sort_values("_d"), ind1, on="_d", by="code")
    t = t.loc[t["ind"].str[:2].isin(TECH_PREFIX)].groupby("date").agg(n=("code", "size"), spike=("spike", "sum"), f=("f20", "mean"))
    t = t.join(d.groupby("date")["f20"].mean().rename("market")).dropna(subset=["f"]).reset_index()
    t["x"] = t["f"] - t["market"]
    t["period"] = bt.period(t["date"])
    print("科技（电子、计算机、通信）冲高回落占比达到警告线", _by_period(t.loc[t["spike"] >= SHARE * t["n"]]))
    print("科技未达到警告线", _by_period(t.loc[t["spike"] < SHARE * t["n"]]))
    e["both"] = (e["pat"] | e["rnd"]) & e["spike"]
    market = d.groupby("date")["f20"].mean().rename("market")
    g = e.groupby(["date", "l2"]).agg(n=("code", "size"), both=("both", "sum"), spike=("spike", "sum"), f=("f20", "mean"))
    g = g.reset_index().join(market, on="date")
    g = g.loc[g["n"] >= MIN_MEMBERS].dropna(subset=["f"])
    g["x"] = g["f"] - g["market"]
    g["period"] = bt.period(g["date"])
    hot = g.loc[g["spike"] >= SHARE * g["n"]]
    share = hot["both"] / hot["spike"]
    print("行业冲高回落占比达到警告线", _by_period(hot))
    print("  其中形态或整数占比 < 15%", _by_period(hot.loc[share < 0.15]))
    print("  其中形态或整数占比 ≥ 15%", _by_period(hot.loc[share >= 0.15]))
    print("未达到警告线", _by_period(g.loc[g["spike"] < SHARE * g["n"]]))


if __name__ == "__main__":
    main()
