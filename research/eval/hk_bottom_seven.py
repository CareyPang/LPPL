"""港股底部七项的登记检验（docs/preregistration_hk_bottom_seven.md，hk_bottom_seven_v1）。

用法：
  python -m research.eval.hk_bottom_seven fetch   # 腾讯日线 -> data/research/hk_bottom_seven/*.csv
  python -m research.eval.hk_bottom_seven run     # 读上面的 csv -> reports/hk_bottom_seven/
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..features.bottom_feats import omori

DATA = Path("data/research/hk_bottom_seven")
OUT = Path("reports/hk_bottom_seven")
SYMS = {"HSCEI": "hkHSCEI", "HSI": "hkHSI", "HSTECH": "hkHSTECH", "VHSI": "hkVHSI"}
ITEMS = ("深度", "恐慌高", "恐慌回落", "强弱背离", "放量", "余震衰减", "止跌")
H, GAP, MIN_SHIFT, MIN_EVENTS, ALPHA = 120, 60, 250, 6, 0.05 / 3
PRIMARY = ("A 深度", "B 深度+恐慌回落", "C 三项以上")


def fetch(sym: str, start: str = "1995-01-01") -> pd.DataFrame:
    import requests

    rows: dict[str, list[float]] = {}
    end = ""
    for _ in range(8):
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,{start},{end},2000,qfq"
        body = requests.get(url, timeout=30).json()["data"][sym]
        bars = body.get("qfqday") or body.get("day") or []
        if not bars:
            break
        for bar in bars:
            rows[bar[0]] = [float(x) for x in bar[1:6]]
        if len(bars) < 2000:
            break
        end = (pd.Timestamp(bars[0][0]) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    frame = pd.DataFrame.from_dict(rows, orient="index", columns=["open", "close", "high", "low", "volume"]).sort_index()
    frame.index.name = "date"
    return frame


def closures() -> pd.DatetimeIndex:
    """全市场休市日：恒生指数那天是一根开高低收都等于前收的 K 线（腾讯把前一日收盘原样填进来）。"""
    hsi = pd.read_csv(DATA / "HSI.csv", index_col="date", parse_dates=True)
    flat = hsi[["open", "high", "low"]].eq(hsi["close"], axis=0).all(axis=1)
    return hsi.index[flat & hsi["close"].eq(hsi["close"].shift(1))]


def load(name: str) -> pd.DataFrame:
    """读原始日线，去掉全市场休市日（不是交易日）。单个指数自己缺数的日子保留，仍算一个交易日。"""
    frame = pd.read_csv(DATA / f"{name}.csv", index_col="date", parse_dates=True)
    return frame[~frame.index.isin(closures())]


def items(px: pd.DataFrame, vhsi: pd.Series) -> pd.DataFrame:
    """七项的逐日真假表，外加 valid（样本日里与未来无关的那部分条件）。只用当天及以前的数据。"""
    c = px["close"]
    v = vhsi.reindex(c.index).ffill()
    ma250 = c.rolling(250, min_periods=200).mean()
    dd = c / c.rolling(500, min_periods=120).max() - 1
    step = c.diff()
    rsi = 100 - 100 / (1 + step.clip(lower=0).ewm(alpha=1 / 14).mean() / (-step.clip(upper=0)).ewm(alpha=1 / 14).mean())
    vol = px["volume"].replace(0, np.nan)
    after = omori(np.log(c))["after_ratio_20"]
    sigma_ref = np.log(c).diff().rolling(250).std().shift(1)  # omori 的基准波动率，要 251 根 K 线
    low250 = c.rolling(250, min_periods=120).min()
    out = pd.DataFrame(index=c.index)
    out["深度"] = (dd <= -0.40) | (c / ma250 - 1 <= -0.20)
    out["恐慌高"] = v.rolling(20).max() >= 35
    out["恐慌回落"] = (v.rolling(60).max() >= 30) & (v <= v.rolling(60).max() * 0.75)
    out["强弱背离"] = (c <= c.rolling(60).min() * 1.03) & (rsi >= rsi.rolling(60).min() + 8)
    out["放量"] = vol.rolling(5).mean() / vol.rolling(250, min_periods=120).mean() >= 1.4
    out["余震衰减"] = after <= 1.0
    out["止跌"] = (c > c.rolling(20).mean()) & (c.rolling(40).min() == low250)
    out = out.fillna(False).astype(bool)
    out["valid"] = ma250.notna() & low250.notna() & v.rolling(60).max().notna() & rsi.rolling(60).min().notna() & sigma_ref.notna()
    return out


def conditions(flags: pd.DataFrame) -> dict[str, pd.Series]:
    n = flags[list(ITEMS)].sum(axis=1)
    out = {"A 深度": flags["深度"], "B 深度+恐慌回落": flags["深度"] & flags["恐慌回落"], "C 三项以上": n >= 3}
    out.update({f"单项 {k}": flags[k] for k in ITEMS if k != "深度"})
    out.update({"两项以上": n >= 2, "四项以上": n >= 4, "深度+止跌": flags["深度"] & flags["止跌"]})
    return out


def episode_starts(signal: np.ndarray, gap: int = GAP, lead: np.ndarray | None = None) -> np.ndarray:
    """事件起点：信号日，且之前 gap 个交易日内没有信号日。返回位置。
    lead 是紧挨在 signal 之前的那段信号（样本开始前的交易日）：它只用来挡掉样本开头的假起点，自己不算事件。"""
    if lead is not None and len(lead):
        both = episode_starts(np.r_[lead, signal], gap) - len(lead)
        return both[both >= 0]
    idx = np.flatnonzero(signal)
    if not len(idx):
        return idx
    keep = np.r_[True, np.diff(idx) > gap]
    return idx[keep]


def excess(signal: np.ndarray, fwd: np.ndarray, lead: np.ndarray | None = None) -> tuple[float, int]:
    """S = 事件起点的 fwd 均值 − 全部样本日的 fwd 均值；没有事件时为 NaN。"""
    starts = episode_starts(signal, lead=lead)
    if not len(starts):
        return float("nan"), 0
    return float(fwd[starts].mean() - fwd.mean()), int(len(starts))


def shift_p(signal: np.ndarray, fwd: np.ndarray, min_shift: int = MIN_SHIFT, lead: np.ndarray | None = None) -> tuple[float, int]:
    """循环平移 k = min_shift … N − min_shift 全部穷举的单侧 p。平移后没有事件的记为不超过实际值。
    lead 只用于实际值；平移后的序列首尾相接，开头那段的“之前 60 日”就是序列末尾 60 日。"""
    observed, _ = excess(signal, fwd, lead)
    n = len(signal)
    shifts = range(min_shift, n - min_shift + 1)
    if not np.isfinite(observed) or len(shifts) <= 0:
        return float("nan"), 0
    hits = 0
    for k in shifts:
        moved = np.roll(signal, k)
        value, _ = excess(moved, fwd, moved[-GAP:])
        hits += bool(np.isfinite(value) and value >= observed)
    return (1 + hits) / (1 + len(shifts)), len(shifts)


def major_lows(c: pd.Series, move: float = 0.30) -> list[pd.Timestamp]:
    """大底：从前高下跌 ≥ move 之后反弹 ≥ move 的最低收盘日（事后确认）。"""
    lows, peak, trough, t_low, falling = [], c.iloc[0], c.iloc[0], c.index[0], False
    for day, price in c.items():
        if not falling:
            peak = max(peak, price)
            if price <= peak * (1 - move):
                falling, trough, t_low = True, price, day
        elif price < trough:
            trough, t_low = price, day
        elif price >= trough * (1 + move):
            lows.append(t_low)
            falling, peak = False, price
    return lows


def evaluate(name: str, px: pd.DataFrame, vhsi: pd.Series, since: str | None = None, until: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    flags = items(px, vhsi)
    c = px["close"]
    fwd = c.shift(-H) / c - 1
    worst = pd.Series([c.iloc[i:i + H + 1].min() / c.iloc[i] - 1 for i in range(len(c))], index=c.index)
    sample = flags["valid"] & fwd.notna()
    if since:
        sample &= c.index >= since
    if until:
        sample &= c.index <= until
    days = c.index[sample.to_numpy()]
    first = int(np.flatnonzero(sample.to_numpy())[0]) if sample.any() else 0
    before = slice(max(0, first - GAP), first)
    f, w = fwd[sample].to_numpy(), worst[sample].to_numpy()
    rows, events = [], []
    for label, cond in conditions(flags).items():
        sig, lead = cond[sample].to_numpy(), cond.to_numpy()[before]
        starts = episode_starts(sig, lead=lead)
        s, n = excess(sig, f, lead)
        p, n_shift = shift_p(sig, f, lead=lead) if label in PRIMARY else (float("nan"), 0)
        rows.append(dict(index=name, condition=label, primary=label in PRIMARY, sample_days=int(len(f)),
                         signal_days=int(sig.sum()), events=n, S=s, mean_fwd=float(f[starts].mean()) if n else np.nan,
                         base_mean=float(f.mean()), win_rate=float((f[starts] > 0).mean()) if n else np.nan,
                         base_win=float((f > 0).mean()), further_dd_median=float(np.median(w[starts])) if n else np.nan,
                         p=p, n_shifts=n_shift))
        events += [dict(index=name, condition=label, start=str(days[i].date()), fwd120=float(f[i]), further_dd=float(w[i]))
                   for i in starts]
    span = c[(c.index >= days[0]) & (c.index <= days[-1])] if len(days) else c.iloc[:0]
    cover = []
    for low in major_lows(span) if len(span) else []:
        pos = c.index.get_loc(low)
        window = c.index[max(0, pos - 60):pos + 21]
        row = dict(index=name, low=str(low.date()))
        for label in PRIMARY:
            cond = conditions(flags)[label]
            sig = cond[sample]
            starts = sig.index[episode_starts(sig.to_numpy(), lead=cond.to_numpy()[before])]
            row[label] = bool(starts.isin(window).any())
        cover.append(row)
    return pd.DataFrame(rows), pd.DataFrame(events), pd.DataFrame(cover)


def verdict(row: pd.Series, hsi_s: float) -> str:
    if row["events"] < MIN_EVENTS:
        return "样本不足"
    if row["S"] > 0 and row["p"] <= ALPHA and hsi_s > 0:
        return "通过"
    return "无证据"


def run() -> None:
    vhsi = load("VHSI")["close"]
    parts = [("HSCEI", None, None), ("HSI", None, None), ("HSI 2001–2004", None, "2004-12-31"), ("HSTECH", None, None)]
    tables, events, covers = [], [], []
    for name, since, until in parts:
        t, e, c = evaluate(name, load(name.split()[0]), vhsi, since, until)
        tables.append(t), events.append(e), covers.append(c)
    table = pd.concat(tables, ignore_index=True)
    hsi = table[table["index"] == "HSI"].set_index("condition")["S"]
    main = table[(table["index"] == "HSCEI") & table["primary"]].copy()
    main["verdict"] = [verdict(r, hsi[r["condition"]]) for _, r in main.iterrows()]
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT / "conditions.csv", index=False)
    pd.concat(events, ignore_index=True).to_csv(OUT / "events.csv", index=False)
    pd.concat(covers, ignore_index=True).to_csv(OUT / "major_lows.csv", index=False)
    summary = dict(study="hk_bottom_seven_v1", alpha=ALPHA, min_events=MIN_EVENTS,
                   primary=json.loads(main.to_json(orient="records", force_ascii=False)))
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    pd.set_option("display.width", 250)
    print(main[["condition", "sample_days", "signal_days", "events", "S", "win_rate", "further_dd_median", "p", "verdict"]].to_string(index=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "run"])
    a = ap.parse_args()
    if a.cmd == "fetch":
        DATA.mkdir(parents=True, exist_ok=True)
        for name, sym in SYMS.items():
            frame = fetch(sym)
            frame.to_csv(DATA / f"{name}.csv")
            print(name, frame.index[0], frame.index[-1], len(frame))
    else:
        run()


if __name__ == "__main__":
    main()
