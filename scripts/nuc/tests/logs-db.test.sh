#!/usr/bin/env bash
# Tests for the logs database (deploy/logs/setup.sql, pd_logs_db_setup in
# scripts/nuc/lib/logs-db.sh; tracker row 115): it is created once and set up again
# safely on every deploy, each role can do only its job, and Fluent Bit, with the
# production config's output and the Lua filter, writes a row as pd_log_writer.
# Uses a throwaway postgres:16-alpine container and the pinned Fluent Bit image.
# Usage: bash scripts/nuc/tests/logs-db.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../../.." && pwd)"
FB_IMAGE="cr.fluentbit.io/fluent/fluent-bit:5.2.2@sha256:eea52a2acac36efb36a1c19b14adce3b739ac2fe75aaa1a2cb6947a314db4caa"
NAME="logs-db-test-$$"
NET="logs-db-test-net-$$"
WORK="$(mktemp -d)"
cleanup() {
    docker rm -f "${NAME}" "${NAME}-fb" >/dev/null 2>&1 || true
    docker network rm "${NET}" >/dev/null 2>&1 || true
    rm -rf "${WORK}"
}
trap cleanup EXIT
fails=0
ok() { echo "  ok   $1"; }
fail() { echo "  FAIL $1"; fails=$((fails+1)); }

docker network create "${NET}" >/dev/null
docker run -d --name "${NAME}" --network "${NET}" --network-alias postgres \
    -e POSTGRES_USER=perfectday -e POSTGRES_PASSWORD=superpw -e POSTGRES_DB=perfectday \
    postgres:16-alpine >/dev/null
# Over TCP: while it sets up, the image runs a temporary server on the socket only, then
# restarts. A socket check can pass before that restart, which a busy machine makes slow.
ready=""
for _ in $(seq 1 60); do
    docker exec "${NAME}" pg_isready -h 127.0.0.1 -U perfectday -d perfectday >/dev/null 2>&1 && { ready=1; break; }
    sleep 1
done
[ -n "${ready}" ] || { echo "logs-db: postgres not ready after 60 tries"; docker logs "${NAME}" 2>&1 | tail -5; exit 1; }

# The env file the deploy reads, and psql run inside the test container as the superuser.
cat > "${WORK}/app.env" <<'ENV'
LOGS_WRITER_PASSWORD=writerpw
LOGS_READER_PASSWORD=readerpw
LOGS_PRUNER_PASSWORD=prunerpw
ENV
export PD_LOGS_ENV_FILE="${WORK}/app.env"
export PD_LOGS_SQL="${ROOT}/deploy/logs/setup.sql"
pd_logs_psql() { docker exec -i "${NAME}" psql -U perfectday -d postgres "$@"; }
export -f pd_logs_psql 2>/dev/null || true
# shellcheck source=../lib/logs-db.sh
. "${ROOT}/scripts/nuc/lib/logs-db.sh"

as() {  # as <role> <password> <sql>: 0 if the statement succeeds
    docker exec -e PGPASSWORD="$2" "${NAME}" psql -h 127.0.0.1 -U "$1" -d perfectday_logs \
        -v ON_ERROR_STOP=1 -qAt -c "$3" >/dev/null 2>&1
}

if pd_logs_db_setup >"${WORK}/setup1" 2>&1; then ok "first setup"; else fail "first setup"; cat "${WORK}/setup1"; fi
if pd_logs_db_setup >"${WORK}/setup2" 2>&1; then ok "second setup (idempotent)"; else fail "second setup"; cat "${WORK}/setup2"; fi

as pd_log_reader readerpw "SELECT count(*) FROM log_lines" && ok "reader can select" || fail "reader can select"
as pd_log_reader readerpw "INSERT INTO log_lines VALUES ('t', now(), '{}')" && fail "reader must not insert" || ok "reader cannot insert"
as pd_log_reader readerpw "DELETE FROM log_lines" && fail "reader must not delete" || ok "reader cannot delete"
as pd_log_pruner prunerpw "DELETE FROM log_lines WHERE time < now() - interval '90 days'" && ok "pruner can delete" || fail "pruner can delete"
as pd_log_pruner prunerpw "INSERT INTO log_lines VALUES ('t', now(), '{}')" && fail "pruner must not insert" || ok "pruner cannot insert"
as pd_log_writer writerpw "DELETE FROM log_lines" && fail "writer must not delete" || ok "writer cannot delete"
as pd_log_writer writerpw "SELECT 1 FROM log_lines" && fail "writer must not read" || ok "writer cannot read"

