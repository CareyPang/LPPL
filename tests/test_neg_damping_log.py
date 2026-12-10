import json
import subprocess
import sys
from pathlib import Path

import yaml

from research.pipeline import neg_damping_log as log

ROOT = Path(__file__).resolve().parents[1]


def _row(symbol, asof, grid, d05, **extra):
    return {"schema": log.SCHEMA, "symbol": symbol, "asof": asof, "grid": grid,
            "confidence": {"d05": d05, "d10": 0.0, "d03": d05, "none": d05}, **extra}


def test_windows_match_registered_lite_scan():
    assert log.windows() == tuple(range(130, 501, 10))


def test_grid_continues_the_registered_five_day_grid():
    assert log.grid_index("2025-08-25") == 0
    assert log.grid_index("2025-08-26") is None
    assert log.grid_index("2025-09-01") == 1
    assert log.grid_index("2025-08-22") is None


def test_append_is_additive_and_never_overwrites(tmp_path):
    inputs, target = tmp_path / "in", tmp_path / "log" / "neg.jsonl"
    (inputs / "a").mkdir(parents=True)
    (inputs / "a" / "x.json").write_text(json.dumps(_row("sh000300", "2026-12-10", None, 0.2)), encoding="utf-8")
    (inputs / "a" / "other.json").write_text(json.dumps({"symbol": "sh000300", "asof": "2026-12-09"}), encoding="utf-8")
    assert log.append(inputs, target) == 1
    (inputs / "a" / "x.json").write_text(json.dumps(_row("sh000300", "2026-12-10", None, 0.9)), encoding="utf-8")
    (inputs / "a" / "y.json").write_text(json.dumps(_row("sh000001", "2026-12-09", None, 0.0)), encoding="utf-8")
    assert log.append(inputs, target) == 1
    rows = log.read_log(target)
    assert [(r["symbol"], r["asof"], r["confidence"]["d05"]) for r in rows] == [
        ("sh000001", "2026-12-09", 0.0), ("sh000300", "2026-12-10", 0.2)]
    assert log.append(tmp_path / "missing", target) == 0


def test_append_runs_as_a_standalone_script(tmp_path):
    out = subprocess.run(
        [sys.executable, str(ROOT / "research/pipeline/neg_damping_log.py"), "append",
         "--inputs", str(tmp_path), "--log", str(tmp_path / "log.jsonl")],
        capture_output=True, text=True, cwd=tmp_path)
    assert out.returncode == 0, out.stderr
    assert not (tmp_path / "log.jsonl").exists()


def test_first_alarms_use_grid_days_threshold_and_twenty_day_gap():
    rows = [
        _row("sh000300", "2025-08-25", 0, 0.5),   # 判定段内，不计
        _row("sh000300", "2025-09-01", 1, 0.10),  # 首报
        _row("sh000300", "2025-09-02", None, 0.9),  # 不在网格上
        _row("sh000300", "2025-09-08", 2, 0.3),   # 20 日内，不是首报
        _row("sh000300", "2025-10-20", 6, 0.3),   # 距上次报警正好 20 日，不是首报
        _row("sh000300", "2025-11-24", 11, 0.2),  # 超过 20 日，首报
        _row("sh000001", "2025-11-24", 11, 0.09),  # 不到 0.10
    ]
    assert log.first_alarms(rows) == [("sh000300", "2025-09-01"), ("sh000300", "2025-11-24")]


def test_backfill_file_covers_seven_indexes_on_the_grid():
    rows = log.read_log(log.BACKFILL)
    assert {r["symbol"] for r in rows} == {
        "sh000001", "sh000016", "sh000300", "sh000905", "sh000688", "sz399001", "sz399006"}
    assert all(r["backfilled"] and r["grid"] is not None and r["windows"] == 38 and r["asof"] >= log.START for r in rows)
    assert all(r["grid"] == log.grid_index(r["asof"]) for r in rows[:14])


def test_index_daily_records_without_touching_the_site():
    wf = yaml.safe_load((ROOT / ".github/workflows/index_daily.yml").read_text(encoding="utf-8"))
    steps = {s.get("name", ""): s for s in wf["jobs"]["fit"]["steps"]}
    step = next(s for n, s in steps.items() if n.startswith("Record negative-bubble damping arms"))
    assert step["continue-on-error"] is True
    assert {k: step["env"][k] for k in log.ENV} == log.ENV
    publish = next(s for s in wf["jobs"]["publish"]["steps"] if s.get("name") == "Publish to stock-results")["run"]
    assert "research_log/neg_damping.jsonl" in publish
    assert publish.count("git switch -c index-publish") == 1
    assert "index/neg" not in publish
    build = (ROOT / "scripts/build_site.sh").read_text(encoding="utf-8")
    assert "research_log" not in build
    assert not list((ROOT / "frontend").rglob("*neg_damping*"))


def test_read_log_merges_backfill_file_and_published_text(tmp_path):
    path = tmp_path / "b.jsonl"
    path.write_text(json.dumps(_row("sh000300", "2025-09-01", 1, 0.0)) + "\n", encoding="utf-8")
    text = "\n".join(json.dumps(r) for r in (
        _row("sh000300", "2025-09-01", 1, 0.9), _row("sh000300", "2026-12-14", 63, 0.2)))
    rows = log.read_log(path, text)
    assert [(r["asof"], r["confidence"]["d05"]) for r in rows] == [("2025-09-01", 0.0), ("2026-12-14", 0.2)]
    assert log.first_alarms(rows) == [("sh000300", "2026-12-14")]
