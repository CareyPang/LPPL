"""预登记检验 etf_divergence_v1：宽基 ETF 5 日资金流比例与沪深300 5 日涨跌的背离度（口径见 docs/preregistration_etf_divergence.md）。

用法：python -m research.eval.etf_divergence --latest <nt_etf_latest.json> --index <沪深300 日线 csv：date,close> --out reports/etf_divergence
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.eval import breadth_signal_candidates as C

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "web/mock/data/nt_etf/nt_etf_history.json"
WINDOW = 5
MIN_OBS = 120
TAIL = 0.025
P_LIMIT = 0.05
MAIN = {"DB": "buy", "DS": "sell"}
REPORT = {"FB": "buy", "PB": "buy", "FS": "sell", "PS": "sell"}


def load_rows(history: dict, latest: dict) -> dict[str, dict[str, tuple]]:
    """{代码: {日期: (份额, 收盘, 申赎估算)}}；同一天以每日发布为准。"""
    out: dict[str, dict[str, tuple]] = {}
    dates = history["dates"]
    for code, item in history["etfs"].items():
        start = int(item["from"])
        out[code] = {
            dates[start + i]: (item["shares"][i], item["close"][i], item["flow"][i])
            for i in range(len(item["shares"]))
        }
    for item in latest["etfs"]:
        rows = out.setdefault(item["code"], {})
        for row in item["series"]:
            if row[1] is not None or row[0] not in rows:
                rows[row[0]] = (row[1], row[2], row[3])
    return out


def flow_ratio(rows: dict[str, dict[str, tuple]]) -> pd.Series:
    """日资金流比例：有申赎估算的 ETF 当日流量合计 ÷ 同一批 ETF 前一交易日规模。"""
    days = sorted({day for item in rows.values() for day in item})
    flow = pd.DataFrame(
        {code: {d: v[2] for d, v in item.items()} for code, item in rows.items()}, index=days, dtype=float
    )
    value = pd.DataFrame(
        {
            code: {d: (v[0] * v[1] if v[0] is not None and v[1] is not None else np.nan) for d, v in item.items()}
            for code, item in rows.items()
        },
        index=days,
        dtype=float,
    ).shift(1)
    use = flow.notna() & value.notna()
    den = value.where(use).sum(axis=1)
    return (flow.where(use).sum(axis=1) / den).where(use.any(axis=1) & den.gt(0))


def expanding_z(x: pd.Series) -> pd.Series:
    stat = x.expanding(min_periods=MIN_OBS)
    return (x - stat.mean()) / stat.std()


def expanding_pct(x: pd.Series) -> pd.Series:
    """当日值在此前（含当日）全部有效值里的分位，至少 MIN_OBS 个。"""
    out = np.full(len(x), np.nan)
    seen: list[float] = []
    for i, value in enumerate(x.to_numpy(float)):
        if np.isnan(value):
            continue
        seen.append(value)
        if len(seen) >= MIN_OBS:
            out[i] = float(np.mean(np.asarray(seen) <= value))
    return pd.Series(out, index=x.index)


def signals(ratio: pd.Series, close: pd.Series) -> pd.DataFrame:
    close = close.dropna()
    frame = pd.DataFrame({"close": close, "f": ratio.reindex(close.index)})
    frame["F"] = frame["f"].rolling(WINDOW, min_periods=WINDOW).sum()
    frame["R"] = frame["close"] / frame["close"].shift(WINDOW) - 1
    frame.loc[frame["F"].isna(), "R"] = np.nan
    frame["zF"], frame["zR"] = expanding_z(frame["F"]), expanding_z(frame["R"])
    frame["D"] = frame["zF"] - frame["zR"]
    for name in ("D", "zF", "zR"):
        frame[f"p{name}"] = expanding_pct(frame[name])
    hi, lo = 1 - TAIL, TAIL
    raw = {
        "DB": frame["pD"] >= hi, "DS": frame["pD"] <= lo,
        "FB": frame["pzF"] >= hi, "FS": frame["pzF"] <= lo,
        "PB": frame["pzR"] <= lo, "PS": frame["pzR"] >= hi,
    }
    for name, mask in raw.items():  # 份额收盘后公布：下一交易日收盘才算成立
        frame[name] = mask.shift(1, fill_value=False).to_numpy(bool)
    return frame


def published(history: dict, latest: dict, close: pd.Series) -> dict:
    """每日发布的投影：[日期, 5 日资金流比例, 沪深300 5 日涨跌, 背离度, 分位]，只含背离度可算的日子。"""
    frame = signals(flow_ratio(load_rows(history, latest)), close)
    keep = frame.loc[frame["D"].notna()]
    return {
        "schema": "etf_divergence_v1",
        "index": "sh000300",
        "window": WINDOW,
        "tail": TAIL,
        "rows": [
            [day, round(row.F, 6), round(row.R, 6), round(row.D, 4), None if np.isnan(row.pD) else round(row.pD, 6)]
            for day, row in zip(keep.index, keep.itertuples(), strict=True)
        ],
    }


def evaluate(frame: pd.DataFrame) -> dict:
    close = frame["close"].to_numpy(float)
    valid = frame["pD"].shift(1).notna().to_numpy().copy()
    valid[len(valid) - C.HORIZON :] = False
    days = frame.index[valid]
    result: dict = {"test": [str(days[0]), str(days[-1])], "n_days": int(valid.sum()), "candidates": {}}
    everyday = list(np.flatnonzero(valid))
    base = {side: C.summary(C.outcomes(close, everyday, side), side) for side in ("buy", "sell")}
    result["baseline_buy"], result["baseline_sell"] = base["buy"], base["sell"]
    for name, side in {**MAIN, **REPORT}.items():
        mask = frame[name].to_numpy(bool)
        idx = C.episodes(mask, valid)
        table = C.outcomes(close, idx, side)
        stats = C.summary(table, side)
        stats["signal_days"] = int((mask & valid).sum())
        stats["p_shift"] = C.shift_p(close, mask, valid, side) if idx else None
        if not table.empty:
            table.insert(0, "date", [str(frame.index[i]) for i in table["i"]])
            stats["events"] = table.drop(columns="i").round(4).to_dict("records")
        if name in REPORT:
            stats["verdict"] = "只报告"
        elif stats.get("n", 0) < 8:
            stats["verdict"] = "样本不足"
        else:
            sign = 1 if side == "buy" else -1
            checks = [
                round(stats["near"] - base[side]["near"], 4) >= 0.15,
                sign * (stats["ret60_median"] - base[side]["ret60_median"]) > 0,
                stats["ret60_right"] > base[side]["ret60_right"],
                stats["p_shift"] <= P_LIMIT,
            ]
            stats["checks"] = [bool(x) for x in checks]
            stats["verdict"] = "通过" if all(checks) else "未通过"
        result["candidates"][name] = stats
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--latest", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "etf_divergence")
    args = parser.parse_args()
    rows = load_rows(json.loads(HISTORY.read_text(encoding="utf-8")), json.loads(args.latest.read_text(encoding="utf-8")))
    index = pd.read_csv(args.index, dtype={"date": str}).set_index("date")["close"].astype(float)
    frame = signals(flow_ratio(rows), index)
    args.out.mkdir(parents=True, exist_ok=True)
    frame.loc[:, ["close", "f", "F", "R", "zF", "zR", "D", "pD"]].round(6).to_csv(args.out / "series.csv")
    result = evaluate(frame)
    (args.out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, stats in result["candidates"].items():
        print(name, {k: v for k, v in stats.items() if k != "events"})


if __name__ == "__main__":
    main()
