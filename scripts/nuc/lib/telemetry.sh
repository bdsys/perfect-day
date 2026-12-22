#!/usr/bin/env bash
# The performance collector (tracker row 81): the `telemetry` service in
# docker-compose.nuc.yml, profile `telemetry`. It runs only while Grafana Cloud is set up,
# that is while /etc/perfect-day/grafana.env exists (15-update-config.sh --grafana-cloud)
# and the checked-out release defines the service. Sourced by 40-update.sh, 50-rollback.sh
# and 15-update-config.sh; run from the deploy directory. Prints setting names, never values.
#
#  - telemetry_env_update <env file>: app.env follows that switch. On: the apps send to
#    the collector (OTEL_EXPORTER_OTLP_ENDPOINT), the admin panel's card reads it
#    (ADMIN_TELEMETRY_URL) and `telemetry` is in COMPOSE_PROFILES. Off: all three go.
#  - telemetry_apply [compose up options]: on, the collector's read-only database role,
#    then the collector; off, the collector is stopped and removed.
#
# How it starts after a reboot. Every compose call in these scripts, and the boot unit
# (perfect-day.service: `docker compose --profile nuc up -d`), names its profile, and an
# explicit --profile replaces COMPOSE_PROFILES: they never load the collector. The boot
# unit couldn't anyway: it runs as perfectday, who can't read root's grafana.env. Docker
# brings the collector back itself (restart: unless-stopped), and the unit's
# `--profile nuc down` at shutdown leaves it alone. COMPOSE_PROFILES serves plain
# `sudo docker compose …` calls: `ps`, `logs` and `down` then include the collector.
# Tests replace PD_GRAFANA_ENV, PD_CRASH_DIR and docker.

PD_ENVFILE_PY="${PD_ENVFILE_PY:-$(dirname "${BASH_SOURCE[0]}")/envfile.py}"
PD_GRAFANA_ENV="${PD_GRAFANA_ENV:-/etc/perfect-day/grafana.env}"
# The collector hides kdump's dumps behind a tmpfs mounted over this folder; Docker can't
# mount over a folder that isn't there.
PD_CRASH_DIR="${PD_CRASH_DIR:-/var/crash}"
PD_COMPOSE_PROJECT="${PD_COMPOSE_PROJECT:-perfect-day}"   # the deploy directory's name
PD_TELEMETRY_OTLP_URL="http://telemetry:4318"
PD_TELEMETRY_ADMIN_URL="http://telemetry:12345"
# compose_defined_services, which 50-rollback.sh also uses.
if ! declare -F compose_defined_services >/dev/null; then
    # shellcheck source=backup.sh
    source "$(dirname "${BASH_SOURCE[0]}")/backup.sh"
fi

# telemetry_wanted: 0 when Grafana Cloud is set up and this checkout defines the collector.
telemetry_wanted() {
    [ -f "${PD_GRAFANA_ENV}" ] && [ -f docker-compose.nuc.yml ] &&
        [ -n "$(compose_defined_services docker-compose.nuc.yml telemetry)" ]
}

# _telemetry_set <env file> <KEY> <value>: set only when different, so a deploy that
# changes nothing leaves app.env (and its copies) alone.
_telemetry_set() {
    local current
    if current="$(python3 "${PD_ENVFILE_PY}" get "$1" "$2" 2>/dev/null)" && [ "${current}" = "$3" ]; then
        echo "$2 kept"
        return 0
    fi
    python3 "${PD_ENVFILE_PY}" set "$1" "$2" "$3"
}

# _telemetry_unset <env file> <KEY>: remove only when present; quiet when already gone,
# so a deploy with telemetry off says nothing about it.
_telemetry_unset() {
    local rc=0
    python3 "${PD_ENVFILE_PY}" get "$1" "$2" >/dev/null 2>&1 || rc=$?
    [ "${rc}" -eq 3 ] && return 0
    python3 "${PD_ENVFILE_PY}" unset "$1" "$2"
}

# _telemetry_profiles <env file> on|off: add `telemetry` to COMPOSE_PROFILES or take it
# out, keeping any other profile; the line goes when nothing is left.
_telemetry_profiles() {
    local env_file="$1" want="$2" current="" p out=""
    local -a parts=()
    current="$(python3 "${PD_ENVFILE_PY}" get "${env_file}" COMPOSE_PROFILES 2>/dev/null || true)"
    IFS=',' read -r -a parts <<<"${current}"
    for p in "${parts[@]}"; do
        p="${p//[[:space:]]/}"
        [ -n "${p}" ] && [ "${p}" != telemetry ] && out="${out:+${out},}${p}"
    done
    [ "${want}" = on ] && out="${out:+${out},}telemetry"
    if [ -n "${out}" ]; then
        _telemetry_set "${env_file}" COMPOSE_PROFILES "${out}"
    else
        _telemetry_unset "${env_file}" COMPOSE_PROFILES
    fi
}

telemetry_env_update() {
    local env_file="$1"
    if telemetry_wanted; then
        _telemetry_set "${env_file}" OTEL_EXPORTER_OTLP_ENDPOINT "${PD_TELEMETRY_OTLP_URL}" || return
        _telemetry_set "${env_file}" ADMIN_TELEMETRY_URL "${PD_TELEMETRY_ADMIN_URL}" || return
        _telemetry_profiles "${env_file}" on || return
        echo "  Telemetry on: Grafana Cloud is set up (${PD_GRAFANA_ENV})"
    else
        _telemetry_unset "${env_file}" OTEL_EXPORTER_OTLP_ENDPOINT || return
        _telemetry_unset "${env_file}" ADMIN_TELEMETRY_URL || return
        _telemetry_profiles "${env_file}" off || return
        if [ -f "${PD_GRAFANA_ENV}" ]; then
            echo "  Telemetry off: this release has no collector"
        else
            echo "  Telemetry off: Grafana Cloud is not set up (15-update-config.sh --grafana-cloud)"
        fi
    fi
}

# telemetry_collector_remove: stop and remove Perfect Day's collector, if there is one.
# By its compose labels, not through compose: a release without the service (a rollback)
# can't name it. Never touches another project's containers.
telemetry_collector_remove() {
    local ids
    ids="$(docker ps -aq --filter "label=com.docker.compose.project=${PD_COMPOSE_PROJECT}" \
        --filter label=com.docker.compose.service=telemetry)" || return
    [ -n "${ids}" ] || return 0
    # shellcheck disable=SC2086
    docker rm -f ${ids} >/dev/null || return
    echo "  Telemetry collector stopped and removed"
}

# telemetry_apply [compose up options, e.g. --force-recreate]: on, the read-only database
# role (logs-db.sh's pd_monitor_db_setup; a failure costs only the PostgreSQL numbers),
# then the collector; off, remove it. Fails only when the collector won't start or
# won't go; callers warn rather than fail a deploy.
telemetry_apply() {
    if ! telemetry_wanted; then
        telemetry_collector_remove
        return
    fi
    mkdir -p "${PD_CRASH_DIR}" || return
    if ! pd_monitor_db_setup; then
        echo "  WARNING: the collector's database role (pd_monitor) was not set up; it" >&2
        echo "  starts without the PostgreSQL numbers. Check: docker compose --profile nuc logs --tail=50 postgres" >&2
    fi
    docker compose --profile telemetry up -d --no-deps "$@" telemetry
}
