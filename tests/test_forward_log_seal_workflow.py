"""forward_log_seal.yml 结构检查：封存已发布文件、工作日定时、只提交 forward_log/、失败不补封。"""
import re
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github/workflows/forward_log_seal.yml"
TXT = WF.read_text(encoding="utf-8")


def test_schedule_and_permissions():
    cron = re.search(r'cron:\s*"([^"]+)"', TXT).group(1)
    assert cron.split()[-1] == "1-5", "只在工作日运行"
    assert "workflow_dispatch" in TXT
    assert re.search(r"permissions:\s*\n\s+contents: write", TXT)
    jobs = yaml.safe_load(TXT)["jobs"]
    assert list(jobs) == ["seal"], "不再另算一遍，只有封存一个 job"
    assert jobs["seal"]["timeout-minutes"] == 30
    assert re.search(r"ref:\s*main", TXT), "必须在 main 上封存"


def test_seals_the_published_files_not_a_second_fit():
    workflow = yaml.safe_load(TXT)
    symbols = ["sh000001", "sh000016", "sh000300", "sh000905", "sz399001", "sz399006"]
    steps = workflow["jobs"]["seal"]["steps"]
    fetch = next(step for step in steps if step.get("id") == "published")
    assert "for sym in " + " ".join(symbols) + "; do" in fetch["run"]
    assert 'git show "origin/stock-results:index/${sym}_latest.json"' in fetch["run"]
    runs = "\n".join(step.get("run", "") for step in steps)
    assert "daily_update.sh" not in runs and "research.pipeline.index_daily" not in runs, "封存流程里不能再拟合"
    seal = next(step for step in steps if step.get("name") == "Seal and verify")
    assert steps.index(fetch) < steps.index(seal)
    assert 'steps.published.outputs.ready }}" == "true"' in seal["run"], "六个文件不齐或 as-of 不一致时不封存"
    assert "path=index/${sym}_latest.json" in fetch["run"], "每个文件各自的发布时间"
    for flag in ("--src published", "--artifact-commit", "--published-at published_at.json", "--optimizer g3"):
        assert flag in seal["run"], flag
    post = next(step for step in steps if step.get("name", "").startswith("Post-check"))
    assert "forward_log published --src published" in post["run"]


def test_index_daily_triggers_the_seal_after_publishing():
    text = (WF.parent / "index_daily.yml").read_text(encoding="utf-8")
    assert 'optimizer != "g3"' in text, "别的优化器发布的当日文件不能让定时任务跳过"
    assert text.index("git push origin HEAD:stock-results") < text.index("gh workflow run forward_log_seal.yml --ref main")


def test_commits_only_forward_log():
    adds = [ln.strip() for ln in TXT.splitlines() if ln.strip().startswith("git add ")]
    assert adds == ["git add forward_log/"], adds
    assert "git checkout -- ." in TXT, "其余已跟踪文件改动不得进入 main"
    assert "git push origin HEAD:main" in TXT
    assert "forward_log check" in TXT
    assert 'git config user.name' in TXT and 'git config user.email' in TXT, "rebase 需要提交者身份"


def test_guard_checks_deadline_and_discards_multiple_asofs():
    i = TXT.index("Guard")
    j = TXT.index("Commit forward_log to main")
    guard = TXT[i:j]
    assert "Asia/Shanghai" in guard
    assert 'guard --asof "$new_asofs"' in guard
    assert '--now "$sealed_last"' in guard, "按封存记录的 sealed_at 判定时限，不按校验时刻"
    assert "if [[ ${#asof_values[@]} -gt 1 ]]" in guard
    assert 'echo "::warning::$guard_output; discarding' in guard
    assert 'git checkout -- forward_log/' in guard and "git clean -fdq forward_log/" in guard
    assert i < j, "守卫必须在提交之前"


def test_no_backfill_flags():
    assert 'guard --asof "$new_asofs"' in TXT
    assert "forward_log seal --asof" not in TXT, "seal 仍从最新契约读取 as-of"
    assert "--frozen" not in TXT
