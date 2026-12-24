#!/usr/bin/env bash
# scripts/ci/docker-hub-mirror.sh adds the mirror and keeps the rest of the runner's settings.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
FAILS=0
check() { if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1: expected $2, got $3"; FAILS=$((FAILS + 1)); fi; }
run() { DOCKER_DAEMON_JSON="$1" bash "$ROOT/scripts/ci/docker-hub-mirror.sh"; }

run "$WORK/none.json"
check "no file yet" '{"registry-mirrors":["https://mirror.gcr.io"]}' "$(jq -c . "$WORK/none.json")"
echo '{"cgroup-parent":"/actions_job","registry-mirrors":["https://other.example"]}' > "$WORK/some.json"
run "$WORK/some.json"; run "$WORK/some.json"
check "keeps other settings" '"/actions_job"' "$(jq -c '.["cgroup-parent"]' "$WORK/some.json")"
check "adds the mirror once" '["https://mirror.gcr.io","https://other.example"]' "$(jq -c '.["registry-mirrors"]' "$WORK/some.json")"

[ "$FAILS" = 0 ] || { echo "docker-hub-mirror: $FAILS failed"; exit 1; }
echo "docker-hub-mirror: all passed"
