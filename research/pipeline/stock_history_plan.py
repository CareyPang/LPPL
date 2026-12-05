"""Pick which stocks get their weekly history replay computed tonight.

Reads the published ``stock/index.json`` only; it never fits anything.
Stocks without a usable history come first, then the stalest histories.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

STALE_AFTER_DAYS = 28


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def plan(index: dict, universe: list[str], limit: int) -> list[str]:
    """Return up to ``limit`` six-digit codes, most in need of a history first."""
    if limit < 1:
        raise ValueError("limit must be positive")
    missing: list[str] = []
    stale: list[tuple[date, str]] = []
    for code in dict.fromkeys(universe):
        entry = index.get(code)
        # No published current result yet: the history would have nothing to match.
        if not isinstance(entry, dict) or entry.get("status") == "error":
            continue
        current = _day(entry.get("asof"))
        if current is None:
            continue
        last = _day(entry.get("history_asof")) if entry.get("history_compatible") else None
        if last is None:
            missing.append(code)
        elif (current - last).days >= STALE_AFTER_DAYS:
            stale.append((last, code))
    return (missing + [code for _, code in sorted(stale)])[:limit]


def shards(codes: list[str], count: int) -> list[list[str]]:
    count = max(1, min(count, len(codes)))
    return [codes[i::count] for i in range(count)] if codes else []


def prepare(path: Path) -> tuple[str, str]:
    """Return the published record's fit code version and variant.

    A record published by an on-demand query points at a price snapshot sealed on
    that runner. Drop the pointer so the history run seals its own, as it does for
    nightly records; publication still checks every frame's input fingerprint.
    """
    record = json.loads(path.read_text(encoding="utf-8"))
    meta = record.get("stock_meta") or {}
    if meta.pop("price_snapshot", None) is not None:
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return str(record.get("fit_code_version") or "-"), str(record.get("variant") or meta.get("variant") or "-")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", type=Path, help="published current record to ready for a history run")
    parser.add_argument("--index", type=Path)
    parser.add_argument("--universe", type=Path, nargs="+")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--shards", type=int, default=10)
    args = parser.parse_args()
    if args.prepare:
        print(*prepare(args.prepare))
        return
    if not args.index or not args.universe:
        parser.error("--index and --universe are required")
    universe: list[str] = []
    for path in args.universe:
        universe.extend(json.loads(path.read_text(encoding="utf-8"))["codes"])
    index = json.loads(args.index.read_text(encoding="utf-8"))
    groups = shards(plan(index, universe, args.limit), args.shards)
    print(json.dumps([{"shard": i, "codes": " ".join(group)} for i, group in enumerate(groups)]))


if __name__ == "__main__":
    main()
