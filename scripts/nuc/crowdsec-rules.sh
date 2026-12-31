#!/usr/bin/env bash
# scripts/nuc/crowdsec-rules.sh — update CrowdSec's rules every day (tracker row 161).
#
# The rules for known holes (crowdsecurity/appsec-virtual-patching) are updated and loaded
# with a reload: about a second in which pages load unchecked. New rules that don't pass
# CrowdSec's own check are not loaded; it carries on with the ones it has.
# The OWASP rules are a named version (crs-4.31 in docker-compose.nuc.yml) and are NOT moved:
# a new version could stop ordinary writing, so it comes with a tested release. This only
# says when there is one.
# Result: status/crowdsec-rules.json and pd_firewall_* for Grafana, which alerts when
# last_success is over 7 days old.
#
#   sudo ./scripts/nuc/crowdsec-rules.sh            update now
#   sudo ./scripts/nuc/crowdsec-rules.sh --install  timer on (40-update.sh)
#   sudo ./scripts/nuc/crowdsec-rules.sh --off      timer off (its unit files stay)
set -uo pipefail
# shellcheck source=lib/status.sh
source "$(dirname "$(readlink -f "$0")")/lib/status.sh"

C="perfect-day-crowdsec-1"
UNIT="perfect-day-crowdsec-rules"
UNIT_DIR="${PD_HOST_ROOT:-}/etc/systemd/system"
WANTS="${UNIT_DIR}/timers.target.wants/${UNIT}.timer"
DEPLOY_DIR="${PD_DEPLOY_DIR:-/opt/perfect-day}"
APPLY="${PD_RULES_APPLY:-1}"
STATUS="crowdsec-rules.json"

in_c() { docker exec "${C}" "$@"; }
installed() { in_c cscli hub list -o json 2>/dev/null; }
versions() { jq -Sc '[.[]? // [] | .[]? | [.name, .local_version]] | sort' <<<"$1" 2>/dev/null; }
collection() { jq -r --arg n "$2" '[.collections[]? | select(.name | test($n))][0].local_version // ""' <<<"$1" 2>/dev/null; }

finish() { # finish <ok|failed> <reason>
    local now last list owasp newest newer=""
    now="$(date -u +%FT%TZ)"
    last="$(jq -r '.last_success // ""' "${PD_STATUS_DIR}/${STATUS}" 2>/dev/null)"
    [ "$1" = ok ] && last="${now}"
    list="$(installed)"
    owasp="$(jq -r '[.collections[]?.name | capture("/crs-(?<v>[0-9.]+)-inband$").v][0] // ""' <<<"${list}" 2>/dev/null)"
    newest="$(in_c cscli collections list -a -o json 2>/dev/null |
        jq -r '.collections[]?.name | capture("/crs-(?<v>[0-9.]+)-inband$").v' 2>/dev/null | sort -V | tail -1)"
    if [ -n "${owasp}" ] && [ -n "${newest}" ] && [ "${newest}" != "${owasp}" ] &&
        [ "$(printf '%s\n%s\n' "${owasp}" "${newest}" | sort -V | tail -1)" = "${newest}" ]; then newer="${newest}"; fi
    status_write_json "${STATUS}" "$(jq -n --arg r "$1" --arg why "$2" --arg at "${now}" --arg last "${last}" \
        --arg k "$(collection "${list}" 'appsec-virtual-patching$')" --arg o "${owasp}" --arg n "${newer}" \
        '{result: $r, reason: $why, last_attempt: $at, last_success: $last, known_holes: $k, owasp: $o}
         + (if $n == "" then {} else {owasp_newer: $n} end)')"
    echo "  CrowdSec rules: $1 ($2)"
    [ "$1" = ok ]; exit $?
}

update() {
    local before after
    [ "$(docker inspect -f '{{.State.Running}}' "${C}" 2>/dev/null)" = true ] || finish failed "CrowdSec is not running"
    before="$(versions "$(installed)")"
    in_c cscli hub update >/dev/null 2>&1 || finish failed "could not download the list of rules"
    in_c cscli hub upgrade >/dev/null 2>&1 || finish failed "could not download the new rules"
    after="$(versions "$(installed)")"
    [ -n "${after}" ] || finish failed "could not read the installed rules"
    [ "${before}" = "${after}" ] && finish ok "no new rules"
    in_c crowdsec -t -c /etc/crowdsec/config.yaml >/dev/null 2>&1 ||
        finish failed "the new rules do not load; still using the old ones"
    in_c kill -HUP 1 || finish failed "could not reload"
    finish ok "new rules loaded"
}

install_timer() {
    mkdir -p "$(dirname "${WANTS}")"
    printf '%s\n' "# Perfect Day (scripts/nuc/crowdsec-rules.sh): CrowdSec's rules, daily (row 161)." \
        "[Unit]" "Description=Update Perfect Day's web firewall rules" "After=docker.service" "" \
        "[Service]" "Type=oneshot" "ExecStart=${DEPLOY_DIR}/scripts/nuc/crowdsec-rules.sh" > "${UNIT_DIR}/${UNIT}.service"
    # 12:30 UTC: after the nightly backup (03:00 Pacific). Persistent: a missed run is made up.
    printf '%s\n' "[Unit]" "Description=Update Perfect Day's web firewall rules every day" "" \
        "[Timer]" "OnCalendar=*-*-* 12:30:00 UTC" "RandomizedDelaySec=15min" "Persistent=true" "" \
        "[Install]" "WantedBy=timers.target" > "${UNIT_DIR}/${UNIT}.timer"
    chmod 0644 "${UNIT_DIR}/${UNIT}.service" "${UNIT_DIR}/${UNIT}.timer"
    ln -sfn "/etc/systemd/system/${UNIT}.timer" "${WANTS}"
    if [ "${APPLY}" = 1 ]; then systemctl daemon-reload && systemctl start "${UNIT}.timer"; fi
    echo "  timer ${UNIT}.timer on (daily)"
}

if [ "${APPLY}" = 1 ] && [ "$(id -u)" -ne 0 ]; then echo "ERROR: run as root (use sudo)." >&2; exit 1; fi
case "${1:-}" in
    --install) install_timer ;;
    --off) systemctl disable --now "${UNIT}.timer" ;;
    "") update ;;
    *) echo "Usage: $0 [--install|--off]" >&2; exit 2 ;;
esac
