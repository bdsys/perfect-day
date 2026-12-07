#!/usr/bin/env bash
# scripts/nuc/llm-gateway-attach.sh — join Perfect Day's api and worker to the local AI
# gateway's network, if there is one (tracker row 28).
#
# Perfect Day is only a USER of Andrew's gateway (Andrew, 2026-12-06): llm-hub owns the
# network `llm-hub-clients`, where only its LiteLLM sits, and knows nothing about Perfect
# Day. Perfect Day's compose file never names that network, so neither project needs the
# other to start. This script attaches Perfect Day's OWN two containers to it, and only when
# the gateway is set up (LLM_GATEWAY_URL in app.env) and the network exists. Otherwise it
# does nothing: the gateway is unreachable and drafts go to Claude, as designed.
#
# Run by 40-update.sh (--install) and 50-rollback.sh after they start the containers, and
# every 10 minutes by a timer (after a reboot compose recreates the containers without the
# attachment; llm-hub may also come up after Perfect Day). It never fails: exit 0 always,
# except --install/--uninstall without root.
#
# Self-heal: Docker will not start a stopped container whose network was deleted (seen
# 2026-12-06), so an api or worker stopped with "network … not found" is recreated.
# It also removes `perfect-day-llm-gateway`, the network PR #132 had Perfect Day own, once
# nothing is on it.
#
#   sudo ./scripts/nuc/llm-gateway-attach.sh              attach now
#   sudo ./scripts/nuc/llm-gateway-attach.sh --install    timer on if set up (off if not), then attach
#   sudo ./scripts/nuc/llm-gateway-attach.sh --uninstall  timer off
set -uo pipefail

NETWORK="llm-hub-clients"                 # owned by llm-hub (bdsys/local-llm-project)
OLD_NETWORK="perfect-day-llm-gateway"     # owned by Perfect Day in PR #132; no longer used
PROJECT="perfect-day"
SERVICES=(api worker)
APP_ENV="${PD_APP_ENV:-/etc/perfect-day/app.env}"
ROOT="${PD_HOST_ROOT:-}"
DEPLOY_DIR="${PD_DEPLOY_DIR:-/opt/perfect-day}"
APPLY="${PD_ATTACH_APPLY:-1}"

UNIT="perfect-day-llm-gateway-attach"
UNIT_DIR="${ROOT}/etc/systemd/system"
WANTS="${UNIT_DIR}/timers.target.wants/${UNIT}.timer"

set_up() { # LLM_GATEWAY_URL has a value in app.env
    local url
    url="$(grep -E '^LLM_GATEWAY_URL=' "${APP_ENV}" 2>/dev/null | tail -1 | cut -d= -f2-)"
    [ -n "${url}" ]
}

container() { echo "${PROJECT}-$1-1"; }

self_heal() {
    local svc c err stuck=0
    for svc in "${SERVICES[@]}"; do
        c="$(container "${svc}")"
        docker inspect -f '{{.State.Running}}' "${c}" >/dev/null 2>&1 || continue
        [ "$(docker inspect -f '{{.State.Running}}' "${c}")" = true ] && continue
        err="$(docker inspect -f '{{.State.Error}}' "${c}" 2>/dev/null)"
        if [[ "${err}" == *network* && "${err}" == *"not found"* ]]; then stuck=1; fi
    done
    if [ "${stuck}" = 1 ]; then
        echo "  api/worker stopped on a network that is gone: recreating them"
        (cd "${DEPLOY_DIR}" && docker compose --profile nuc up -d --no-deps --force-recreate "${SERVICES[@]}") \
            || echo "  WARN: recreate failed; run it by hand in ${DEPLOY_DIR}"
    fi
}

remove_old_network() {
    docker network inspect "${OLD_NETWORK}" >/dev/null 2>&1 || return 0
    local on
    on="$(docker network inspect "${OLD_NETWORK}" --format '{{range .Containers}}{{.Name}} {{end}}' | tr -d ' ')"
    if [ -z "${on}" ]; then
        docker network rm "${OLD_NETWORK}" >/dev/null && echo "  removed the old network ${OLD_NETWORK}"
    else
        echo "  kept the old network ${OLD_NETWORK}: something is still on it"
    fi
}

