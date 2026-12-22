#!/usr/bin/env bash
# pd_logs_db_setup: create or update the logs database, its three roles and its table
# (deploy/logs/setup.sql; tracker row 115). Safe to run on every deploy. Needs the
# postgres service running and LOGS_WRITER_PASSWORD, LOGS_READER_PASSWORD and
# LOGS_PRUNER_PASSWORD in the env file (40-update.sh adds them).
#
# The passwords reach psql on its standard input, never on a command line.
# Tests replace pd_logs_psql, PD_LOGS_ENV_FILE and PD_LOGS_SQL.

PD_LOGS_ENV_FILE="${PD_LOGS_ENV_FILE:-/etc/perfect-day/app.env}"
PD_LOGS_SQL="${PD_LOGS_SQL:-${PD_DEPLOY_DIR:-/opt/perfect-day}/deploy/logs/setup.sql}"

if ! declare -F pd_logs_psql >/dev/null; then
    pd_logs_psql() {
        (cd "${PD_DEPLOY_DIR:-/opt/perfect-day}" &&
            docker compose --profile nuc exec -T postgres \
                sh -c 'psql -U "$POSTGRES_USER" -d postgres "$@"' sh "$@")
    }
fi

_pd_logs_setting() {
    grep -E "^$1=" "${PD_LOGS_ENV_FILE}" | tail -1 | cut -d= -f2-
}

pd_logs_db_setup() {
    local writer reader pruner
    writer="$(_pd_logs_setting LOGS_WRITER_PASSWORD)"
    reader="$(_pd_logs_setting LOGS_READER_PASSWORD)"
    pruner="$(_pd_logs_setting LOGS_PRUNER_PASSWORD)"
    if [ -z "${writer}" ] || [ -z "${reader}" ] || [ -z "${pruner}" ]; then
        echo "pd_logs_db_setup: LOGS_*_PASSWORD missing from ${PD_LOGS_ENV_FILE}" >&2
        return 1
    fi
    {
        printf '\\set writer_pw %s\n\\set reader_pw %s\n\\set pruner_pw %s\n' \
            "${writer}" "${reader}" "${pruner}"
        cat "${PD_LOGS_SQL}"
    } | pd_logs_psql -v ON_ERROR_STOP=1 -q
}

# pd_monitor_db_setup: create or update the performance collector's read-only role,
# pd_monitor (deploy/logs/monitor.sql; tracker row 81), with PD_MONITOR_PASSWORD from the
# env file (40-update.sh adds it). Safe to run on every deploy; the password reaches psql
# on its standard input, never on a command line. Tests replace PD_MONITOR_SQL.
PD_MONITOR_SQL="${PD_MONITOR_SQL:-${PD_DEPLOY_DIR:-/opt/perfect-day}/deploy/logs/monitor.sql}"

pd_monitor_db_setup() {
    local monitor
    monitor="$(_pd_logs_setting PD_MONITOR_PASSWORD)"
    if [ -z "${monitor}" ]; then
        echo "pd_monitor_db_setup: PD_MONITOR_PASSWORD missing from ${PD_LOGS_ENV_FILE}" >&2
        return 1
    fi
    if [ ! -f "${PD_MONITOR_SQL}" ]; then
        echo "pd_monitor_db_setup: ${PD_MONITOR_SQL} not found" >&2
        return 1
    fi
    {
        printf '\\set monitor_pw %s\n' "${monitor}"
        cat "${PD_MONITOR_SQL}"
    } | pd_logs_psql -v ON_ERROR_STOP=1 -q
}
