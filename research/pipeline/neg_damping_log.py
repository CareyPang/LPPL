"""预登记 §26.8：负泡沫 LPPLS（−ln P）阻尼臂的每日记录。只记录，不进页面、契约和提醒。

fit    ：按 §26.1 的拟合（LPPLS_BOX=v2 LPPLS_SIGN=neg LPPLS_WINDOWS=lite，tcgrid）在 as-of 当天拟合 127–504 日窗口，
         写出四个阻尼臂的合格比例。须在上述三个环境变量下运行。
append ：把 fit 写出的 JSON 追加到日志（jsonl）；同一 (symbol, asof) 已有记录则跳过，不覆盖。
status ：按 §26.2 的报警与首报口径数首报次数（只数次数，不算命中）；默认读回补文件加 stock-results 分支上的每日记录。
用法：python -m research.pipeline.neg_damping_log fit sh000300 --asof 2026-12-10 --out out/neg_damping
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

SCHEMA = "neg_damping_log_v1"
ARMS = {"d05": 0.5, "d10": 1.0, "d03": 0.3, "none": float("-inf")}
PRIMARY = "d05"
N_LO, N_HI = 127, 504
Q, GAP, STEP = 0.10, 20, 5
START = "2025-09-01"  # 判定段（至 2025-08-31）之后
GRID_ANCHOR = "2025-08-25"  # §26.1 扫描的最后一个 as-of；之后每 5 个交易日一个
ENV = {"LPPLS_BOX": "v2", "LPPLS_SIGN": "neg", "LPPLS_WINDOWS": "lite"}
PUBLISHED_REF, PUBLISHED_PATH = "stock-results", "research_log/neg_damping.jsonl"
BACKFILL = Path(__file__).resolve().parents[2] / "data" / "research" / "neg_damping_backfill.jsonl"


def windows() -> tuple[int, ...]:
    from ..features.lppls_scan import IDX_WINDOWS, SHORT_WINDOWS

    return tuple(n for n in SHORT_WINDOWS + IDX_WINDOWS if n % 10 == 0 and N_LO <= n <= N_HI)


def grid_index(asof: str) -> int | None:
    """as-of 在 §26.1 网格（每 5 个交易日）上的序号；不在网格上返回 None。"""
    from ..data.trading_calendar import cn_sessions

    k = len(cn_sessions(GRID_ANCHOR, asof)) - 1
    return k // STEP if k >= 0 and k % STEP == 0 else None


def record(sym: str, logp, asof: str, data_version: str, backfilled: bool = False) -> dict:
    """logp：以交易日为索引的 ln(收盘价)，只用 as-of 及之前的部分。"""
    import pandas as pd

    from ..features import lppls_scan as scan
    from ..features.lppls_rules import _derived, rules
    from ..lppls import core
    from .daily import fit_asof

    got = {"LPPLS_BOX": scan.BOX, "LPPLS_SIGN": scan.SIGN, "LPPLS_WINDOWS": scan.WINDOWS_MODE}
    if got != ENV or scan.OPT != "tcgrid" or scan.ANCHOR != "end":
        raise SystemExit(f"须在 {ENV}、默认优化器下运行，当前 {got} / {scan.OPT} / {scan.ANCHOR}")
    core.ALLOW_INSIDE = bool(scan.BOXES[scan.BOX]["inside"])
    day = pd.Timestamp(asof)
    d = _derived(fit_asof(logp[logp.index <= day], day, windows()))
    box = rules(d).box
    n = int(len(d))
    counts = {arm: int((box & (d.D >= thr)).sum()) for arm, thr in ARMS.items()}
    return {
        "schema": SCHEMA,
        "symbol": sym,
        "asof": str(day.date()),
        "grid": grid_index(str(day.date())),
        "windows": n,
        "qualified": counts,
        "confidence": {arm: round(k / n, 4) if n else None for arm, k in counts.items()},
        "data_version": data_version,
        "backfilled": backfilled,
    }


def published_log() -> str | None:
    """stock-results 分支上的每日记录；取不到返回 None。"""
    import subprocess

    root = Path(__file__).resolve().parents[2]
    fetched = subprocess.run(["git", "fetch", "--no-tags", "origin", PUBLISHED_REF], cwd=root, capture_output=True)
    # 只跟踪 main 的克隆里 fetch 不会建 origin/stock-results，所以取到了就读 FETCH_HEAD
    rev = "FETCH_HEAD" if fetched.returncode == 0 else f"origin/{PUBLISHED_REF}"
    out = subprocess.run(["git", "show", f"{rev}:{PUBLISHED_PATH}"], cwd=root, capture_output=True, text=True)
    return out.stdout if out.returncode == 0 else None


def read_log(*sources: Path | str) -> list[dict]:
    """Path 读文件，str 是 jsonl 文本；同一 (symbol, asof) 以先出现的为准。"""
    rows: dict[tuple[str, str], dict] = {}
    for source in sources:
        if isinstance(source, Path):
            if not source.exists():
                continue
            source = source.read_text(encoding="utf-8")
        for line in source.splitlines():
            if line.strip():
                row = json.loads(line)
                rows.setdefault((row["symbol"], row["asof"]), row)
    return [rows[k] for k in sorted(rows, key=lambda k: (k[1], k[0]))]


def append(inputs: Path, log: Path) -> int:
    rows = read_log(log)
    seen = {(r["symbol"], r["asof"]) for r in rows}
    added = 0
    for path in sorted(inputs.rglob("*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        key = (row.get("symbol"), row.get("asof"))
        if row.get("schema") != SCHEMA or key in seen:
            continue
        seen.add(key)
        rows.append(row)
        added += 1
    if added:
        rows.sort(key=lambda r: (r["asof"], r["symbol"]))
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return added


def first_alarms(rows: list[dict], arm: str = PRIMARY) -> list[tuple[str, str]]:
    """§26.2：网格上置信度 ≥ 0.10 为报警；此前 20 个交易日（网格上 4 格）内没有报警的是首报。
    缺记录的网格日按没有报警算。"""
    out = []
    last: dict[str, int] = {}
    for r in rows:
        g = r.get("grid")
        if g is None or r["asof"] < START or (r["confidence"].get(arm) or 0) < Q:
            continue
        if r["symbol"] not in last or (g - last[r["symbol"]]) * STEP > GAP:
            out.append((r["symbol"], r["asof"]))
        last[r["symbol"]] = g
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    fit = sub.add_parser("fit")
    fit.add_argument("sym")
    fit.add_argument("--asof")
    fit.add_argument("--out", type=Path, default=Path("out/neg_damping"))
    add = sub.add_parser("append")
    add.add_argument("--inputs", type=Path, required=True)
    add.add_argument("--log", type=Path, required=True)
    status = sub.add_parser("status")
    status.add_argument("--log", type=Path, nargs="+", help="默认：回补文件 + stock-results 分支上的每日记录")
    args = parser.parse_args()
    if args.cmd == "fit":
        import numpy as np
        import pandas as pd

        from .daily import load_ohlc

        ohlc, version = load_ohlc(args.sym, frozen=False)
        ohlc = ohlc.sort_values("date").reset_index(drop=True)
        logp = pd.Series(np.log(ohlc.close.to_numpy(float)), index=pd.DatetimeIndex(ohlc.date))
        asof = args.asof or str(logp.index[-1].date())
        row = record(args.sym, logp, asof, version)
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / f"{args.sym}_{row['asof']}.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(row, ensure_ascii=False))
    elif args.cmd == "append":
        print(f"neg_damping_log: 新增 {append(args.inputs, args.log)} 条")
    else:
        if args.log:
            rows = read_log(*args.log)
        else:
            daily = published_log()
            if daily is None:
                print(f"取不到 origin/{PUBLISHED_REF}:{PUBLISHED_PATH}，只数回补文件")
            rows = read_log(BACKFILL, daily or "")
        firsts = first_alarms(rows)
        print(f"记录 {len(rows)} 条（{rows[0]['asof'] if rows else '—'} 至 {rows[-1]['asof'] if rows else '—'}）；"
              f"D≥0.5 首报 {len(firsts)} 次（§26.8：满 20 次判一次）")
        for sym, day in firsts:
            print(sym, day)


if __name__ == "__main__":
    main()
