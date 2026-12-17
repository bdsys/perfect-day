#!/usr/bin/env bash
# Tests for the production-only compose override (docker-compose.nuc.yml, tracker
# row 115) and how the NUC scripts use it: on the NUC every one of our containers logs
# to Fluent Bit and nothing else changes; dev and CI keep Docker's own log files; the
# deploy turns the override on before its first compose call, sets up the logs
# database before the app restarts, and a rollback to a release without the override
# turns it off again. Reads files only; `docker compose config` needs no daemon.
# Usage: bash scripts/nuc/tests/compose-nuc.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../../.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

DIGEST="sha256:eea52a2acac36efb36a1c19b14adce3b739ac2fe75aaa1a2cb6947a314db4caa"
SERVICES="api worker beat web admin edge postgres redis garage cloudflare-ddns"

# The NUC's view: both files, the nuc profile, the settings app.env gives. In a scratch
# copy, because compose needs the containers' env file (apps/api/.env), which a fresh
# checkout and CI don't have.
mkdir -p "${WORK}/proj/apps/api"
cp "${ROOT}"/docker-compose.yml "${ROOT}"/docker-compose.nuc.yml "${ROOT}"/docker-compose.dev.yml "${WORK}/proj/"
: > "${WORK}/proj/apps/api/.env"
cd "${WORK}/proj"
env -i PATH="${PATH}" HOME="${HOME}" LOGS_WRITER_PASSWORD=w LOGS_READER_PASSWORD=r LOGS_PRUNER_PASSWORD=p \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.nuc.yml --profile nuc \
    config --format json > "${WORK}/nuc.json"
env -i PATH="${PATH}" HOME="${HOME}" \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.dev.yml \
    config --format json > "${WORK}/dev.json"

q() { jq -r "$1" "${WORK}/nuc.json"; }
for svc in ${SERVICES}; do
    check "${svc} logs to Fluent Bit" test "$(q ".services[\"${svc}\"].logging.driver")" = fluentd
    check "${svc} sends to 127.0.0.1:24224" test "$(q ".services[\"${svc}\"].logging.options[\"fluentd-address\"]")" = 127.0.0.1:24224
    check "${svc} doesn't wait for Fluent Bit" test "$(q ".services[\"${svc}\"].logging.options[\"fluentd-async\"]")" = true
    check "${svc} tag" test "$(q ".services[\"${svc}\"].logging.options.tag")" = 'perfect-day/{{.Name}}'
done
check "logs keeps its own capped json-file" test "$(q '.services.logs.logging.driver + " " + .services.logs.logging.options["max-size"]')" = "json-file 10m"
check "logs image pinned by digest" test "$(q '.services.logs.image')" = "cr.fluentbit.io/fluent/fluent-bit:5.2.2@${DIGEST}"
check "logs listens on loopback only" test "$(q '.services.logs.ports[0] | "\(.host_ip):\(.published):\(.target)"')" = "127.0.0.1:24224:24224"
check "logs reads the journal read-only" test "$(q '[.services.logs.volumes[] | select(.source=="/var/log/journal" and .read_only==true)] | length')" = 1
check "logs reads machine-id read-only" test "$(q '[.services.logs.volumes[] | select(.source=="/etc/machine-id" and .read_only==true)] | length')" = 1
check "logs gets the writer password and nothing else" test "$(q '.services.logs.environment | keys | join(",")')" = LOGS_WRITER_PASSWORD
check "logs has no env_file" test "$(q '.services.logs.env_file // [] | length')" = 0
check "admin reads logs as pd_log_reader" test "$(q '.services.admin.environment.LOGS_DATABASE_URL')" = "postgresql://pd_log_reader:r@postgres:5432/perfectday_logs"
check "worker prunes as pd_log_pruner" test "$(q '.services.worker.environment.LOGS_PRUNE_DATABASE_URL')" = "postgresql://pd_log_pruner:p@postgres:5432/perfectday_logs"
check "admin writes the log rules file" test "$(q '.services.admin.environment.LOG_RULES_FILE')" = /var/lib/perfect-day/log-rules/rules.tsv
check "admin mounts the rules folder read-write" test "$(q '[.services.admin.volumes[] | select(.source=="log_rules" and .target=="/var/lib/perfect-day/log-rules" and (.read_only // false)==false)] | length')" = 1
check "logs reads the rules folder read-only" test "$(q '[.services.logs.volumes[] | select(.source=="log_rules" and .target=="/fluent-bit/rules" and .read_only==true)] | length')" = 1
check "the override changes nothing else in the app" test "$(q '.services.api.command | join(" ")')" = "uvicorn app.main:app --host 0.0.0.0 --port 8000"

