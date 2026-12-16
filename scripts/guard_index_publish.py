"""Stage an index file without replacing a sealed observation or moving time back."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path


def stage(source: Path, target: Path, ledger: Path, symbol: str, day: str) -> str:
    def identity(blob: bytes) -> str:
        record = json.loads(blob)
        if record.get("symbol") != symbol:
            raise ValueError(f"{symbol}: asset mismatch")
        return date.fromisoformat(record["asof"]).isoformat()

    candidate = source.read_bytes()
    if identity(candidate) != day:
        raise ValueError(f"{symbol}: unexpected artifact date")
    current = target.read_bytes() if target.exists() else None
    previous = identity(current) if current is not None else None
    if previous and previous > day:
        raise ValueError(f"{symbol}: refusing {day} after {previous}")
    seals = {}
    for line in ledger.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row["symbol"] != symbol:
            continue
        if row["asof"] in seals:
            raise ValueError(f"{symbol}: duplicate seal on {row['asof']}")
        seals[row["asof"]] = row["sha256"]
    if seals and max(seals) > day:
        raise ValueError(f"{symbol}: publication predates the ledger")
    if day in seals:
        if previous == day and hashlib.sha256(current).hexdigest() == seals[day]:
            return "kept sealed bytes" if candidate == current else "skipped changed rerun, kept sealed bytes"
        if hashlib.sha256(candidate).hexdigest() != seals[day]:
            raise ValueError(f"{symbol}@{day}: no matching sealed bytes, investigate before publishing")
    # A second workflow can publish between the initial plan and the next seal.
    # Keep the first g3 file until the ledger can bind its exact bytes.
    if (previous == day and (json.loads(current).get("params") or {}).get("optimizer") == "g3"
            and day not in seals):
        return "kept first same-day g3 publication"
    target.write_bytes(candidate)
    return "staged"


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("source", "target", "ledger"):
        parser.add_argument(name, type=Path)
    parser.add_argument("symbol")
    parser.add_argument("asof")
    args = parser.parse_args()
    print(args.symbol, args.asof, stage(args.source, args.target, args.ledger, args.symbol, args.asof))


if __name__ == "__main__":
    main()
