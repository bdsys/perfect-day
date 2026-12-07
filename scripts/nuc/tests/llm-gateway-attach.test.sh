#!/usr/bin/env bash
# Tests for scripts/nuc/llm-gateway-attach.sh (row 28, Andrew 2026-12-06: Perfect Day is
# only a user of the gateway; llm-hub owns its network and never depends on Perfect Day).
# A fake `docker` on PATH answers from a state folder and logs every call; temp dirs only.
# Usage: bash scripts/nuc/tests/llm-gateway-attach.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${HERE}/../llm-gateway-attach.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
logged() { grep -qF -- "$1" "${W}/docker.log"; }
not_logged() { ! grep -qF -- "$1" "${W}/docker.log"; }

# State folder: networks/<name> exists = the network exists; attached/<net>__<container>;
# running/<container>; error/<container> = the container's last start error.
fake_docker() {
    mkdir -p "${W}/bin"
    cat > "${W}/bin/docker" <<'EOF'
#!/usr/bin/env bash
S="${FAKE_STATE}"
echo "docker $*" >> "${S}/../docker.log"
case "$1 $2" in
  "network inspect")
    [ -e "${S}/networks/$3" ] || exit 1
    if [ "${4:-}" = "--format" ]; then
        for f in "${S}"/attached/"$3"__*; do [ -e "$f" ] && printf '%s ' "${f##*__}"; done; echo
    fi ;;
  "network connect")
    # RACE_ATTACH: another run (the timer's) attaches it first, so this connect fails.
    if [ -n "${RACE_ATTACH:-}" ]; then touch "${S}/attached/$3__$4"; exit 1; fi
    touch "${S}/attached/$3__$4" ;;
  "network rm") rm -f "${S}/networks/$3" ;;
  "inspect -f")
    c="$4"
    [ -e "${S}/exists/${c}" ] || exit 1
    case "$3" in
      *State.Running*) [ -e "${S}/running/${c}" ] && echo true || echo false ;;
      *State.Error*) cat "${S}/error/${c}" 2>/dev/null || echo ;;
    esac ;;
  "compose --profile")
    # docker compose --profile nuc up -d --no-deps --force-recreate api worker
    for svc in "${@:8}"; do touch "${S}/running/perfect-day-${svc}-1"; rm -f "${S}/error/perfect-day-${svc}-1"; done ;;
  *) ;;
esac
exit 0
EOF
    chmod +x "${W}/bin/docker"
}

setup() { # setup <gateway url or "">
    W="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${W}/state/networks" "${W}/state/attached" "${W}/state/running" \
        "${W}/state/exists" "${W}/state/error" "${W}/root" "${W}/deploy"
    : > "${W}/docker.log"
    printf 'SECRET_KEY=x\nLLM_GATEWAY_URL=%s\nLLM_GATEWAY_KEY=sk-test\n' "$1" > "${W}/app.env"
    for c in perfect-day-api-1 perfect-day-worker-1; do
        touch "${W}/state/exists/${c}" "${W}/state/running/${c}"
    done
    fake_docker
}

run() { # run [args...]
    PATH="${W}/bin:${PATH}" FAKE_STATE="${W}/state" PD_APP_ENV="${W}/app.env" \
        PD_HOST_ROOT="${W}/root" PD_DEPLOY_DIR="${W}/deploy" PD_ATTACH_APPLY=0 \
        bash "${SCRIPT}" "$@" > "${W}/out.txt" 2>&1
}

echo "not set up: touches nothing, exits 0"
setup ""
touch "${W}/state/networks/llm-hub-clients"
check "exits 0" run
check "connects nothing" not_logged "network connect"
check "says it is not set up" grep -q "not set up" "${W}/out.txt"

echo "set up, llm-hub's network missing: nothing to join, exits 0"
setup "http://litellm:4000/v1"
check "exits 0" run
check "connects nothing" not_logged "network connect"
check "says the network is missing" grep -q "llm-hub-clients" "${W}/out.txt"

echo "set up, network present: attaches only Perfect Day's api and worker"
setup "http://litellm:4000/v1"
touch "${W}/state/networks/llm-hub-clients"
check "exits 0" run
check "attaches api" logged "network connect llm-hub-clients perfect-day-api-1"
check "attaches worker" logged "network connect llm-hub-clients perfect-day-worker-1"
check "touches no other container" bash -c "! grep 'network connect' '${W}/docker.log' | grep -vE 'perfect-day-(api|worker)-1$'"

echo "already attached: no second connect"
: > "${W}/docker.log"
check "exits 0" run
check "connects nothing" not_logged "network connect"

echo "a race: another run attaches it first, so connect fails: not a warning"
# Seen on the NUC 2026-12-07: --install starts the timer, whose run attached the worker first.
setup "http://litellm:4000/v1"
touch "${W}/state/networks/llm-hub-clients"
RACE_ATTACH=1 run
check "exits 0" true
check "no WARN" bash -c "! grep -q WARN '${W}/out.txt'"
check "says it is attached" grep -q "perfect-day-worker-1 is on llm-hub-clients" "${W}/out.txt"

echo "a real failure still warns"
setup "http://litellm:4000/v1"
touch "${W}/state/networks/llm-hub-clients"
# Make every connect fail without attaching.
sed -i 's|"network connect")|"network connect") exit 1 ;; "network connect-unused")|' "${W}/bin/docker"
run
check "warns" grep -q "WARN: could not attach perfect-day-api-1" "${W}/out.txt"