# Row 81: the collector's read-only monitoring role (deploy/logs/monitor.sql).
printf 'PD_MONITOR_PASSWORD=monitorpw\n' >> "${WORK}/app.env"
export PD_MONITOR_SQL="${ROOT}/deploy/logs/monitor.sql"
if pd_monitor_db_setup >"${WORK}/mon1" 2>&1; then ok "monitor role setup"; else fail "monitor role setup"; cat "${WORK}/mon1"; fi
if pd_monitor_db_setup >"${WORK}/mon2" 2>&1; then ok "monitor role setup again (idempotent)"; else fail "monitor role setup again"; cat "${WORK}/mon2"; fi
docker exec "${NAME}" psql -U perfectday -d perfectday -qc "CREATE TABLE IF NOT EXISTS diary_secret (t text)" >/dev/null
mon() { docker exec -e PGPASSWORD=monitorpw "${NAME}" psql -h 127.0.0.1 -U pd_monitor -d perfectday \
    -v ON_ERROR_STOP=1 -qAt -c "$1" >/dev/null 2>&1; }
mon "SELECT count(*) FROM pg_stat_database" && ok "monitor reads the statistics views" || fail "monitor reads the statistics views"
mon "SELECT * FROM diary_secret" && fail "monitor must not read app tables" || ok "monitor cannot read app tables"
mon "SELECT count(*) FROM log_lines" && fail "monitor must not read log lines" || ok "monitor cannot read log lines"
sed -i 's/^PD_MONITOR_PASSWORD=.*/PD_MONITOR_PASSWORD=changedpw/' "${WORK}/app.env"
pd_monitor_db_setup >/dev/null 2>&1 || true
docker exec -e PGPASSWORD=changedpw "${NAME}" psql -h 127.0.0.1 -U pd_monitor -d perfectday -qAt -c "SELECT 1" >/dev/null 2>&1 \
    && ok "a changed password takes on the next deploy" || fail "a changed password takes on the next deploy"

# A role with no grants (any other account on the server) cannot connect.
docker exec "${NAME}" psql -U perfectday -d postgres -qc "CREATE ROLE stranger LOGIN PASSWORD 'strangerpw'" >/dev/null
as stranger strangerpw "SELECT 1" && fail "a role with no grant must not connect" || ok "a role with no grant cannot connect"

# Fluent Bit, with the production config's pgsql output and the Lua filter, as the writer.
python3 - "${ROOT}/deploy/fluent-bit/fluent-bit.yaml" "${WORK}/fb.yaml" <<'PY'
import sys
src, dst = sys.argv[1], sys.argv[2]
s = open(src).read()
start = s.index("  inputs:")
end = s.index("  filters:")
s = s[:start] + """  inputs:
    - name: dummy
      tag: perfect-day/api
      samples: 1
      dummy: '{"container_name":"/perfect-day-api-1","source":"stdout","log":"{\\"event\\": \\"row 115 check\\", \\"level\\": \\"error\\"}"}'
""" + s[end:]
s = s.replace("storage.path: /fluent-bit/state/buffer", "storage.path: /tmp/fb-buffer")
open(dst, "w").write(s)
PY
docker run -d --name "${NAME}-fb" --network "${NET}" -e LOGS_WRITER_PASSWORD=writerpw \
    -v "${WORK}/fb.yaml:/fluent-bit/etc/fluent-bit.yaml:ro" \
    -v "${ROOT}/deploy/fluent-bit/perfect-day.lua:/fluent-bit/etc/perfect-day.lua:ro" \
    "${FB_IMAGE}" -c /fluent-bit/etc/fluent-bit.yaml >/dev/null
row=""
for _ in $(seq 1 60); do
    row="$(docker exec "${NAME}" psql -U perfectday -d perfectday_logs -qAt -c \
        "SELECT data->>'service' || '/' || (data->>'severity') FROM log_lines" 2>/dev/null || true)"
    [ -n "${row}" ] && break
    sleep 1
done
if [ "${row}" = "api/error" ]; then ok "Fluent Bit wrote api/error as pd_log_writer"; else
    fail "Fluent Bit row: got '${row}'"; docker logs "${NAME}-fb" 2>&1 | tail -15; fi
tz="$(docker exec "${NAME}" psql -U perfectday -d perfectday_logs -qAt -c \
    "SELECT abs(extract(epoch FROM (now() AT TIME ZONE 'UTC') - max(time))) < 120 FROM log_lines" 2>/dev/null || true)"
[ "${tz}" = "t" ] && ok "row time is UTC" || fail "row time is not UTC (${tz})"

if [ "${fails}" -gt 0 ]; then echo "logs-db: ${fails} failed"; exit 1; fi
echo "logs-db: all passed"
