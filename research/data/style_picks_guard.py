"""发布前检查：已发布的留存账本里的每条选股记录，新账本都必须原样保留（只允许回填空白）。"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

KEY = ["signal_date", "rule", "version", "code"]
FROZEN = ["name", "entry", "entry_date", "entry_price", "status", "r1", "r3", "r5", "recorded"]
EXTRA = ["score", "next_limit"]  # 每日复盘账本多出的两列


def lost(old: pd.DataFrame, new: pd.DataFrame) -> list[str]:
    """返回被删除或被改写的记录说明；空列表表示可以发布。"""
    frozen = FROZEN + EXTRA
    old = old.reindex(columns=KEY + frozen)
    new = new.reindex(columns=KEY + frozen)
    merged = old.merge(new, on=KEY, how="left", suffixes=("", "_new"), indicator=True)
    problems = [
        f"缺少 {'/'.join(r[k] for k in KEY)}"
        for _, r in merged[merged._merge == "left_only"].iterrows()
    ]
    both = merged[merged._merge == "both"]
    for column in frozen:
        was, now = both[column], both[f"{column}_new"]
        changed = was.notna() & (was != "") & (was != now)
        problems += [
            f"改写 {'/'.join(r[k] for k in KEY)} 的 {column}" for _, r in both[changed].iterrows()
        ]
    return problems


def main(argv: list[str] | None = None) -> int:
    old_path, new_path = (Path(p) for p in (argv or sys.argv[1:])[:2])
    if not old_path.is_file():
        return 0
    old = pd.read_csv(old_path, dtype=str, keep_default_na=False)
    new = pd.read_csv(new_path, dtype=str, keep_default_na=False)
    problems = lost(old, new)
    for line in problems[:20]:
        print(line, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
