#!/usr/bin/env bash
# The deploy, first-deploy and rollback scripts set their own umask (022) before git writes
# any file. Since PR #122 the API image runs as uid 10001 and copies the checkout with
# `COPY . .`; a caller's `umask 077` (the runbook dumps the database with it) survives sudo,
# so `git pull` would write 0600 files the app cannot read and the app would not start.
# Usage: bash scripts/nuc/tests/deploy-umask.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NUC="${HERE}/.."
FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
first_line() { grep -n -m1 -E -- "$2" "$1" | cut -d: -f1; }
umask_before_git() { # umask_before_git <script>
    local u g
    u="$(first_line "$1" '^umask 022$')"
    g="$(first_line "$1" '^[[:space:]]*(if ! )?git (pull|clone|checkout|fetch)')"
    [ -n "${u}" ] && [ -n "${g}" ] && [ "${u}" -lt "${g}" ]
}

for s in 20-deploy.sh 40-update.sh 50-rollback.sh; do
    check "${s} sets umask 022 before its first git command" umask_before_git "${NUC}/${s}"
done

# What the line buys: under a caller's 077, files git writes after it are world-readable.
WORK="$(mktemp -d)"; trap 'rm -rf "${WORK}"' EXIT
(
    umask 077
    umask 022
    echo x > "${WORK}/f"
)
check "a file written after 'umask 022' is 644 even under a caller's 077" \
    test "$(stat -c %a "${WORK}/f")" = 644

if [ "${FAILS}" -gt 0 ]; then echo "deploy-umask: ${FAILS} failed"; exit 1; fi
echo "deploy-umask: all passed"
