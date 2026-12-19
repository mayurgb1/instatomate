#!/usr/bin/env bash
# Commit state.json back to the repo safely (retry with rebase on races).
set -euo pipefail
FILES="${FILES:-state.json}"
existing=""
for f in $FILES; do [ -f "$f" ] && existing="$existing $f"; done
[ -n "$existing" ] || exit 0
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add $existing
if git diff --cached --quiet; then echo "$existing unchanged"; exit 0; fi
git commit -q -m "chore(state): update from ${1:-run} [skip ci]"
branch="${GITHUB_REF_NAME:-main}"
for i in 1 2 3 4 5; do
  # -X theirs during a rebase keeps OUR freshly written state.json on conflict
  if git pull -q --rebase -X theirs origin "$branch" && git push -q origin "HEAD:$branch"; then
    echo "$existing committed"; exit 0
  fi
  sleep $((i * 3))
done
echo "::error::failed to push $existing"; exit 1
