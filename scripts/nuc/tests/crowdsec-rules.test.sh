#!/usr/bin/env bash
# Tests scripts/nuc/crowdsec-rules.sh, the daily update of CrowdSec's rules (row 161), with a
# stand-in for docker. Usage: bash scripts/nuc/tests/crowdsec-rules.test.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "${WORK}"' EXIT
FAILS=0
check() { local d="$1"; shift; if "$@"; then echo "  ok   ${d}"; else echo "  FAIL ${d}"; FAILS=$((FAILS + 1)); fi; }
mkdir -p "${WORK}/bin"
cat > "${WORK}/bin/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >> "${WORK}/calls"
case "$*" in
    inspect*) echo "${RUNNING:-true}" ;;
    *"hub update"*) exit "${UPDATE_RC:-0}" ;;
    *"hub upgrade"*) [ "${UPGRADE_RC:-0}" = 0 ] && cp "${WORK}/after.json" "${WORK}/now.json"; exit "${UPGRADE_RC:-0}" ;;
    *"hub list -o json"*) cat "${WORK}/now.json" ;;
    *"collections list -a -o json"*) cat "${WORK}/offered.json" ;;
    *"crowdsec -t"*) exit "${CONFIG_RC:-0}" ;;
esac
EOF
chmod +x "${WORK}/bin/docker"
OLD='{"collections":[{"name":"crowdsecurity/appsec-virtual-patching","local_version":"17.3"},{"name":"crowdsecurity/crs-4.31-inband","local_version":"0.1"}]}'
NEW="${OLD/17.3/17.8}"
export WORK PATH="${WORK}/bin:${PATH}" PD_LOG_DIR="${WORK}/log" PD_HOST_ROOT="${WORK}/root" PD_RULES_APPLY=0
run() { # run <after json> [VAR=value...]
    local after="$1"; shift
    : > "${WORK}/calls"; echo "${OLD}" > "${WORK}/now.json"; echo "${after}" > "${WORK}/after.json"
    RC=0; OUT="$(env "$@" bash "${ROOT}/scripts/nuc/crowdsec-rules.sh" 2>&1)" || RC=$?
}
st() { jq -r "$1" "${PD_LOG_DIR}/status/crowdsec-rules.json" 2>/dev/null || echo none; }
reloaded() { grep -q 'kill -HUP 1' "${WORK}/calls"; }
echo '{"collections":[{"name":"crowdsecurity/crs-4.31-inband"},{"name":"crowdsecurity/crs-4.9-inband"}]}' > "${WORK}/offered.json"

run "${NEW}"
check "new rules: succeeds" test "${RC}" = 0
check "new rules: checked, then reloaded" bash -c "grep -n 'crowdsec -t\|kill -HUP' '${WORK}/calls' | head -1 | grep -q 'crowdsec -t' && grep -q 'kill -HUP 1' '${WORK}/calls'"
check "new rules: ok, with the version" test "$(st '.result + " " + .known_holes')" = "ok 17.8"
GOOD="$(st .last_success)"
check "new rules: the time is kept" test -n "${GOOD}" -a "${GOOD}" != null
check "no newer OWASP rules (4.9 is older than 4.31)" test "$(st '.owasp + "|" + (.owasp_newer // "none")')" = "4.31|none"
run "${OLD}"
check "nothing new: ok" test "$(st .result)" = ok
check "nothing new: no reload" bash -c "! grep -q 'kill -HUP' '${WORK}/calls'"
GOOD="$(st .last_success)"
run "${NEW}" CONFIG_RC=1
check "rules that don't load: fails" test "${RC}" != 0
check "rules that don't load: the running ones stay" bash -c "! grep -q 'kill -HUP' '${WORK}/calls'"
check "rules that don't load: failed, last success kept" test "$(st '.result + " " + .last_success')" = "failed ${GOOD}"
for v in UPDATE_RC=1 UPGRADE_RC=1 RUNNING=false; do
    run "${NEW}" "${v}"
    check "${v}: failed, no reload, last success kept" test "${RC}|$(st '.result + " " + .last_success')|$(reloaded && echo reload)" = "1|failed ${GOOD}|"
done
echo '{"collections":[{"name":"crowdsecurity/crs-4.31-inband"},{"name":"crowdsecurity/crs-4.32-inband"},{"name":"crowdsecurity/crs-4.32"}]}' > "${WORK}/offered.json"
run "${OLD}"
check "newer OWASP rules are named, never installed" test "$(st .owasp_newer)|$(grep -c 'install' "${WORK}/calls" || true)" = "4.32|0"
P="${PD_LOG_DIR}/metrics/perfect-day.prom"
check "Grafana gets the last success and the result" bash -c "grep -q '^pd_firewall_rules_ok 1$' '${P}' && grep -qE '^pd_firewall_rules_last_success_timestamp_seconds [0-9]{10}$' '${P}'"
check "Grafana gets the newer-OWASP notice" grep -q '^pd_firewall_owasp_newer 1$' "${P}"
bash "${ROOT}/scripts/nuc/crowdsec-rules.sh" --install >/dev/null
T="${PD_HOST_ROOT}/etc/systemd/system/perfect-day-crowdsec-rules.timer"
check "the timer runs daily and catches up after a power cut" bash -c "grep -q '^OnCalendar=.*' '${T}' && grep -qx 'Persistent=true' '${T}' && test -L '${PD_HOST_ROOT}/etc/systemd/system/timers.target.wants/perfect-day-crowdsec-rules.timer'"
if [ "${FAILS}" -gt 0 ]; then echo "crowdsec-rules: ${FAILS} failed"; exit 1; fi
echo "crowdsec-rules: all passed"
