"""Offline only. Do not run on a partial universe when evaluating performance."""

import hashlib
import json
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path

import pandas as pd

from .engine import ARMS, metrics
from .replay import replay
from .signals import clean


def export(m, start, path, period):
    pack, books = replay(m, start)
    reports = defaultdict(list)
    for (t, _k), q in pack.items():
        scheduled = int(t + 1 <= m.last - 10)
        signal = bool(q["base"] and q["regime"] != "退潮" and q["atr"] and q["atr"] > 0)
        reason = (
            "退潮"
            if q["regime"] == "退潮"
            else "低开承接未通过"
            if not q["technical"]
            else "同业不足或跌停"
            if q["down"] != 0
            else "均线未通过"
            if not q["base"]
            else "ATR缺失或为零"
            if not signal
            else "V1历史样本不足"
            if q["lead"] is None
            else "V1未领先"
            if q["lead"] <= 0
            else "同伴响应未通过或缺失"
            if not q["response"]
            else "进入账户检查"
        )
        reports["decisions"].append(
            dict(
                period=period,
                **q,
                scheduled=scheduled,
                signal_A=int(signal),
                signal_B=int(signal and q["v1"] is True),
                pass_A=int(scheduled and signal),
                pass_B=int(scheduled and signal and q["v1"] is True),
                B_ATR_gate=reason,
            )
        )
    for model, b in books.items():
        tag = dict(period=period, model=model)
        stats = clean(metrics(b))
        reports["metrics"].append(dict(**tag, **stats))
        print(
            model,
            stats["wins"],
            "/",
            stats["trades"],
            f"net {stats['total']:.4%}  MDD {stats['mdd']:.4%}",
        )
        for field in ("trades", "fills", "days", "attempt", "blocked", "examine"):
            reports[field].extend(dict(**tag, **r) for r in getattr(b, field))
    path.mkdir(parents=True, exist_ok=False)
    files = {}
    for name, rows in reports.items():
        frame = (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(
                columns=[
                    "period",
                    "T",
                    "E",
                    "symbol",
                    "scheduled",
                    "signal_A",
                    "signal_B",
                    "pass_A",
                    "pass_B",
                    "B_ATR_gate",
                ]
                if name == "decisions"
                else ["period", "model"]
            )
        )
        data = frame.to_csv(index=False, lineterminator="\n").encode("utf-8-sig")
        (path / (name + ".csv")).write_bytes(data)
        files[name] = {"rows": len(rows), "sha256": hashlib.sha256(data).hexdigest()}
    (path / "audit.json").write_text(
        json.dumps(
            dict(
                period=period,
                start=m.cal[start],
                end=m.cal[m.last],
                arms=ARMS,
                files=files,
                ledger="PASS",
                tail_no_entry=10,
            ),
            indent=2,
        ),
        encoding="utf8",
    )


def main():
    p = ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--archive", type=Path, help="Original panel root (read-only)")
    src.add_argument("--data", type=Path, help="Folder with daily.csv, bars/ and industries.csv")
    src.add_argument("--demo", action="store_true", help="Synthetic smoke test only")
    p.add_argument("--period", choices=("main", "cross"))
    p.add_argument("--start", help="First account session after warm-up (YYYY-MM-DD)")
    p.add_argument("--out", type=Path, required=True, help="New directory, never overwritten")
    args = p.parse_args()
    if args.out.exists():
        p.error("Output directory must be new")
    if args.archive:
        if not args.period or args.start:
            p.error("Use --archive with --period only")
        from .archive import load

        m, start = load(args.archive, args.period)
        label = args.period
    else:
        if args.period or bool(args.data) != bool(args.start):
            p.error("Use --data with --start or --demo alone")
        from .inputs import demo, read

        m, start = read(args.data, args.start) if args.data else demo()
        label = "custom" if args.data else "synthetic"
    export(m, start, args.out, label)


if __name__ == "__main__":
    main()
