#!/usr/bin/env bash
# The status folder the admin panel reads (tracker row 62; design:
# docs/superpowers/specs/2026-12-05-admin-panel-design.md).
#
# /var/log/perfect-day/status/ holds backup-status.json, drill-status.json and
# deploy-status.json. The admin container mounts the folder read-only. It mounts the
# folder, not single files, because these files are replaced with mv, which a
# single-file mount would never see. Root-only (0700, files 0600); the admin container
# runs as root (row 46 must change this when containers stop running as root).
#
# Paths come from the environment with the production default, as lib/backup.sh's do.
# shellcheck disable=SC2034  # PD_STATUS_DIR is used by the scripts that source this

PD_LOG_DIR="${PD_LOG_DIR:-/var/log/perfect-day}"
PD_STATUS_DIR="${PD_LOG_DIR}/status"

# status_dir_prepare: makes the folder (0700) and moves an older
# ${PD_LOG_DIR}/backup-status.json into it, leaving a relative symlink at the old path
# so `cat /var/log/perfect-day/backup-status.json` (runbooks, 30-backup.sh) still
# works. Safe to run any number of times.
status_dir_prepare() {
    mkdir -p "${PD_STATUS_DIR}"
    # mkdir -m changes nothing on a folder that exists (docker makes a missing bind
    # mount source as 0755), so set the mode every time.
    chmod 0700 "${PD_STATUS_DIR}"
    local old="${PD_LOG_DIR}/backup-status.json"
    if [ -f "${old}" ] && [ ! -L "${old}" ]; then
        mv "${old}" "${PD_STATUS_DIR}/backup-status.json"
    fi
    if [ ! -L "${old}" ]; then
        ln -s status/backup-status.json "${old}"
    fi
}

# status_write_json <name> <json>: writes ${PD_STATUS_DIR}/<name> atomically, mode
# 0600. Refuses (non-zero, nothing written) if <json> is not valid JSON.
status_write_json() {
    local name="$1" json="$2" tmp
    jq -e . >/dev/null 2>&1 <<<"${json}" || { echo "status_write_json: ${name}: not valid JSON" >&2; return 1; }
    mkdir -p "${PD_STATUS_DIR}"
    tmp="$(mktemp "${PD_STATUS_DIR}/.${name}.XXXX")"
    chmod 0600 "${tmp}"
    jq . <<<"${json}" > "${tmp}" || { rm -f "${tmp}"; return 1; }
    mv "${tmp}" "${PD_STATUS_DIR}/${name}"
}

# pd_lan_ip / pd_lan_subnet: the NUC's IPv4 address and home subnet, from the
# interface the default route uses (e.g. 192.168.1.20 and 192.168.1.0/24). Print
# nothing and fail when there is no default route or no IPv4 address on it.
_pd_lan_cidr() {
    local dev cidr
    dev="$(ip route show default 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "dev") { print $(i + 1); exit }}')"
    [ -n "${dev}" ] || return 1
    cidr="$(ip -o -4 addr show dev "${dev}" 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "inet") { print $(i + 1); exit }}')"
    [ -n "${cidr}" ] || return 1
    echo "${cidr}"
}

pd_lan_ip() {
    local cidr
    cidr="$(_pd_lan_cidr)" || return 1
    echo "${cidr%/*}"
}

pd_lan_subnet() {
    local cidr
    cidr="$(_pd_lan_cidr)" || return 1
    python3 -c 'import ipaddress, sys; print(ipaddress.ip_interface(sys.argv[1]).network)' "${cidr}"
}
