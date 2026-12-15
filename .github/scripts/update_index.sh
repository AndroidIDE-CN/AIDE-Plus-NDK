#!/usr/bin/env bash
set -euo pipefail
repo=${GITHUB_REPOSITORY:-AndroidIDE-CN/AIDE-Plus-NDK}
git config user.name github-actions[bot]
git config user.email 41898282+github-actions[bot]@users.noreply.github.com
for attempt in 1 2 3 4 5; do
  git fetch origin main
  # Discard only the parent of the failed push, never rebase stale index data.
  git switch --detach FETCH_HEAD
  python3 -m packager.index --repository "$repo"
  python3 -m packager.index --check --repository "$repo"
  if [[ -n ${ATTEMPTED_TAGS:-} ]]; then python3 -m packager.plan --record; fi
  git add index.json failed.json
  if git diff --cached --quiet; then
    exit 0
  fi
  git commit -m 'chore: 更新 NDK 发布索引'
  if git push origin HEAD:main; then
    exit 0
  fi
  sleep "$attempt"
done
echo 'Could not push index.json after five fast-forward retries' >&2
exit 1
