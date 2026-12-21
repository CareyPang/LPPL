"""python -m research.leaderlab.forward {screen,replay} --help"""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

from .closing import build
from .features5 import clean
from .panels import from_archive, from_tables
from .replay import init, one_day, settlement, summary


def sealed(path, required):
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    side = path.with_suffix(path.suffix + ".sha256")
    if required or side.is_file():
        if sha != side.read_text(encoding="utf8").split()[0]:
            raise ValueError("Hash mismatch " + path.name)
    return json.loads(raw), sha


def write(path, value):
    side = path.with_suffix(path.suffix + ".sha256")
    if side.exists():
        raise FileExistsError(side)
    raw = json.dumps(
        clean(value), ensure_ascii=False, sort_keys=True, indent=1, allow_nan=False
    ).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(raw)
    with side.open("x", encoding="utf8") as f:
        f.write(hashlib.sha256(raw).hexdigest() + "  " + path.name + "\n")


def replay(root, calendar, verify=True):
    if (
        len(calendar) < 2
        or calendar != sorted(set(calendar))
        or any(date.fromisoformat(d).isoformat() != d for d in calendar)
    ):
        raise ValueError(
            "Supply the complete ordered trading calendar, beginning with the first plan date"
        )

    def readplan(day):
        plan, sha = sealed(root / "plans" / (day + ".json"), verify)
        if plan["T"] != day:
            raise ValueError("Plan day mismatch")
        return plan, sha

    state = init()
    history = {}
    plan, digest = readplan(calendar[0])
    settlement(state, calendar[0], plan)
    for day in calendar[1:]:

        def read(slot, day=day, digest=digest):
            key = "signals" if slot in ("0940", "1445") else "samples"
            path = root / key / (day + "_" + slot + ".json")
            if slot in ("0950", "1455") and not path.exists():
                return None
            x, sha = sealed(path, verify)
            if "value" in x:
                if x["date"] != day or x["plan"] != digest:
                    raise ValueError("Snapshot header mismatch")
                x = x["value"]
            # Never reuse the saved decision, only the underlying observations.
            ob = x.get("ob", x)
            stage = {"0950": "0945", "1455": "1450"}.get(slot, slot)
            if ob["date"] != day or ob["stage"] != stage[:2] + ":" + stage[2:]:
                raise ValueError("Snapshot day/stage mismatch")
            return ob

        history[day] = one_day(state, plan, day, read)
        plan, digest = readplan(day)
        settlement(state, day, plan)
    state["plan_sha"] = digest
    return dict(
        state=state, events=history, summary={k: summary(v, k) for k, v in state["books"].items()}
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    screen = sub.add_parser("screen", help="Make an after-close plan")
    screen.add_argument("--date", required=True)
    inputs = screen.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--daily", type=Path)
    inputs.add_argument("--matrix", type=Path)
    screen.add_argument("--industry", type=Path)
    screen.add_argument("--tail", action="append", type=Path, default=[])
    screen.add_argument("--bars", type=Path, required=True)
    screen.add_argument("--held", nargs="*", default=[])
    r = sub.add_parser("replay", help="Recompute paper accounts from a session archive")
    r.add_argument("--root", type=Path, required=True)
    r.add_argument("--calendar", type=Path, required=True)
    r.add_argument("--allow-unsealed", action="store_true")
    demo = sub.add_parser("demo", help="Generate synthetic prices and sealed replay snapshots")
    demo.add_argument("--root", type=Path, required=True)
    for cmd in (screen, r):
        cmd.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    if a.mode == "demo":
        from .demo import generate

        generate(a.root, write)
        print("Synthetic calendar and replay inputs created")
        return
    if a.mode == "screen":
        if a.daily and not a.industry:
            parser.error("--daily requires --industry")
        m = (
            from_tables(a.daily, a.industry, a.date)
            if a.daily
            else from_archive(a.matrix, a.tail, a.date)
        )
        result = build(m, a.bars, a.held)
        detail = {k: result[k] for k in ("T", "regime", "breadth", "counts", "v1_error")}
        detail["watch"] = [
            {k: x[k] for k in ("symbol", "name", "min_tick", "v1_hist", "v1_status")}
            for x in result["candidates"]
        ]
    else:
        result = replay(
            a.root, a.calendar.read_text(encoding="utf-8-sig").splitlines(), not a.allow_unsealed
        )
        detail = {
            k: {j: v for j, v in x.items() if j != "curve"} for k, x in result["summary"].items()
        }
        detail["gaps"] = result["state"]["gaps"]
    write(a.out, result)
    print(json.dumps(detail, ensure_ascii=False))


if __name__ == "__main__":
    main()
