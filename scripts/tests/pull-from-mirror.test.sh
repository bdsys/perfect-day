#!/usr/bin/env bash
# scripts/ci/pull-from-mirror.sh: the right address and name, and never a failed job.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
cat > "$WORK/docker" <<'S'
#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case "$*" in *missing*) exit 1 ;; esac
S
chmod +x "$WORK/docker"
export CALLS="$WORK/calls"
PATH="$WORK:$PATH" bash "$ROOT/scripts/ci/pull-from-mirror.sh" redis:7-alpine missing:1 dxflrs/garage:v2.6.0 >/dev/null
want='pull -q mirror.gcr.io/library/redis:7-alpine
tag mirror.gcr.io/library/redis:7-alpine redis:7-alpine
pull -q mirror.gcr.io/library/missing:1
pull -q mirror.gcr.io/dxflrs/garage:v2.6.0
tag mirror.gcr.io/dxflrs/garage:v2.6.0 dxflrs/garage:v2.6.0'
[ "$(cat "$CALLS")" = "$want" ] || { echo "FAIL: docker was called with:"; cat "$CALLS"; exit 1; }
echo "pull-from-mirror: all passed"
