#!/usr/bin/env bash
# scripts/nuc/lib/keep-logs.sh — keep the app containers' logs across a deploy (row 74).
#
# A deploy or rollback replaces the app containers, and Docker's logs (json-file) go with
# them. keep_container_logs copies each running app container's log, gzipped, to
#   /var/log/perfect-day/containers/<UTC time>-<reason>/<service>.log.gz
# before that happens, then deletes copies past the limits.
#
# The logs hold visitors' IP addresses (design/08-security-privacy.md, inventory), so:
#   - root only: the folder is 700, the files 600;
#   - kept 14 days (PD_KEPT_LOGS_DAYS), and at most 1 GB in all (PD_KEPT_LOGS_MAX_KB),
#     oldest copies deleted first, the newest always kept;
#   - not in the nightly backup (it takes the database, photos and /etc/perfect-day).
# Link tokens and the X-*-Secret headers are already redacted by Caddy before they reach
# its log (deploy/caddy/Caddyfile.tmpl), so a copy holds no more than the live log.
#
# Never fails: a deploy must not stop because a log could not be copied. Problems are
# printed as warnings and the function returns 0; the callers add `|| true` as well.
# Runs at low CPU and disk priority (nice, ionice idle): the NUC is shared, and a
# container left running for months can hold a large log.
#
# Run from the deploy directory (docker compose finds the project there).

PD_KEPT_LOGS_SERVICES="${PD_KEPT_LOGS_SERVICES:-api web worker beat edge admin}"

keep_container_logs() { # keep_container_logs <reason: deploy|rollback>
    local reason="${1:-deploy}"
    local root="${PD_KEPT_LOGS_DIR:-/var/log/perfect-day/containers}"
    root="${root%/}"
    local days="${PD_KEPT_LOGS_DAYS:-14}"
    local max_kb="${PD_KEPT_LOGS_MAX_KB:-1048576}"
    local dir svc cid kept=0
    dir="${root}/$(date -u +%Y%m%dT%H%M%SZ)-${reason}"
    if ! (umask 077 && mkdir -p "${dir}" && chmod 700 "${root}") 2>/dev/null; then
        echo "  WARNING: could not create ${dir}; the old containers' logs are not kept" >&2
        return 0
    fi
    for svc in ${PD_KEPT_LOGS_SERVICES}; do
        cid="$(docker compose --profile nuc ps -q "${svc}" 2>/dev/null || true)"
        [ -n "${cid}" ] || continue
        if (umask 077 && set -o pipefail \
            && nice -n 10 ionice -c3 docker logs --timestamps "${cid}" 2>&1 \
                | nice -n 10 gzip > "${dir}/${svc}.log.gz"); then
            kept=$((kept + 1))
        else
            rm -f "${dir}/${svc}.log.gz"
            echo "  WARNING: could not copy the ${svc} container's log" >&2
        fi
    done
    echo "  Kept ${kept} container log(s) in ${dir}"
    _prune_kept_logs "${root}" "${days}" "${max_kb}" "${dir}"
    return 0
}

_prune_kept_logs() { # _prune_kept_logs <root> <days> <max KB> <newest dir, never deleted>
    local root="$1" days="$2" max_kb="$3" keep old used
    keep="$(basename "$4")"  # matched by name: a path match breaks on // or [ ] in it
    find "${root}" -mindepth 1 -maxdepth 1 -type d -mtime "+$((days - 1))" \
        ! -name "${keep}" -exec rm -rf -- {} + 2>/dev/null || true
    # Oldest first (the names start with the UTC time), until under the cap. A copy
    # that cannot be deleted ends the pruning, never the deploy.
    while used="$(du -sk "${root}" 2>/dev/null | cut -f1)" && [ "${used:-0}" -gt "${max_kb}" ]; do
        old="$(find "${root}" -mindepth 1 -maxdepth 1 -type d ! -name "${keep}" 2>/dev/null \
            | sort | head -n 1)" || break
        [ -n "${old}" ] || break
        if ! rm -rf -- "${old}" 2>/dev/null; then
            echo "  WARNING: could not delete the old log copy ${old}" >&2
            break
        fi
    done
}