check "dev has no fluentd" test "$(jq '[.services[] | select(.logging.driver=="fluentd")] | length' "${WORK}/dev.json")" = 0
check "dev has no logs service" test "$(jq '.services | has("logs")' "${WORK}/dev.json")" = false

# 40-update.sh: the override is on before the first compose call; the logs database is
# set up before the app services restart.
U="${ROOT}/scripts/nuc/40-update.sh"
line_of() { grep -nE "$1" "${U}" | head -1 | cut -d: -f1 || true; }
first_compose="$(line_of '^[^#]*docker compose')"
ensure_compose_file="$(line_of 'compose_files_follow_checkout')"
logs_setup="$(line_of '^[^#]*pd_logs_db_setup')"
app_restart="$(line_of '^[^#]*up -d --no-deps \$\{APP_SERVICES\}')"
check "40-update turns the override on before its first compose call" \
    test -n "${ensure_compose_file}" -a -n "${first_compose}" -a "${ensure_compose_file:-0}" -lt "${first_compose:-0}"
check "40-update sets up the logs database before the app restarts" \
    test -n "${logs_setup}" -a -n "${app_restart}" -a "${logs_setup:-0}" -lt "${app_restart:-0}"
check "40-update switches postgres, redis and garage once" grep -q "LogConfig.Type" "${U}"
check "50-rollback follows the checkout" grep -q '^[^#]*compose_files_follow_checkout' "${ROOT}/scripts/nuc/50-rollback.sh"
check "20-deploy sets up the logs database" grep -q '^[^#]*pd_logs_db_setup' "${ROOT}/scripts/nuc/20-deploy.sh"

# 50-rollback.sh must load the helper it calls (review, Critical 1): source the same
# libraries it sources, in a clean shell, and look for the function.
R="${ROOT}/scripts/nuc/50-rollback.sh"
libs="$(grep -oE '^source "\$\(dirname "\$\(readlink -f "\$0"\)"\)/lib/[a-z-]+\.sh"' "${R}" | grep -oE 'lib/[a-z-]+\.sh' || true)"
check "50-rollback loads the compose-files helper" bash -c "
    set -euo pipefail; cd '${ROOT}/scripts/nuc'
    for l in ${libs//$'\n'/ }; do source \"\$l\"; done
    declare -F compose_files_follow_checkout >/dev/null"
# 40-update.sh: Fluent Bit's image is pulled with the others, before anything stops
# (review, Important 2), and a collector that won't start warns instead of failing the
# deploy with the worker stopped.
check "40-update pulls the logs image before anything stops" grep -qE '^[^#]*pull edge garage logs' "${U}"
check "40-update doesn't fail the deploy on the logs service" grep -qE '^[^#]*up -d --no-deps "\$\{LOGS_ARGS\[@\]\}" logs \|\|' "${U}"

# compose_files_follow_checkout <env file>: on when the checkout has the override, off when not.
# shellcheck source=../lib/compose-files.sh
source "${ROOT}/scripts/nuc/lib/compose-files.sh"
export PD_ENVFILE_PY="${ROOT}/scripts/nuc/lib/envfile.py"
mkdir -p "${WORK}/new" "${WORK}/old"
touch "${WORK}/new/docker-compose.yml" "${WORK}/new/docker-compose.nuc.yml" "${WORK}/old/docker-compose.yml"
printf 'POSTGRES_DB=perfectday\n' > "${WORK}/app.env"
(cd "${WORK}/new" && compose_files_follow_checkout "${WORK}/app.env" >/dev/null)
check "a checkout with the override turns it on" grep -qx 'COMPOSE_FILE=docker-compose.yml:docker-compose.nuc.yml' "${WORK}/app.env"
(cd "${WORK}/new" && compose_files_follow_checkout "${WORK}/app.env" >/dev/null)
check "turning it on twice leaves one line" test "$(grep -c '^COMPOSE_FILE=' "${WORK}/app.env")" = 1
(cd "${WORK}/old" && compose_files_follow_checkout "${WORK}/app.env" >/dev/null)
check "a checkout without the override turns it off" bash -c "! grep -q '^COMPOSE_FILE=' '${WORK}/app.env'"
check "other settings are kept" grep -qx 'POSTGRES_DB=perfectday' "${WORK}/app.env"

if [ "${FAILS}" -gt 0 ]; then echo "compose-nuc: ${FAILS} failed"; exit 1; fi
echo "compose-nuc: all passed"