attach() {
    self_heal
    remove_old_network
    if ! set_up; then
        echo "  local AI gateway not set up (no LLM_GATEWAY_URL): nothing to attach"
        return 0
    fi
    if ! docker network inspect "${NETWORK}" >/dev/null 2>&1; then
        echo "  ${NETWORK} not found (llm-hub not up, or not offering it): drafts go to Claude"
        return 0
    fi
    local on svc c
    on=" $(docker network inspect "${NETWORK}" --format '{{range .Containers}}{{.Name}} {{end}}') "
    for svc in "${SERVICES[@]}"; do
        c="$(container "${svc}")"
        [[ "${on}" == *" ${c} "* ]] && continue
        [ "$(docker inspect -f '{{.State.Running}}' "${c}" 2>/dev/null)" = true ] || continue
        if docker network connect "${NETWORK}" "${c}" >/dev/null 2>&1; then
            echo "  attached ${c} to ${NETWORK}"
        elif [[ " $(docker network inspect "${NETWORK}" --format '{{range .Containers}}{{.Name}} {{end}}') " == *" ${c} "* ]]; then
            # Another run (the timer's, started by --install) attached it first (seen 2026-12-07).
            echo "  ${c} is on ${NETWORK}"
        else
            echo "  WARN: could not attach ${c} to ${NETWORK}"
        fi
    done
}

write() { # write <path> <content>: only when it differs, mode 0644
    local path="$1" content="$2"
    mkdir -p "$(dirname "${path}")"
    if [ ! -f "${path}" ] || [ "$(cat "${path}")" != "${content}" ]; then
        printf '%s\n' "${content}" > "${path}.tmp" && chmod 0644 "${path}.tmp" && mv "${path}.tmp" "${path}"
    fi
}

install_timer() {
    write "${UNIT_DIR}/${UNIT}.service" "# Perfect Day (scripts/nuc/llm-gateway-attach.sh): join api and worker to llm-hub's
# gateway network when the gateway is set up. Never fails.
[Unit]
Description=Attach Perfect Day to the local AI gateway network (if any)
After=docker.service

[Service]
Type=oneshot
ExecStart=${DEPLOY_DIR}/scripts/nuc/llm-gateway-attach.sh"
    write "${UNIT_DIR}/${UNIT}.timer" "[Unit]
Description=Attach Perfect Day to the local AI gateway network every 10 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=10min

[Install]
WantedBy=timers.target"
    mkdir -p "$(dirname "${WANTS}")"
    ln -sfn "/etc/systemd/system/${UNIT}.timer" "${WANTS}"
    if [ "${APPLY}" = 1 ]; then
        systemctl daemon-reload && systemctl start "${UNIT}.timer"
    fi
    echo "  timer ${UNIT}.timer on (every 10 minutes)"
}

uninstall_timer() {
    local had=0
    [ -e "${UNIT_DIR}/${UNIT}.timer" ] && had=1
    if [ "${APPLY}" = 1 ] && [ "${had}" = 1 ]; then
        systemctl stop "${UNIT}.timer" 2>/dev/null || true
    fi
    rm -f "${WANTS}" "${UNIT_DIR}/${UNIT}.timer" "${UNIT_DIR}/${UNIT}.service"
    if [ "${APPLY}" = 1 ] && [ "${had}" = 1 ]; then systemctl daemon-reload; fi
    [ "${had}" = 1 ] && echo "  timer ${UNIT}.timer removed"
    return 0
}

need_root() {
    if [ "${APPLY}" = 1 ] && [ "$(id -u)" -ne 0 ]; then
        echo "ERROR: --install/--uninstall must be run as root (use sudo)." >&2
        exit 1
    fi
}

echo "=== Local AI gateway network ==="
case "${1:-}" in
    --install)
        need_root
        if set_up; then install_timer; else uninstall_timer; fi
        attach ;;
    --uninstall)
        need_root
        uninstall_timer ;;
    "") attach ;;
    *) echo "Usage: $0 [--install|--uninstall]" >&2; exit 2 ;;
esac
exit 0
