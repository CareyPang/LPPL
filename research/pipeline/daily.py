"""D1 日更：单标的最新 as-of 日的 LPPLS 拟合与契约 JSON（docs/product_contract.md）。

- 行情：默认联网刷新（research.data.cache.refresh，AkShare 限速）并写入当日 vintage；``--frozen`` 用冻结版本离线自检。
- 拟合：与 v2 扫描同一函数 ``lppls_scan.fit_one``（需 ``LPPLS_BOX=v2``），窗口 = 短尺度 30–120 + 125–750 日；
  只算 as-of 一日，约 145 次拟合。
- 输出：``web/mock/data/<sym>_latest.json``（``--asof`` 指定则为 ``<sym>_<asof>.json``）。p20 需校准后的前推模型，日更暂为 None。
用法：LPPLS_BOX=v2 python -m research.pipeline.daily sh000001 [--frozen] [--asof 2018-12-28] [--windows 125,250,500] [--out DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

from ..data import cache
from ..eval.export_contract import build_record
from ..features.lppls_rules import _derived, rules
from ..features.lppls_scan import (
    BOX,
    BOXES,
    COLS,
    OPT,
    OPTIMIZER_NAMES,
    STK_WINDOWS,
    fit_one,
    full_windows,
    unique_windows,
)
from ..lppls import core as _core

FROZEN = "v20261024"
OUT = Path("web/mock/data")


def load_ohlc(sym: str, frozen: bool) -> tuple[pd.DataFrame, str]:
    if frozen:
        df = cache.load(sym, frozen=FROZEN, auto_refresh=False)
        return df, f"frozen_{FROZEN}"
    v = cache.refresh(sym)
    df = cache.load(sym, auto_refresh=False)
    return df, f"vintage_{v.vintage}_{v.source}"


def fit_asof(
    logp: pd.Series, asof: pd.Timestamp, windows: tuple[int, ...], opt: str | None = None
) -> pd.DataFrame:
    i = int(logp.index.get_indexer([asof])[0])
    if i < 0:
        raise ValueError(f"as-of {asof.date()} 不是交易日")
    rows = []
    prev_n: int | None = None
    prev_theta: tuple[float, float, float] | None = None
    for n in windows:
        if i + 1 < n:
            continue
        warm_starts = None
        if opt == "de_trf" and prev_theta is not None and prev_n is not None:
            # 将相邻窗长的 ahead = tc - (prev_n - 1) 映射到当前窗长作为 TRF 热启动候选
            prev_ahead = prev_theta[0] - (prev_n - 1)
            warm_starts = [(float(n - 1 + prev_ahead), prev_theta[1], prev_theta[2])]
        row = fit_one(logp.iloc[i + 1 - n : i + 1].to_numpy(), opt=opt, warm_starts=warm_starts)
        rows.append((asof, *row))
        prev_n = int(n)
        prev_theta = (float(row[1]), float(row[2]), float(row[3]))
    d = pd.DataFrame(rows, columns=COLS)
    lp = logp.to_numpy()
    d["y_std"] = [lp[i + 1 - n : i + 1].std() for n in d.n]
    return d


def _checked_out_commit() -> str | None:
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
                              cwd=Path(__file__).resolve().parent)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.strip() or None


def fit_inputs(logp: pd.Series) -> dict:
    """入模序列的指纹：as-of 及以前全部交易日的日期 + 未取整的对数收盘（float64 原始字节）。
    两次计算的 close_sha256 相同 = 读入的价格逐位相同；code 是计算时检出的提交（git rev-parse HEAD；不用 GITHUB_SHA：
    手动从别的分支触发时它不是实际检出的 main）。"""
    days = ",".join(str(x.date()) for x in logp.index).encode()
    body = hashlib.sha256(days + b"|" + np.ascontiguousarray(logp.to_numpy("<f8")).tobytes())
    return dict(close_sha256=body.hexdigest(), n_bars=int(len(logp)),
                first_date=str(logp.index[0].date()), last_date=str(logp.index[-1].date()),
                code=_checked_out_commit())


def run(sym: str, frozen: bool = False, asof: str | None = None, windows: tuple[int, ...] | None = None,
        out: Path = OUT, trust_boot: int = 100, opt: str | None = None) -> Path:
    _core.ALLOW_INSIDE = bool(BOXES[BOX]["inside"])  # 与 lppls_scan.run 一致：v2 允许 t_c 落在窗内
    ohlc, version = load_ohlc(sym, frozen)
    ohlc = ohlc.sort_values("date").reset_index(drop=True)
    logp = pd.Series(np.log(ohlc.close.to_numpy(float)), index=pd.DatetimeIndex(ohlc.date))
    date = pd.Timestamp(asof) if asof else logp.index[-1]
    ohlc_pit = ohlc[ohlc.date <= date]
    logp = logp[logp.index <= date]
    ws = full_windows(len(logp)) if windows is None else unique_windows(windows)
    effective_opt = opt or OPT
    d = _derived(fit_asof(logp, date, ws, opt=effective_opt))
    rec = build_record(
        sym,
        str(date.date()),
        d,
        rules(d),
        logp.index,
        ohlc_pit,
        None,
        data_version=version,
        market="cn",
    )
    rec["params"] = {"optimizer": OPTIMIZER_NAMES[effective_opt]}
    rec["inputs"] = fit_inputs(logp)
    if trust_boot:
        from ..lppls.trust import trust
        rec["top"]["trust"] = trust(
            logp, date, d[d.n.isin(STK_WINDOWS)], b=trust_boot, opt=effective_opt
        )
    out.mkdir(parents=True, exist_ok=True)
    (out / "fits").mkdir(exist_ok=True)
    d.to_parquet(out / "fits" / f"{sym}_{'latest' if asof is None else asof}.parquet")  # 缓存拟合表，便于只改契约时重导
    path = out / f"{sym}_{'latest' if asof is None else asof}.json"
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=str))
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("sym")
    ap.add_argument("--frozen", action="store_true")
    ap.add_argument("--asof")
    ap.add_argument("--windows", help="逗号分隔窗口长度（自检用）")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--opt", default="g3", choices=sorted(OPTIMIZER_NAMES))
    a = ap.parse_args()
    ws = tuple(int(x) for x in a.windows.split(",")) if a.windows else None
    p = run(a.sym, a.frozen, a.asof, ws, out=a.out, opt=a.opt)
    rec = json.loads(p.read_text())
    print(p, json.dumps(rec["top"]["lppls_confidence"], ensure_ascii=False))


if __name__ == "__main__":
    main()
