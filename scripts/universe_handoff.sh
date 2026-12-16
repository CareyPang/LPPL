#!/usr/bin/env bash
# Preserve the handoff if repository policy allows a branch but not a bot-created PR.
set -euo pipefail
branch="$1"
body="$2"
compare="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/compare/main...${branch}?expand=1"
if result="$(gh pr create --draft --base main --head "$branch" \
  --title "成分名单刷新：上证50 / 沪深300 / 中证500" --body-file "$body" 2>&1)"; then
  printf '### 草稿已建\n\n%s\n' "$result" >> "$GITHUB_STEP_SUMMARY"
  echo 'handoff=draft' >> "$GITHUB_OUTPUT"
  exit 0
fi
printf '%s\n' "$result" >&2
if [[ "$result" != *'GitHub Actions is not permitted to create or approve pull requests'* ]]; then
  exit 1
fi
echo "::warning::Manual PR required. Branch saved. $compare"
{
  echo '### 名单已保存，等待人工创建草稿 PR'
  echo
  printf '仓库禁止 Actions 创建 PR。[核对分支并建立草稿](%s)\n\n' "$compare"
  cat "$body"
} >> "$GITHUB_STEP_SUMMARY"
echo 'handoff=manual_required' >> "$GITHUB_OUTPUT"
