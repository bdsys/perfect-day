#!/usr/bin/env bash
# Tests for scripts/admin.sh: `llm …` commands run inside the RUNNING api container, which is
# the one joined to llm-hub's gateway network (scripts/nuc/llm-gateway-attach.sh). A one-off
# `docker compose run` container is not on that network, so the gateway was unreachable
# (seen on the NUC 2026-12-07: "The gateway check failed: unreachable. Nothing was sent.").
# Other commands keep the one-off container. A fake docker on PATH logs every call.
# Usage: bash scripts/tests/admin-llm.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="${HERE}/../admin.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

setup() { # setup <api running: 1|0>: a repo copy with no venv, so admin.sh uses docker
    W="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${W}/repo/scripts" "${W}/bin"
    cp "${SRC}" "${W}/repo/scripts/admin.sh"
    echo "# manage.py stand-in" > "${W}/repo/scripts/manage.py"
    : > "${W}/docker.log"
    cat > "${W}/bin/docker" <<FAKE
#!/usr/bin/env bash
echo "docker \$*" >> "${W}/docker.log"
case "\$1" in
  inspect) [ "$1" = 1 ] && echo true || exit 1 ;;
esac
exit 0
FAKE
    chmod +x "${W}/bin/docker"
}
run() { RC=0; OUT="$(PATH="${W}/bin:${PATH}" bash "${W}/repo/scripts/admin.sh" "$@" 2>&1)" || RC=$?; }
logged() { grep -qF -- "$1" "${W}/docker.log"; }

echo "llm compare runs in the running api container"
setup 1
run llm compare --limit 5 --summary
check "exits 0" test "${RC}" -eq 0
check "copies manage.py into the api container" logged "docker cp ${W}/repo/scripts/manage.py perfect-day-api-1:/tmp/pd-manage.py"
check "runs it there with the arguments" logged "docker exec perfect-day-api-1 env PYTHONPATH=/app python /tmp/pd-manage.py llm compare --limit 5 --summary"
check "removes the copy afterwards" logged "docker exec -u 0 perfect-day-api-1 rm -f /tmp/pd-manage.py"
check "starts no one-off container" bash -c "! grep -q 'compose' '${W}/docker.log'"

echo "llm with the api container not running: says so, fails"
setup 0
run llm compare
check "fails" test "${RC}" -ne 0
check "says the api container isn't running" grep -q "perfect-day-api-1" <<<"${OUT}"
check "copies nothing" bash -c "! grep -q 'docker cp' '${W}/docker.log'"

echo "other commands keep the one-off container"
setup 1
run users list
check "exits 0" test "${RC}" -eq 0
check "uses docker compose run" logged "run --rm --no-deps"
check "no docker exec" bash -c "! grep -q 'docker exec' '${W}/docker.log'"

if [ "${FAILS}" -ne 0 ]; then echo "${FAILS} failed"; exit 1; fi
echo "all passed"
