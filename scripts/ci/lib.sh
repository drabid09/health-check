# Shared by the workflows:  source scripts/ci/lib.sh
#
# retry N command...   run a command up to N times, waiting longer after each failure. GitHub's API, npm and pip
#                      all fail now and then for a few seconds; one such blip must not fail a whole run.
retry() {
  local tries="$1"; shift
  local n=1
  while true; do
    "$@" && return 0
    if [ "$n" -ge "$tries" ]; then
      echo "::warning::'$1 $2' still failing after $tries attempts" >&2
      return 1
    fi
    sleep $((n * 6))
    n=$((n + 1))
  done
}
