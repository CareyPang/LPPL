"""Independent post-run comparison against frozen ledger exports. Never imported by the engine."""

import hashlib
import json
from argparse import ArgumentParser
from pathlib import Path

import pandas as pd

from .engine import ARMS


def load(path):
    return pd.read_csv(path, dtype={"symbol": str, "holding_symbol": str})


def compare(left, right):
    pd.testing.assert_frame_equal(
        left.reset_index(drop=True),
        right.reset_index(drop=True),
        rtol=0,
        atol=1.0e-8,
        check_dtype=False,
        check_exact=False,
    )
    return {"rows": len(left), "fields": left.size}


def verify(directory, reference, signals=None):
    manifest = json.loads((directory / "audit.json").read_text("utf8"))
    period = manifest["period"]
    if period not in ("main", "cross"):
        raise ValueError("Only the archive periods have reference books")
    expected = {"days", "metrics", "fills", "trades", "attempt", "blocked", "examine", "decisions"}
    if set(manifest["files"]) != expected:
        raise ValueError("Incomplete outputs")
    result = {}
    for name, meta in manifest["files"].items():
        csv = directory / (name + ".csv")
        if hashlib.sha256(csv.read_bytes()).hexdigest() != meta["sha256"]:
            raise ValueError("Hash mismatch " + name)
        got = load(csv)
        if len(got) != meta["rows"]:
            raise ValueError(name)
        if name == "decisions":
            if signals:
                prior = load(signals / "base/decisions.csv")
                prior = prior.loc[prior.period == period].sort_values(["T", "rank"])
                compare_cols = list(prior.columns)
                result[name] = compare(got[compare_cols], prior)
                reg = load(signals / "candidates.csv")
                reg = reg.loc[reg.period == period].sort_values(["T", "rank"])
                common = [
                    "T",
                    "E",
                    "symbol",
                    "rank",
                    "industry_date",
                    "peakday",
                    "peak_dd",
                    "peers",
                    "lead",
                    "atr",
                ]
                result["pool"] = compare(got[common], reg[common])
            continue
        old = load(reference / (period + "_" + name + ".csv")).rename(columns={"arm": "model"})
        old = old[old.model.isin(ARMS)]
        result[name] = compare(got, old)
    return result


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--reference", type=Path, required=True)
    p.add_argument("--signals", type=Path)
    a = p.parse_args()
    print(json.dumps(verify(a.out, a.reference, a.signals), indent=2))


if __name__ == "__main__":
    main()
