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
    status_metrics_write
}

# status_mark_rollback <commit>: adds to deploy-status.json what a rollback went back to, so
# that the Backlog page knows what is live (row 172). The deploy's own result stays as it
# was. Never fails: a rollback must not stop over a note.
status_mark_rollback() {
    local file="${PD_STATUS_DIR}/deploy-status.json" json
    json="$(jq --arg commit "$1" --arg at "$(date -u +%FT%TZ)" \
        '. + {rolled_back_to: $commit, rolled_back_at: $at}' "${file}" 2>/dev/null)" || return 0
    status_write_json deploy-status.json "${json}" || true
}

# The numbers Grafana alerts on (tracker row 134): backup and deploy results and times,
# from the status files, as ${PD_METRICS_DIR}/perfect-day.prom. The collector runs
# unprivileged and cannot open the status folder, so this one is world-readable (0755,
# file 0644): it holds numbers only, never a commit, an error text or a size.
PD_METRICS_DIR="${PD_LOG_DIR}/metrics"

# status_metrics_write: rewrites the file atomically from whatever status files are
# readable now; a missing or broken one only leaves its own numbers out. Never fails.
status_metrics_write() {
    local tmp
    { mkdir -p "${PD_METRICS_DIR}" && chmod 0755 "${PD_METRICS_DIR}"; } 2>/dev/null || return 0
    tmp="$(mktemp "${PD_METRICS_DIR}/.perfect-day.prom.XXXX" 2>/dev/null)" || return 0
    {
        _status_metrics backup-status.json '
            gauge("pd_backup_ok"; if .result == "ok" then 1 else 0 end),
            gauge("pd_backup_last_attempt_timestamp_seconds"; .last_attempt | ts),
            gauge("pd_backup_last_local_success_timestamp_seconds"; .last_local_success | ts),
            gauge("pd_backup_last_nas_success_timestamp_seconds"; .last_nas_success | ts)'
        _status_metrics deploy-status.json '
            gauge("pd_deploy_ok"; if .result == "ok" then 1 else 0 end),
            gauge("pd_deploy_finished_timestamp_seconds"; .finished_at | ts)'
        _status_metrics crowdsec-rules.json '
            gauge("pd_firewall_rules_ok"; if .result == "ok" then 1 else 0 end),
            gauge("pd_firewall_rules_last_success_timestamp_seconds"; .last_success | ts),
            gauge("pd_firewall_owasp_newer"; if .owasp_newer then 1 else 0 end)'
    } > "${tmp}" && chmod 0644 "${tmp}" && mv "${tmp}" "${PD_METRICS_DIR}/perfect-day.prom" \
        || rm -f "${tmp}"
    return 0
}

# _status_metrics <status file> <jq lines>: prints the file's numbers, or nothing.
_status_metrics() {
    local file="${PD_STATUS_DIR}/$1"
    [ -r "${file}" ] || return 0
    jq -r '
        def ts: if type == "string" then (try fromdateiso8601 catch empty) else empty end;
        def gauge(name; value): value | "# TYPE \(name) gauge\n\(name) \(. | floor)";
        '"$2" "${file}" 2>/dev/null || true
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
