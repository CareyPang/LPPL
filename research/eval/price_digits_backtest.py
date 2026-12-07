"""盘口数字 price_digits_v1 的事后回测，复算 docs/price_digits_v1.md 第 4 节的表。

只读 baostock 逐股日线目录（可给多个，按日期拼接）。不是预登记检验：标准用 2015–2018 年选定，
2019–2021、2022–2025 两段只验证。超额 = 之后 20 个交易日涨跌 − 同期全市场等权平均。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.data import price_digits as pdg

WINDOWS, VOLS, WAITS = (20, 60, 120), (1.0, 1.2, 1.5, 2.0), (5, 10, 20)
HOLD, COST, START = 20, 0.003, "2015-01-01"
PERIODS = (("2015-2018", "2019-01-01"), ("2019-2021", "2022-01-01"), ("2022-2025", "9999"))
IND_WINDOW, IND_MIN = 60, 15
COLS = ["date", "high", "low", "close", "preclose", "volume", "tradestatus"]
_MAX = 400000
_LUT = np.array([pdg.classify(c) != "" for c in range(_MAX)])


def is_pattern(prices) -> np.ndarray:
    cents = np.rint(np.asarray(prices, float) * 100).astype(np.int64)
    return (cents > 0) & (cents < _MAX) & _LUT[np.clip(cents, 0, _MAX - 1)]


def period(dates: pd.Series) -> pd.Series:
    return pd.Series(np.select([dates < end for _, end in PERIODS[:-1]], [n for n, _ in PERIODS[:-1]], PERIODS[-1][0]),
                     index=dates.index)


def load_panel(dirs: list[Path]) -> pd.DataFrame:
    parts = []
    for name in sorted({p.name for d in dirs for p in d.glob("*.csv")}):
        frames = [pd.read_csv(d / name, usecols=COLS, dtype={"date": str}) for d in dirs if (d / name).exists()]
        frames = [f for f in frames if len(f)]
        if not frames:
            continue
        g = pd.concat(frames, ignore_index=True).drop_duplicates("date").sort_values("date")
        g = g[(g.tradestatus == 1) & (g.high > 0) & (g.volume > 0)].dropna(subset=["high", "low", "close", "preclose"])
        g.insert(0, "code", name[:-4][-6:])
        parts.append(g.drop(columns="tradestatus"))
    return pd.concat(parts, ignore_index=True)


def adjust(g: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """用前收盘推出除权系数，把最高、最低、收盘折算到同一口径。"""
    close, pre = g["close"].to_numpy(float), g["preclose"].to_numpy(float)
    ratio = np.ones(len(g))
    ratio[1:] = pre[1:] / close[:-1]
    factor = np.cumprod(ratio)
    return g["high"].to_numpy(float) / factor, g["low"].to_numpy(float) / factor, close / factor


def _nine(close: np.ndarray, down: bool) -> np.ndarray:
    out = np.zeros(len(close), dtype=int)
    for i in range(4, len(close)):
        ok = close[i] < close[i - 4] if down else close[i] > close[i - 4]
        out[i] = out[i - 1] + 1 if ok else 0
    return out >= 9


def events(panel: pd.DataFrame) -> pd.DataFrame:
    """每个“区间极值 + CCI”事件一行；r_/x_ 列是各放量倍数 × 等待期下确认之后的收益和超额。"""
    ret = panel["close"] / panel["preclose"] - 1
    market = np.log1p(ret[ret.abs() < 0.35].groupby(panel["date"]).mean().sort_index()).cumsum()
    rows = []
    for code, g in panel.groupby("code", sort=False):
        n = len(g)
        if n < 40:
            continue
        dates = g["date"].to_numpy()
        m = market.reindex(dates).ffill().to_numpy()
        ah, al, ac = adjust(g)
        close, pre, vol = (g[c].to_numpy(float) for c in ("close", "preclose", "volume"))
        tp = pd.Series((ah + al + ac) / 3)
        mad = tp.rolling(pdg.CCI_N).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
        cci = ((tp - tp.rolling(pdg.CCI_N).mean()) / (0.015 * mad)).to_numpy()
        vr = vol / pd.Series(vol).shift(1).rolling(5).mean().to_numpy()
        up = (close >= pre * 1.095) & (close == g["high"].to_numpy(float))
        down = (close <= pre * 0.905) & (close == g["low"].to_numpy(float))
        for side, a, raw in (("bottom", al, g["low"].to_numpy(float)), ("top", ah, g["high"].to_numpy(float))):
            bottom = side == "bottom"
            s, win = pd.Series(a), np.zeros(n, dtype=int)
            for w in WINDOWS:
                prior = (s.shift(1).rolling(w).min() if bottom else s.shift(1).rolling(w).max()).to_numpy()
                win[(a < prior) if bottom else (a > prior)] = w
            idx = np.flatnonzero((win > 0) & ((cci < -100) if bottom else (cci > 100)))
            if not len(idx):
                continue
            nine, pattern = _nine(ac, bottom), is_pattern(raw[idx])
            for t, pat in zip(idx, pattern, strict=True):
                rec = [code, dates[t], side, bool(pat), win[t], bool(nine[t])]
                end = min(t + max(WAITS), n - 1)
                if bottom:
                    broken = np.flatnonzero(al[t + 1:end + 1] < al[t])
                    cross = (ac[t + 1:end + 1] > ah[t]) & ~up[t + 1:end + 1]
                else:
                    broken = np.flatnonzero(ah[t + 1:end + 1] > ah[t])
                    cross = (ac[t + 1:end + 1] < al[t]) & ~down[t + 1:end + 1]
                dead = broken[0] if len(broken) else 10 ** 6
                for vk in VOLS:
                    hit = np.flatnonzero(cross & (vr[t + 1:end + 1] >= vk))
                    for wait in WAITS:
                        j = t + 1 + hit[0] if len(hit) else n
                        if not len(hit) or hit[0] >= wait or hit[0] > dead or j + HOLD > n - 1:
                            rec += [np.nan, np.nan]
                            continue
                        if bottom:  # 收盘跌回该 K 线最高价以下离场，最多持有 HOLD 日
                            out = np.flatnonzero(ac[j + 1:j + HOLD + 1] < ah[t])
                            x = j + 1 + out[0] if len(out) else j + HOLD
                            r = ac[x] / ac[j] - 1 - COST
                        else:
                            x = j + HOLD
                            r = ac[x] / ac[j] - 1
                        rec += [r, r - (np.exp(m[x] - m[j]) - 1)]
                rows.append(rec)
    names = [f"{p}_{vk}_{wait}" for vk in VOLS for wait in WAITS for p in ("r", "x")]
    out = pd.DataFrame(rows, columns=["code", "date", "side", "pattern", "window", "nine"] + names)
    out = out[out["date"] >= START].reset_index(drop=True)
    out["period"] = period(out["date"])
    return out


def industry_days(panel: pd.DataFrame, industry: pd.DataFrame) -> pd.DataFrame:
    """申万二级行业（按当时归属）每天创 60 日新高的占比，和之后 20 日行业相对全市场的超额。"""
    d = panel.sort_values(["code", "date"]).reset_index(drop=True)
    by = d.groupby("code")
    factor = (d["preclose"] / by["close"].shift(1)).fillna(1.0).groupby(d["code"]).cumprod()
    d["ah"], d["ac"] = d["high"] / factor, d["close"] / factor
    by = d.groupby("code")
    d["top"] = d["ah"] > by["ah"].transform(lambda s: s.shift(1).rolling(IND_WINDOW, min_periods=IND_WINDOW).max())
    d["f20"] = by["ac"].shift(-HOLD) / d["ac"] - 1
    d = d[d["date"] >= START].sort_values("date")
    market = d.groupby("date")["f20"].mean().rename("market")  # 全市场，含没有行业归属的股票
    hist = industry.assign(_d=pd.to_datetime(industry["start"]))[["code", "_d", "l2"]].sort_values("_d")
    d = pd.merge_asof(d.assign(_d=pd.to_datetime(d["date"])), hist, on="_d", by="code").dropna(subset=["l2"])
    g = d.groupby(["date", "l2"]).agg(n=("code", "size"), k=("top", "sum"), f=("f20", "mean")).reset_index().join(market, on="date")
    g = g[g["n"] >= IND_MIN].dropna(subset=["f"])
    g["share"], g["x"], g["period"] = g["k"] / g["n"], g["f"] - g["market"], period(g["date"])
    return g


def _cell(x: pd.Series) -> dict[str, float]:
    x = x.dropna()
    return {"n": int(len(x)), "excess_pct": round(float(x.mean()) * 100, 2) if len(x) else None,
            "negative_pct": round(float((x < 0).mean()) * 100, 1) if len(x) else None}


def summarize(ev: pd.DataFrame, ind: pd.DataFrame | None = None) -> dict:
    names = [n for n, _ in PERIODS]
    top = ev[(ev["side"] == "top") & (ev["window"] == pdg.WINDOW)]
    col = f"x_{pdg.TOP['vol']}_{pdg.TOP['wait']}"
    result = {
        "top_warn": {("pattern" if pat else "plain"): {p: _cell(top.loc[(top["pattern"] == pat) & (top["period"] == p), col])
                                                       for p in names} for pat in (False, True)},
        "top_warn_all": {p: _cell(top.loc[top["period"] == p, col]) for p in names},
        "top_events": {p: int((top["period"] == p).sum()) for p in names},
    }
    grid = []
    bottom = ev[ev["side"] == "bottom"]
    for w in WINDOWS:
        for nine in (False, True):
            part = bottom[(bottom["window"] >= w) & (bottom["nine"] | (not nine))]
            for vk in VOLS:
                for wait in WAITS:
                    for kind, rows in (("pattern", part[part["pattern"]]), ("plain", part[~part["pattern"]])):
                        row = {"kind": kind, "window": w, "nine": nine, "vol": vk, "wait": wait}
                        row.update({p: _cell(rows.loc[rows["period"] == p, f"x_{vk}_{wait}"])["excess_pct"] for p in names})
                        grid.append(row)
    result["bottom_grid"] = grid
    if ind is not None:
        result["industry"] = {
            label: {p: {"days": int(len(s := ind[(ind["share"] >= lo) & (ind["share"] < hi) & (ind["period"] == p)])),
                        "excess_pct": round(float(s["x"].mean()) * 100, 2) if len(s) else None} for p in names}
            for label, lo, hi in (("30-40", pdg.IND_WATCH, pdg.IND_ALERT), ("40+", pdg.IND_ALERT, 9.0))
        }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stocks", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    panel = load_panel(args.stocks)
    result = summarize(events(panel), industry_days(panel, pdg.load_industry()))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("top_warn", "industry")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
