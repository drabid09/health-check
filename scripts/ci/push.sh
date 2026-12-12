#!/usr/bin/env bash
# Commit the given paths and push them to main, however many other runs are pushing at the same moment.
#
#   scripts/ci/push.sh "<commit message>" <path> [<path> ...]
#
# Writes changed=true|false to $GITHUB_OUTPUT. Exits 0 when there was nothing to commit or the push landed,
# 1 only if main could not be reached after every attempt.
#
# Each workflow writes its own files, so two runs rarely touch the same one. When they do:
#   - literature files are append-only and merge as a union (see .gitattributes), so no record is lost
#   - elsewhere this run's lines win where the two overlap, and a JSON file a merge left unreadable is taken
#     whole from this run
set -u
message="$1"; shift
out="${GITHUB_OUTPUT:-/dev/null}"
branch="${PUSH_BRANCH:-main}"
attempts="${PUSH_ATTEMPTS:-8}"

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for path in "$@"; do git add -A -- "$path" 2>/dev/null || true; done
if git diff --cached --quiet; then
  echo "Nothing to commit"
  echo "changed=false" >> "$out"
  exit 0
fi
git commit -q -m "$message"
ours="$(git rev-parse HEAD)"
touched=()
while IFS= read -r f; do touched+=("$f"); done < <(git diff --name-only HEAD~1 HEAD)

repair_json() {       # a JSON file this run wrote that no longer parses after a merge is restored from this run
  local f fixed=0
  for f in "${touched[@]}"; do
    case "$f" in
      *.json)
        if [ -f "$f" ] && ! python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$f" 2>/dev/null; then
          git checkout -q "$ours" -- "$f" && git add -- "$f" && fixed=1
        fi ;;
    esac
  done
  if [ "$fixed" = 1 ]; then git commit -q -m "$message"; fi
  return 0
}

n=1
while [ "$n" -le "$attempts" ]; do
  if git push -q origin "HEAD:$branch" 2>/dev/null; then
    echo "Pushed on attempt $n"
    echo "changed=true" >> "$out"
    exit 0
  fi
  sleep $(( (RANDOM % 4) + n * ${PUSH_WAIT:-3} ))
  n=$((n + 1))
  git fetch -q origin "$branch" || continue
  if git rebase -q -X theirs "origin/$branch" 2>/dev/null; then
    repair_json
    continue
  fi
  # The histories could not be combined line by line: start again from main and lay this run's files on top.
  git rebase --abort 2>/dev/null || true
  git reset -q --hard "origin/$branch"
  git checkout -q "$ours" -- "${touched[@]}" 2>/dev/null || true
  git add -A -- "${touched[@]}"
  git diff --cached --quiet || git commit -q -m "$message"
done
echo "::error::Could not push to $branch after $attempts attempts"
echo "changed=false" >> "$out"
exit 1
