"""预登记检验 short_term_sentiment_v1：情绪、连板高度、行业内角色，次日买入之后 1–5 日的走势。

登记见 docs/preregistration_short_term_sentiment.md。只读 baostock 逐股日线目录（可给多个，按日期拼接）。
"""

from __future__ import annotations

import argparse
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np
import pandas as pd

START, END = "2014-11-03", "2026-11-27"
SEGMENTS = (
    ("2014-11-03", "2018-12-31"),
    ("2019-01-01", "2021-12-31"),
    ("2022-01-01", "2026-11-27"),
)
SEED, DRAWS = 20261211, 5000
TESTS = 7
LEVEL = 1 - 0.05 / TESTS
COST = 0.003
HORIZONS = (1, 3, 5)
COLS = [
    "date",
    "code",
    "open",
    "high",
    "low",
    "close",
    "preclose",
    "volume",
    "amount",
    "tradestatus",
    "isST",
]


def limit_pct(code: str, date: str) -> float:
    symbol = code.split(".")[-1]
    if symbol.startswith("688"):
        return 0.20
    if symbol.startswith(("300", "301")) and date >= "2020-08-24":
        return 0.20
    return 0.10


def _round(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def limit_prices(preclose: float, pct: float) -> tuple[float, float]:
    base = Decimal(str(preclose))
    return _round(base * Decimal(str(1 + pct))), _round(base * Decimal(str(1 - pct)))


def stock_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """一只股票在信号日范围内的逐日行；frame 为该股按日期排序的原始日线。"""
    f = frame[(frame.tradestatus == 1) & (frame.volume > 0) & (frame.preclose > 0)].reset_index(
        drop=True
    )
    n = len(f)
    if n < 68:
        return pd.DataFrame()
    code = f.code.iloc[0]
    dates = f.date.to_numpy()
    close, opn, pre = f.close.to_numpy(float), f.open.to_numpy(float), f.preclose.to_numpy(float)
    high, low = f.high.to_numpy(float), f.low.to_numpy(float)
    adj = np.cumprod(close / pre)
    open_adj = opn * adj / close
    lims = [limit_prices(p, limit_pct(code, d)) for p, d in zip(pre, dates, strict=True)]
    up, down = np.array([x[0] for x in lims]), np.array([x[1] for x in lims])
    is_limit = close >= up - 1e-9
    broke = (high >= up - 1e-9) & ~is_limit
    is_down = close <= down + 1e-9
    one_word_down = is_down & (high <= down + 1e-9) & (low >= down - 1e-9)
    streak = np.zeros(n, dtype=int)
    for i in range(n):
        streak[i] = (streak[i - 1] + 1 if i else 1) if is_limit[i] else 0
    eligible = (f.isST.to_numpy() == 0) & (np.arange(n) >= 60)
    days = pd.to_datetime(dates).to_numpy()

    def ahead(values: np.ndarray, k: int, fill) -> np.ndarray:
        out = np.full(n, fill, dtype=values.dtype if fill is not np.nan else float)
        out[: n - k] = values[k:]
        return out

    buy = ahead(open_adj, 1, np.nan)
    buyable = ~ahead(opn >= up - 1e-9, 1, True) & ~np.isnan(buy)
    span = (ahead(days, 6, np.datetime64("NaT", "ns")) - days) / np.timedelta64(1, "D")
    buyable &= span <= 20
    out = {
        "date": dates,
        "code": code,
        "eligible": eligible,
        "limit": is_limit,
        "broke": broke,
        "down": is_down,
        "streak": streak,
        "ret": close / pre - 1,
        "amount": f.amount.to_numpy(float),
        "prev_limit": np.r_[False, is_limit[:-1]],
        "prev_streak": np.r_[0, streak[:-1]],
        "prev_eligible": np.r_[False, eligible[:-1]],
        "prev_date": np.r_[[""], dates[:-1]],
        "next_date": np.r_[dates[1:], [""]],
        "buyable": buyable,
    }
    for k in HORIZONS:
        out[f"r{k}"] = ahead(adj, 1 + k, np.nan) / buy - 1
        out[f"stuck{k}"] = ahead(one_word_down, 1 + k, False)
    rows = pd.DataFrame(out)
    return rows[rows.date <= END]


def align_calendar(rows: pd.DataFrame) -> pd.DataFrame:
    """“昨日”“D+1”按全市场交易日对齐：上一有效行不是上一交易日的不算昨日涨停，
    下一有效行不是下一交易日的不可买入。"""
    days = set(rows.date) | set(rows.next_date) - {""}
    order = {d: i for i, d in enumerate(sorted(days))}
    here = rows.date.map(order)
    was_yesterday = rows.prev_date.map(order) == here - 1
    out = rows.copy()
    out["prev_limit"] = rows.prev_limit & was_yesterday
    out["prev_eligible"] = rows.prev_eligible & was_yesterday
    out["prev_streak"] = rows.prev_streak.where(was_yesterday, 0)
    out["buyable"] = rows.buyable & (rows.next_date.map(order) == here + 1)
    return out


def load_rows(dirs: list[Path]) -> pd.DataFrame:
    parts = []
    for name in sorted({p.name for d in dirs for p in d.glob("*.csv")}):
        frames = [
            pd.read_csv(d / name, usecols=COLS, dtype={"date": str, "code": str})
            for d in dirs
            if (d / name).exists()
        ]
        frame = (
            pd.concat([x for x in frames if len(x)], ignore_index=True)
            if any(len(x) for x in frames)
            else None
        )
        if frame is None:
            continue
        rows = stock_rows(frame.drop_duplicates("date").sort_values("date"))
        if len(rows):
            parts.append(rows)
    return pd.concat(parts, ignore_index=True)


def attach_industry(rows: pd.DataFrame, history: pd.DataFrame) -> pd.DataFrame:
    """按生效日期取申万二级；history 列为 code,start,ind（六位代码，前四位是二级）。"""
    hist = history.assign(
        _d=pd.to_datetime(history["start"]), l2=history["ind"].astype(str).str[:4]
    )
    hist = hist[["code", "_d", "l2"]].sort_values("_d")
    left = rows.assign(_d=pd.to_datetime(rows.date), _c=rows.code.str[-6:]).sort_values("_d")
    merged = pd.merge_asof(left, hist, on="_d", left_by="_c", right_by="code", suffixes=("", "_h"))
    return (
        merged.drop(columns=["_d", "_c", "code_h"], errors="ignore")
        .sort_values(["date", "code"])
        .reset_index(drop=True)
    )


def boot_mean_diff(a: pd.Series, b: pd.Series | None, level: float) -> dict:
    """a（和 b）是以日期为索引的当日值；按月整块重抽，返回均值（或 a−b 均值之差）的区间。"""
    if a.empty or (b is not None and b.empty):
        return {"n": int(len(a)), "n_b": int(len(b)) if b is not None else None}
    months = sorted(set(a.index.str[:7]) | (set(b.index.str[:7]) if b is not None else set()))
    pos = {m: i for i, m in enumerate(months)}

    def sums(s: pd.Series) -> tuple[np.ndarray, np.ndarray]:
        total, count = np.zeros(len(months)), np.zeros(len(months))
        idx = np.array([pos[m] for m in s.index.str[:7]])
        np.add.at(total, idx, s.to_numpy())
        np.add.at(count, idx, 1)
        return total, count

    rng = np.random.default_rng(SEED)
    draw = rng.integers(0, len(months), (DRAWS, len(months)))
    sa, ca = sums(a)
    with np.errstate(invalid="ignore", divide="ignore"):
        stat = sa[draw].sum(1) / ca[draw].sum(1)
        point = float(a.mean())
        if b is not None:
            sb, cb = sums(b)
            stat = stat - sb[draw].sum(1) / cb[draw].sum(1)
            point -= float(b.mean())
    stat = stat[np.isfinite(stat)]
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    return {
        "n": int(len(a)),
        "n_b": int(len(b)) if b is not None else None,
        "months": len(months),
        "point": point,
        "ci": [float(np.quantile(stat, lo)), float(np.quantile(stat, hi))],
    }


def _segments(s: pd.Series) -> list[pd.Series]:
    return [s[(s.index >= a) & (s.index <= b)] for a, b in SEGMENTS]


def verdict(
    test: dict,
    groups: dict[str, pd.Series],
    min_n: dict[str, int],
    long_sides: list[str],
    diff: bool,
) -> dict:
    """test 为全样本区间；groups 为各组以日期为索引的当日超额，groups_abs 另存绝对值。"""
    names = list(groups)
    seg_points = []
    for i in range(len(SEGMENTS)):
        parts = [_segments(groups[n])[i] for n in names]
        if any(p.empty for p in parts):
            seg_points.append(None)
            continue
        seg_points.append(
            float(parts[0].mean() - parts[1].mean()) if diff else float(parts[0].mean())
        )
    enough = all(len(groups[n]) >= min_n[n] for n in names)
    excludes_zero = "ci" in test and (test["ci"][0] > 0 or test["ci"][1] < 0)
    same_sign = excludes_zero and all(
        p is not None and np.sign(p) == np.sign(test["point"]) for p in seg_points
    )
    return {
        **test,
        "segments": seg_points,
        "enough": bool(enough),
        "distinguishable": bool(enough and excludes_zero and same_sign),
        "long_sides": long_sides,
    }


def tradable_side(absolute: pd.Series) -> dict:
    """买入一侧：当日绝对涨跌幅均值扣成本后是否 > 0（95% 区间下界 > 0 且三段都 > 0）。"""
    net = absolute - COST
    test = boot_mean_diff(net, None, 0.95)
    segs = [float(s.mean()) if len(s) else None for s in _segments(net)]
    ok = "ci" in test and test["ci"][0] > 0 and all(s is not None and s > 0 for s in segs)
    return {**test, "segments": segs, "net_positive": bool(ok)}


def daily_tables(rows: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (每日情绪读数与状态, 每日涨停篮子的超额与绝对涨跌幅)。"""
    e = rows[rows.eligible]
    g = e.groupby("date")
    n_limit, n_broke = g["limit"].sum(), g["broke"].sum()
    prev = e[e.prev_limit & e.prev_eligible]
    gp = prev.groupby("date")
    sent = pd.DataFrame(
        {
            "n_limit": n_limit,
            "n_down": g["down"].sum(),
            "break_rate": n_broke / (n_limit + n_broke).where((n_limit + n_broke) > 0),
            "promote_rate": gp["limit"].mean(),
            "prev_limit_ret": gp["ret"].mean(),
            "max_streak": g["streak"].max(),
        }
    ).sort_index()
    sent["prev_max_streak"] = sent.max_streak.shift(1)
    top = prev.join(sent["prev_max_streak"].rename("_top"), on="date")
    top = top[top.prev_streak == top["_top"]].groupby("date")["limit"].any()
    sent["leader_broke"] = (~top.reindex(sent.index).fillna(False).astype(bool)) & (
        sent.prev_max_streak >= 5
    )
    sent["height_day"] = sent.prev_max_streak >= 5
    for name in ("break_rate", "promote_rate", "prev_limit_ret", "n_limit", "n_down", "max_streak"):
        s = sent[name]
        pct = s.rolling(251, min_periods=251).apply(lambda w: (w[:-1] <= w[-1]).mean(), raw=True)
        sent[f"{name}_state"] = np.where(pct >= 2 / 3, "high", np.where(pct <= 1 / 3, "low", "mid"))
        sent.loc[pct.isna(), f"{name}_state"] = "na"

    ok = e[e.buyable]
    cols = [f"r{k}" for k in HORIZONS]
    market = ok.groupby("date")[cols].median()
    picked = ok[ok.limit]
    basket = picked.groupby("date")[cols].mean()
    basket["count"] = picked.groupby("date").size()
    chain = picked[picked.streak >= 2].groupby("date")[cols].mean().add_suffix("_chain")
    basket = basket.join(market.add_suffix("_mkt")).join(chain)
    for k in HORIZONS:
        basket[f"x{k}"] = basket[f"r{k}"] - basket[f"r{k}_mkt"]
        basket[f"x{k}_chain"] = basket[f"r{k}_chain"] - basket[f"r{k}_mkt"]
    basket = basket[basket["count"] >= 5]
    return sent[sent.index >= START], basket[basket.index >= START]


def role_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """逐股的角色行，带相对同行业当天对照组中位数的超额。"""
    e = rows[rows.eligible & rows.l2.notna()].copy()
    key = ["date", "l2"]
    e["n_limit"] = e.groupby(key)["limit"].transform("sum")
    active = e[e.n_limit >= 3].copy()
    top = active[active.limit].groupby(key)["streak"].transform("max")
    active["top"] = top.reindex(active.index)
    lead = active.limit & (active.streak == active.top) & (active.top >= 2)
    ties = lead.groupby([active.date, active.l2]).transform("sum")
    active["role"] = np.where(lead & (ties <= 2), "leader", "")
    cand = active[(active.ret >= 0.05) & (active.role == "") & active.amount.notna()]
    core = cand.loc[cand.groupby(key)["amount"].idxmax()].index
    active.loc[core, "role"] = "core"
    active.loc[active.limit & (active.role == ""), "role"] = "follower"
    cols = [f"r{k}" for k in HORIZONS]
    ctl = active[(active.ret < 0.05) & ~active.limit & active.buyable]
    control = ctl.groupby(key)[cols].median().add_suffix("_ctl")
    control["n_ctl"] = ctl.groupby(key).size()
    out = active[active.role != ""].join(control, on=key)
    out = out[out.n_ctl >= 5]
    for k in HORIZONS:
        out[f"x{k}"] = out[f"r{k}"] - out[f"r{k}_ctl"]
    return out


def _describe(frame: pd.DataFrame, prefix: str = "x") -> dict:
    return {
        f"{prefix}{k}_mean": float(frame[f"{prefix}{k}"].mean())
        for k in HORIZONS
        if f"{prefix}{k}" in frame
    }


def summarise(rows: pd.DataFrame) -> dict:
    rows = align_calendar(rows)
    sent, basket = daily_tables(rows)
    rows = rows[rows.date >= START]
    joined = basket.join(sent, how="inner")
    result: dict = {
        "schema": "short_term_sentiment_v1",
        "window": [START, END],
        "segments": [list(s) for s in SEGMENTS],
        "level": LEVEL,
        "cost": COST,
        "days": int(len(joined)),
        "basket_unbuyable_share": float(1 - rows[rows.eligible & rows.limit].buyable.mean()),
        "tests": {},
        "descriptive": {},
    }

    def two_groups(
        name: str,
        a: pd.DataFrame,
        b: pd.DataFrame,
        labels: tuple[str, str],
        min_n: dict,
        long_sides: list[str],
    ) -> None:
        groups = {labels[0]: a["x1"], labels[1]: b["x1"]}
        test = verdict(
            boot_mean_diff(a["x1"], b["x1"], LEVEL), groups, min_n, long_sides, diff=True
        )
        test["sides"] = {
            label: {
                **_describe(part),
                **_describe(part, "r"),
                "tradable": tradable_side(part["r1"]),
            }
            for label, part in zip(labels, (a, b), strict=True)
        }
        result["tests"][name] = test

    for name in ("break_rate", "promote_rate", "prev_limit_ret"):
        state = joined[f"{name}_state"]
        two_groups(
            name,
            joined[state == "high"],
            joined[state == "low"],
            ("high", "low"),
            {"high": 200, "low": 200},
            ["high", "low"],
        )
    height = joined[joined.height_day]
    two_groups(
        "leader_broke",
        height[height.leader_broke],
        height[~height.leader_broke],
        ("broke", "held"),
        {"broke": 100, "held": 100},
        ["broke"],
    )

    roles = role_rows(rows)
    result["roles_unbuyable_share"] = {
        r: float(1 - g.buyable.mean()) for r, g in roles.groupby("role")
    }
    tradable = roles[roles.buyable]
    for role in ("leader", "core", "follower"):
        part = tradable[tradable.role == role]
        daily = part.groupby("date")[
            [f"x{k}" for k in HORIZONS] + [f"r{k}" for k in HORIZONS]
        ].mean()
        test = verdict(
            boot_mean_diff(daily["x1"], None, LEVEL),
            {role: daily["x1"]},
            {role: 300},
            [role],
            diff=False,
        )
        test["stocks"] = int(len(part))
        test["sides"] = {
            role: {
                **_describe(daily),
                **_describe(daily, "r"),
                "tradable": tradable_side(daily["r1"]),
                "stuck1_share": float(part.stuck1.mean()) if len(part) else None,
            }
        }
        result["tests"][role] = test

    for test in result["tests"].values():
        sides = {s: test["sides"][s]["tradable"]["net_positive"] for s in test["long_sides"]}
        test["verdict"] = (
            "没有可分辨的差别"
            if not test["distinguishable"]
            else "可以参与：" + "、".join(s for s, ok in sides.items() if ok)
            if any(sides.values())
            else "有差别但扣成本后不赚钱"
        )
    desc = result["descriptive"]
    for name in ("n_limit", "n_down", "max_streak"):
        state = joined[f"{name}_state"]
        desc[name] = {
            s: {"n": int((state == s).sum()), **_describe(joined[state == s])}
            for s in ("high", "low")
        }
    desc["chain_basket"] = {f"x{k}_mean": float(joined[f"x{k}_chain"].mean()) for k in HORIZONS}
    desc["basket_by_year"] = {
        y: {"n": int(len(g)), **_describe(g), **_describe(g, "r")}
        for y, g in joined.groupby(joined.index.str[:4])
    }
    desc["stuck1_share_basket"] = float(
        rows[rows.eligible & rows.limit & rows.buyable].stuck1.mean()
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    parser.add_argument(
        "--industry", type=Path, default=Path("data/market/sw_industry_history.csv")
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = load_rows(args.stocks)
    rows = attach_industry(rows, pd.read_csv(args.industry, dtype=str))
    result = summarise(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v["verdict"] for k, v in result["tests"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