echo "a stopped container is skipped (it joins when it starts and the timer runs)"
setup "http://litellm:4000/v1"
touch "${W}/state/networks/llm-hub-clients"
rm "${W}/state/running/perfect-day-worker-1"
check "exits 0" run
check "attaches api" logged "network connect llm-hub-clients perfect-day-api-1"
check "leaves the stopped worker" not_logged "network connect llm-hub-clients perfect-day-worker-1"

echo "self-heal: a container stuck on a network that is gone is recreated"
# Seen in Docker 2026-12-06: a stopped container whose network was deleted will not start.
setup "http://litellm:4000/v1"
rm "${W}/state/running/perfect-day-api-1"
echo "network 5f3c0a9 not found" > "${W}/state/error/perfect-day-api-1"
check "exits 0" run
check "recreates api and worker" logged "compose --profile nuc up -d --no-deps --force-recreate api worker"
check "says why" grep -q "recreat" "${W}/out.txt"

echo "self-heal runs even when the gateway is no longer set up"
setup ""
rm "${W}/state/running/perfect-day-worker-1"
echo "network llm-hub-clients not found" > "${W}/state/error/perfect-day-worker-1"
check "exits 0" run
check "recreates" logged "--force-recreate api worker"

echo "an unrelated stop error is left alone"
setup "http://litellm:4000/v1"
rm "${W}/state/running/perfect-day-api-1"
echo "OCI runtime exec failed" > "${W}/state/error/perfect-day-api-1"
check "exits 0" run
check "does not recreate" not_logged "--force-recreate"

echo "the old network Perfect Day owned (PR #132) is removed once empty"
setup ""
touch "${W}/state/networks/perfect-day-llm-gateway"
check "exits 0" run
check "removes it" logged "network rm perfect-day-llm-gateway"
setup ""
touch "${W}/state/networks/perfect-day-llm-gateway" "${W}/state/attached/perfect-day-llm-gateway__llm-hub-litellm-1"
check "exits 0 while something is still on it" run
check "keeps it while LiteLLM is on it" not_logged "network rm perfect-day-llm-gateway"

echo "--install with the gateway set up: a 10-minute timer, enabled, then an attach"
setup "http://litellm:4000/v1"
touch "${W}/state/networks/llm-hub-clients"
SVC="${W}/root/etc/systemd/system/perfect-day-llm-gateway-attach.service"
TMR="${W}/root/etc/systemd/system/perfect-day-llm-gateway-attach.timer"
WANTS="${W}/root/etc/systemd/system/timers.target.wants/perfect-day-llm-gateway-attach.timer"
check "exits 0" run --install
check "the service runs this script" grep -qxF "ExecStart=${W}/deploy/scripts/nuc/llm-gateway-attach.sh" "${SVC}"
check "the service is a oneshot" grep -qxF "Type=oneshot" "${SVC}"
check "the timer runs after boot" grep -qxF "OnBootSec=2min" "${TMR}"
check "the timer repeats every 10 minutes" grep -qxF "OnUnitActiveSec=10min" "${TMR}"
check "the timer is enabled" test "$(readlink "${WANTS}" 2>/dev/null)" = "/etc/systemd/system/perfect-day-llm-gateway-attach.timer"
check "files are 0644" test "$(stat -c %a "${TMR}")" = 644
check "it also attached" logged "network connect llm-hub-clients perfect-day-api-1"

echo "--install with the gateway not set up removes the timer"
sed -i 's/^LLM_GATEWAY_URL=.*/LLM_GATEWAY_URL=/' "${W}/app.env"
check "exits 0" run --install
check "service gone" test ! -e "${SVC}"
check "timer gone" test ! -e "${TMR}"
check "enable link gone" test ! -L "${WANTS}"

echo "--uninstall removes the timer"
sed -i 's/^LLM_GATEWAY_URL=.*/LLM_GATEWAY_URL=http:\/\/litellm:4000\/v1/' "${W}/app.env"
run --install
check "exits 0" run --uninstall
check "timer gone" test ! -e "${TMR}"

echo "refuses without root when it would apply"
out="$(PD_APP_ENV="${W}/app.env" PD_HOST_ROOT="${W}/root" bash "${SCRIPT}" --install 2>&1 || true)"
if [ "$(id -u)" -ne 0 ]; then
    check "says it needs root" grep -q "must be run as root" <<<"${out}"
fi

echo "deploy, rollback and teardown call it"
NUC="${HERE}/.."
after_restart() { # after_restart <script> <call>: the call comes after the containers start
    awk -v call="$2" '/Services restarted/{r=1} r && index($0, call){found=1} END{exit !found}' "$1"
}
check "40-update.sh installs and attaches after the restart" \
    after_restart "${NUC}/40-update.sh" "scripts/nuc/llm-gateway-attach.sh --install"
check "50-rollback.sh attaches after the restart" \
    after_restart "${NUC}/50-rollback.sh" "scripts/nuc/llm-gateway-attach.sh"
check "99-teardown.sh removes the timer" grep -qF "llm-gateway-attach.sh --uninstall" "${NUC}/99-teardown.sh"
check "99-teardown.sh no longer talks about a network Perfect Day owned" \
    bash -c "! grep -q 'perfect-day-llm-gateway' '${NUC}/99-teardown.sh'"

if [ "${FAILS}" -ne 0 ]; then echo "${FAILS} failed"; exit 1; fi
echo "all passed"
