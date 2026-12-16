"""No external writes. Reproduce the observed publication and handoff failure paths."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.guard_index_publish import stage

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows"
SYM = "sh000016"
DAY = "2026-12-14"


def payload(day=DAY, opt="g3", symbol=SYM):
    return json.dumps({"symbol": symbol, "asof": day, "params": {"optimizer": opt}}).encode()


def test_same_day_and_sealed_cannot_be_overwritten(tmp_path):
    source, target, ledger = (tmp_path / f for f in ("source", "latest", "ledger"))
    ledger.write_text("")
    source.write_bytes(payload())
    assert stage(source, target, ledger, SYM, DAY) == "staged"
    source.write_bytes(payload() + b" ")
    assert "first" in stage(source, target, ledger, SYM, DAY)
    assert target.read_bytes() == payload()
    sha = hashlib.sha256(payload()).hexdigest()
    ledger.write_text(json.dumps({"symbol": SYM, "asof": DAY, "sha256": sha}))
    assert "skipped" in stage(source, target, ledger, SYM, DAY)
    assert target.read_bytes() == payload()
    target.write_bytes(payload() + b"\n")
    with pytest.raises(ValueError, match="no matching sealed"):
        stage(source, target, ledger, SYM, DAY)
    source.write_bytes(payload())
    assert stage(source, target, ledger, SYM, DAY) == "staged"
    assert target.read_bytes() == payload()
    source.write_bytes(payload("2026-12-15"))
    assert stage(source, target, ledger, SYM, "2026-12-15") == "staged"


@pytest.mark.parametrize("invalid", ["wrong_symbol", "wrong_date", "rollback", "ledger"])
def test_invalid_candidate_does_not_write(tmp_path, invalid):
    source, target, ledger = (tmp_path / f for f in ("source", "latest", "ledger"))
    ledger.write_text("")
    source.write_bytes(payload())
    if invalid == "wrong_symbol":
        source.write_bytes(payload(symbol="sh000300"))
    elif invalid == "wrong_date":
        source.write_bytes(payload("2026-12-13"))
    elif invalid == "rollback":
        target.write_bytes(payload("2026-12-15"))
    else:
        ledger.write_text(json.dumps({"symbol": SYM, "asof": "2026-12-15", "sha256": "a"}))
    with pytest.raises(ValueError):
        stage(source, target, ledger, SYM, DAY)
    assert not target.exists() or target.read_bytes() == payload("2026-12-15")


def test_workflow_guards_are_wired():
    index = (WF / "index_daily.yml").read_text(encoding="utf-8")
    assert index.index("git show origin/main:forward_log/ledger.jsonl") < index.index("git switch")
    assert index.index('python "$RUNNER_TEMP/guard_index_publish.py"') < index.index("git add")
    assert 'cp "$source" "$target"' not in index
    growth = (WF / "growth_daily.yml").read_text(encoding="utf-8")
    assert "for attempt in 1 2 3" in growth
    assert "rebase origin/stock-results" in growth
    assert "if git push origin HEAD:stock-results; then" in growth
    assert "git push --force" not in growth
    universe = (WF / "universe_refresh.yml").read_text(encoding="utf-8")
    assert "github.event_name != 'pull_request'" in universe
    assert universe.index("Pending universe PR preserved") < universe.index("git push")
    assert "git push --force" not in universe
    assert "bash scripts/universe_handoff.sh" in universe
    for name in ("tick_archive_daily", "universe_refresh", "growth_daily", "index_daily"):
        assert yaml.safe_load((WF / (name + ".yml")).read_text(encoding="utf-8"))["jobs"]


@pytest.mark.parametrize(
    ("error", "returncode", "expect"),
    [
        ("", 0, "draft"),
        ("GraphQL: GitHub Actions is not permitted to create or approve pull requests", 0, "manual_required"),
        ("other error", 1, None),
    ],
)
def test_handoff_only_recognizes_known_policy(tmp_path, error, returncode, expect):
    bash = shutil.which("bash")
    if os.name == "nt":
        bash = str(Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe")
    if not bash or not Path(bash).is_file():
        pytest.skip("requires bash")
    (tmp_path / "body.md").write_text("changes", encoding="utf-8")
    code = """
gh() {
  [[ $1 == pr && $2 == create && $3 == --draft ]] || return 3
  if [[ -n "$MOCK_ERROR" ]]; then echo "$MOCK_ERROR" >&2; return 1; fi
  echo stub
}
source ./handoff.sh auto/universe-test body.md
"""
    (tmp_path / "handoff.sh").write_bytes((ROOT / "scripts/universe_handoff.sh").read_bytes().replace(b"\r\n", b"\n"))
    result = subprocess.run(
        [bash, "-c", code], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "GITHUB_STEP_SUMMARY": "summary", "GITHUB_OUTPUT": "outputs",
             "GITHUB_REPOSITORY": "owner/repo", "GITHUB_SERVER_URL": "https://github.com", "MOCK_ERROR": error},
    )
    assert result.returncode == returncode, result.stderr
    if expect:
        assert (tmp_path / "outputs").read_text().strip() == "handoff=" + expect
        if error:
            assert "/compare/main...auto/universe-test?expand=1" in (tmp_path / "summary").read_text(encoding="utf-8")
    else:
        assert not (tmp_path / "outputs").exists()
