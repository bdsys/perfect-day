#!/usr/bin/env bash
# Deploy marks on the Grafana dashboards (Andrew, 2026-12-23: "so that it's obvious when a
# deploy to prod may have caused a change"). Sourced by 40-update.sh and 50-rollback.sh.
#
#  - deploy_mark <kind> <commit> <start ms>: posts one organization annotation, from
#    <start ms> (the apps' restart) to now, tagged perfect-day and <kind>: deploy,
#    deploy-failed, rollback or rollback-failed. Its text names the commit and, for a
#    GitHub merge, the pull request's title. The dashboards draw each kind in its own
#    colour (deploy/grafana/README.md § Deploy marks).
#
# Off until /etc/perfect-day/grafana-deploy-mark.env exists (root, 600; made by
# `scripts/grafana/apply.py deploy-marker`, deploy/nuc-ops.md § B-Telemetry). It holds
# GRAFANA_URL and GRAFANA_MARK_TOKEN, a key that can only write annotations. Never fails
# a deploy: every way out returns 0. Never prints the key, and never puts it on a command
# line (other local users can read those): curl reads the header from standard input.
# Tests replace PD_DEPLOY_MARK_ENV and curl.

PD_DEPLOY_MARK_ENV="${PD_DEPLOY_MARK_ENV:-/etc/perfect-day/grafana-deploy-mark.env}"

# deploy_mark_title <commit>: "<PR title> (#N)" for a GitHub merge, else the subject.
deploy_mark_title() {
    local subject number title
    subject="$(git log -1 --format=%s "$1" 2>/dev/null)" || return 0
    if [[ "${subject}" =~ ^Merge\ pull\ request\ \#([0-9]+)\  ]]; then
        number="${BASH_REMATCH[1]}"
        title="$(git log -1 --format=%b "$1" 2>/dev/null | sed -n '/./{p;q}')"
        [ -n "${title}" ] && { printf '%s (#%s)' "${title}" "${number}"; return 0; }
    fi
    printf '%s' "${subject}"
}

deploy_mark() {
    local kind="$1" commit="$2" start="${3:-}" label url token now text title json code
    case "${kind}" in
        deploy) label="Deploy" ;;
        deploy-failed) label="Failed deploy" ;;
        rollback) label="Rollback to" ;;
        rollback-failed) label="Failed rollback to" ;;
        *) echo "  Deploy mark: unknown kind '${kind}', not sent" >&2; return 0 ;;
    esac
    if [ ! -r "${PD_DEPLOY_MARK_ENV}" ]; then
        echo "  Deploy mark: not set up (no ${PD_DEPLOY_MARK_ENV})"
        return 0
    fi
    url="$(sed -n 's/^GRAFANA_URL=//p' "${PD_DEPLOY_MARK_ENV}" | head -1)"
    token="$(sed -n 's/^GRAFANA_MARK_TOKEN=//p' "${PD_DEPLOY_MARK_ENV}" | head -1)"
    url="${url%/}"
    if [[ "${url}" != https://* ]] || [ -z "${token}" ]; then
        echo "  Deploy mark: ${PD_DEPLOY_MARK_ENV} needs an https GRAFANA_URL and a key, not sent" >&2
        return 0
    fi
    now="$(date +%s%3N)"
    [[ "${start}" =~ ^[0-9]+$ ]] && [ "${start}" -le "${now}" ] || start="${now}"
    text="${label} ${commit:0:7}"
    title="$(deploy_mark_title "${commit}")"
    [ -n "${commit}" ] && [ -n "${title}" ] && text="${text}: ${title}"
    [ -z "${commit}" ] && text="${label} (commit unknown)"
    json="$(jq -cn --argjson time "${start}" --argjson end "${now}" --arg kind "${kind}" \
        --arg text "${text}" '{time: $time, timeEnd: $end, tags: ["perfect-day", $kind], text: $text}')" ||
        { echo "  Deploy mark: could not build it, not sent" >&2; return 0; }
    code="$(printf 'Authorization: Bearer %s\n' "${token}" |
        curl -sS -o /dev/null -w '%{http_code}' --max-time 10 -H @- \
            -H 'Content-Type: application/json' -X POST -d "${json}" "${url}/api/annotations" 2>/dev/null)" ||
        { echo "  Deploy mark: not sent (Grafana did not answer)" >&2; return 0; }
    if [ "${code}" = 200 ]; then
        echo "  Deploy mark: sent (${text})"
    else
        echo "  Deploy mark: not sent (HTTP ${code})" >&2
    fi
    return 0
}
