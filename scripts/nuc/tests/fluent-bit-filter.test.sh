#!/usr/bin/env bash
# Tests for the Fluent Bit Lua filter (deploy/fluent-bit/perfect-day.lua, tracker row 115):
# every kept line gets a service and one severity read from the line itself, and lines
# that aren't Perfect Day's are dropped before anything is stored. Runs the pinned
# Fluent Bit image over one sample record per case and reads its stdout.
# run-alone: waits fixed seconds for Fluent Bit to print its records.
# Usage: bash scripts/nuc/tests/fluent-bit-filter.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/../../.." && pwd)"
IMAGE="cr.fluentbit.io/fluent/fluent-bit:5.2.2@sha256:eea52a2acac36efb36a1c19b14adce3b739ac2fe75aaa1a2cb6947a314db4caa"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT
fails=0

# id | record (JSON) | expected service | expected severity ("drop" = dropped)
cat > "${WORK}/cases" <<'CASES'
celery_json_info|{"container_name":"/perfect-day-worker-1","source":"stdout","log":"[2026-12-16 22:28:28,898: WARNING/ForkPoolWorker-1] {\"count\": 1, \"event\": \"dispatch_due_scans\", \"level\": \"info\"}"}|worker|info
celery_plain_error|{"container_name":"/perfect-day-worker-1","source":"stderr","log":"[2026-12-16 22:28:28,898: ERROR/MainProcess] consumer: Cannot connect to redis"}|worker|error
api_json_error|{"container_name":"/perfect-day-api-1","source":"stdout","log":"{\"event\": \"scan_failed\", \"level\": \"error\"}"}|api|error
api_json_critical|{"container_name":"/perfect-day-api-1","source":"stdout","log":"{\"event\": \"boom\", \"level\": \"critical\"}"}|api|critical
uvicorn_stderr_info|{"container_name":"/perfect-day-api-1","source":"stderr","log":"INFO:     172.18.0.5:57518 - \"GET /readyz HTTP/1.1\" 200 OK"}|api|info
uvicorn_error|{"container_name":"/perfect-day-admin-1","source":"stderr","log":"ERROR:    Exception in ASGI application"}|admin|error
traceback|{"container_name":"/perfect-day-api-1","source":"stderr","log":"Traceback (most recent call last):"}|api|error
caddy_warn|{"container_name":"/perfect-day-edge-1","source":"stderr","log":"{\"level\":\"warn\",\"ts\":1797466428.08,\"msg\":\"x\"}"}|edge|warning
caddy_fatal|{"container_name":"/perfect-day-edge-1","source":"stderr","log":"{\"level\":\"fatal\",\"msg\":\"x\"}"}|edge|critical
pg_error|{"container_name":"/perfect-day-postgres-1","source":"stderr","log":"2026-12-17 00:13:53.001 UTC [27] ERROR:  duplicate key value"}|postgres|error
pg_fatal|{"container_name":"/perfect-day-postgres-1","source":"stderr","log":"2026-12-17 00:13:53.001 UTC [27] FATAL:  password authentication failed"}|postgres|critical
pg_log|{"container_name":"/perfect-day-postgres-1","source":"stderr","log":"2026-12-17 00:13:53.001 UTC [27] LOG:  checkpoint complete"}|postgres|info
redis_warning|{"container_name":"/perfect-day-redis-1","source":"stdout","log":"1:M 17 Dec 2026 00:08:29.045 # WARNING Memory overcommit must be enabled!"}|redis|warning
redis_notice|{"container_name":"/perfect-day-redis-1","source":"stdout","log":"1:M 17 Dec 2026 00:08:29.045 * Background saving terminated with success"}|redis|info
garage_error|{"container_name":"/perfect-day-garage-1","source":"stdout","log":"\u001b[2m2026-12-17T00:19:26.714164Z\u001b[0m \u001b[31mERROR\u001b[0m \u001b[2mgarage_api\u001b[0m: request failed"}|garage|error
garage_info|{"container_name":"/perfect-day-garage-1","source":"stdout","log":"\u001b[2m2026-12-17T00:19:26.714164Z\u001b[0m \u001b[32m INFO\u001b[0m \u001b[2mgarage_net\u001b[0m: Connection closed"}|garage|info
next_ready|{"container_name":"/perfect-day-web-1","source":"stdout","log":"✓ Ready in 0ms"}|web|info
next_error|{"container_name":"/perfect-day-web-1","source":"stderr","log":" ⨯ Error: fetch failed"}|web|error
unknown_stderr|{"container_name":"/perfect-day-web-1","source":"stderr","log":"something odd happened"}|web|info
kernel_err|{"_TRANSPORT":"kernel","PRIORITY":"3","MESSAGE":"EXT4-fs error (device dm-0)"}|nuc:kernel|error
docker_warn|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"docker.service","PRIORITY":"4","MESSAGE":"failed to restart container"}|nuc:docker.service|warning
docker_info|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"docker.service","PRIORITY":"6","MESSAGE":"time=\"2026-12-17T00:53:51Z\" level=info msg=\"ignoring event\""}|drop|drop
docker_text_warning|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"docker.service","PRIORITY":"6","MESSAGE":"time=\"2026-12-17T00:53:51Z\" level=warning msg=\"sandbox not found\""}|nuc:docker.service|warning
docker_text_error|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"docker.service","PRIORITY":"6","MESSAGE":"time=\"2026-12-17T00:53:51Z\" level=error msg=\"error unmounting container\""}|nuc:docker.service|error
containerd_text_warning|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"containerd.service","PRIORITY":"6","MESSAGE":"time=\"2026-12-17T00:53:51Z\" level=warning msg=\"cleanup warnings\""}|nuc:containerd.service|warning
backup_stderr_error|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"perfect-day-backup.service","PRIORITY":"6","MESSAGE":"ERROR: the NAS did not answer"}|nuc:perfect-day-backup.service|error
backup_unit|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"perfect-day-backup.service","PRIORITY":"6","MESSAGE":"backup done"}|nuc:perfect-day-backup.service|info
backup_failed_by_systemd|{"_TRANSPORT":"journal","_SYSTEMD_UNIT":"init.scope","UNIT":"perfect-day-backup.service","PRIORITY":"4","MESSAGE":"perfect-day-backup.service: Failed with result 'exit-code'."}|nuc:perfect-day-backup.service|warning
crowdsec_match|{"container_name":"/perfect-day-crowdsec-1","source":"stdout","log":"{\"pd\":\"firewall\",\"ip\":\"203.0.113.7\",\"path\":\"[\\\"/.env\\\"]\"}"}|crowdsec|info
crowdsec_warning|{"container_name":"/perfect-day-crowdsec-1","source":"stderr","log":"time=\"2026-12-31T18:37:37Z\" level=warning msg=\"SIGHUP received, reloading\""}|crowdsec|warning
crowdsec_fatal|{"container_name":"/perfect-day-crowdsec-1","source":"stderr","log":"time=\"2026-12-31T18:35:14Z\" level=fatal msg=\"api server init\""}|crowdsec|critical
crowdsec_visitor_bad_json|{"container_name":"/perfect-day-crowdsec-1","source":"stderr","log":"time=\"2026-12-31T17:19:41Z\" level=error msg=\"Failed to process request body\" band=inband error=\"invalid JSON\" module=acquisition.appsec"}|crowdsec|info
crowdsec_own_requests|{"container_name":"/perfect-day-crowdsec-1","source":"stderr","log":"time=\"2026-12-31T18:36:14Z\" level=info msg=\"127.0.0.1 - [Thu, 31 Dec 2026 18:36:14 UTC] \\\"HEAD /v1/decisions/stream HTTP/1.1 200\\\"\" module=lapi"}|drop|drop
other_unit|{"_TRANSPORT":"stdout","_SYSTEMD_UNIT":"tailscaled.service","PRIORITY":"3","MESSAGE":"tailscale secret stuff"}|drop|drop
other_container|{"container_name":"/someone-else-1","source":"stdout","log":"{\"level\": \"error\"}"}|drop|drop
rule_ufw_dropped|{"_TRANSPORT":"kernel","PRIORITY":"4","MESSAGE":"[UFW BLOCK] IN=eno1 SRC=192.168.1.5"}|drop|drop
rule_matches_service_and_severity|{"container_name":"/perfect-day-api-1","source":"stderr","log":"INFO:     Drop-Me please"}|drop|drop
rule_other_service_kept|{"container_name":"/perfect-day-worker-1","source":"stderr","log":"drop-me in the worker"}|worker|info
rule_other_severity_kept|{"container_name":"/perfect-day-api-1","source":"stdout","log":"{\"event\": \"drop-me\", \"level\": \"error\"}"}|api|error
rule_too_short_ignored|{"container_name":"/perfect-day-web-1","source":"stdout","log":"x marks the spot"}|web|info
rule_percent_literal|{"container_name":"/perfect-day-web-1","source":"stdout","log":"at 100%.done now"}|drop|drop
rule_percent_not_a_pattern|{"container_name":"/perfect-day-web-1","source":"stdout","log":"at 100x done now"}|web|info
CASES

# The rules file the admin panel writes (row 117): service, severities, text (lowered).
# A line without two tabs, and text under 3 characters, are ignored.
mkdir -p "${WORK}/rules"
printf '# Perfect Day log rules: service, severities, text (row 117)\nnuc:kernel\t\t[ufw \napi\tinfo\tdrop-me\n\t\t100%%.done\ngarbage line without tabs\n\t\tx\n' > "${WORK}/rules/rules.tsv"

[ -f "${ROOT}/deploy/fluent-bit/perfect-day.lua" ] || { echo "fluent-bit-filter: deploy/fluent-bit/perfect-day.lua missing"; exit 1; }

# One dummy input per case, tagged with its id; stdout prints "[n] <tag>: [..., {record}]".
{
    echo "service:"
    echo "  flush: 1"
    echo "  log_level: warn"
    echo "pipeline:"
    echo "  inputs:"
    while IFS='|' read -r id record _ _; do
        printf '    - name: dummy\n      tag: case.%s\n      samples: 1\n      dummy: %s\n' \
            "${id}" "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "${record}")"
    done < "${WORK}/cases"
    echo "  filters:"
    echo "    - name: lua"
    echo "      match: '*'"
    echo "      script: /fb/perfect-day.lua"
    echo "      call: pd_filter"
    echo "  outputs:"
    echo "    - name: stdout"
    echo "      match: '*'"
    echo "      format: json_lines"
    echo "      json_date_key: false"
} > "${WORK}/test.yaml"

# json_lines drops the tag, so a second, tag-printing output names each line's case.
python3 - "${WORK}/test.yaml" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read().replace("      format: json_lines\n      json_date_key: false\n", "")
open(p, "w").write(s)
PY

# Fetched before anything is timed: on a machine without it, the download ate the wait below
# and every case had "no output" (CI, 2026-12-23).
docker image inspect "${IMAGE}" >/dev/null 2>&1 || docker pull -q "${IMAGE}" >/dev/null || true
NAME="fb-filter-test-$$"
timeout 60 docker run --rm --name "${NAME}" \
    -v "${ROOT}/deploy/fluent-bit/perfect-day.lua:/fb/perfect-day.lua:ro" \
    -v "${WORK}/test.yaml:/fb/test.yaml:ro" \
    -v "${WORK}/rules:/fluent-bit/rules:ro" \
    "${IMAGE}" -c /fb/test.yaml > "${WORK}/out" 2>&1 &
pid=$!
sleep 8
docker kill "${NAME}" >/dev/null 2>&1 || true
wait "${pid}" 2>/dev/null || true

while IFS='|' read -r id _ service severity; do
    line="$(grep -F "] case.${id}:" "${WORK}/out" || true)"
    if [ "${severity}" = drop ]; then
        if [ -n "${line}" ]; then echo "  FAIL ${id}: expected dropped, got ${line}"; fails=$((fails+1)); else echo "  ok   ${id} dropped"; fi
        continue
    fi
    if [ -z "${line}" ]; then echo "  FAIL ${id}: no output"; fails=$((fails+1)); continue; fi
    if grep -qF "\"service\"=>\"${service}\"" <<<"${line}" && grep -qF "\"severity\"=>\"${severity}\"" <<<"${line}"; then
        echo "  ok   ${id} ${service}/${severity}"
    else
        echo "  FAIL ${id}: expected ${service}/${severity}, got ${line}"; fails=$((fails+1))
    fi
done < "${WORK}/cases"

if [ "${fails}" -gt 0 ]; then
    echo "fluent-bit-filter: ${fails} failed"; sed -n 1,20p "${WORK}/out"; exit 1
fi
echo "fluent-bit-filter: all passed"

# One dummy record through the filter, with the rules folder given as $2 ("" = none);
# extra docker run arguments after it. Prints Fluent Bit's stdout.
run_one() {
    local record="$1" rules="$2"; shift 2
    local yaml="${WORK}/one.yaml" name="fb-filter-one-$$-${RANDOM}"
    printf 'service:\n  flush: 1\n  log_level: warn\npipeline:\n  inputs:\n    - name: dummy\n      tag: one\n      samples: 0\n      rate: 2\n      dummy: %s\n  filters:\n    - name: lua\n      match: "*"\n      script: /fb/perfect-day.lua\n      call: pd_filter\n  outputs:\n    - name: stdout\n      match: "*"\n' \
        "$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "${record}")" > "${yaml}"
    local mounts=(-v "${ROOT}/deploy/fluent-bit/perfect-day.lua:/fb/perfect-day.lua:ro" -v "${yaml}:/fb/one.yaml:ro")
    [ -n "${rules}" ] && mounts+=(-v "${rules}:/fluent-bit/rules")
    docker run -d --name "${name}" "${mounts[@]}" "$@" "${IMAGE}" -c /fb/one.yaml >/dev/null
    echo "${name}"
}
UFW='{"_TRANSPORT":"kernel","PRIORITY":"4","MESSAGE":"[UFW BLOCK] IN=eno1"}'

# No rules file: nothing is dropped by rules.
name="$(run_one "${UFW}" "")"
sleep 4; out="$(docker logs "${name}" 2>&1)"; docker rm -f "${name}" >/dev/null
if grep -qF '"service"=>"nuc:kernel"' <<<"${out}"; then echo "  ok   no rules file drops nothing"; else echo "  FAIL no rules file: kernel line missing"; echo "${out}" | tail -5; exit 1; fi

# A rule added while running takes effect at the next reread (every PD_LOG_RULES_EVERY s).
mkdir -p "${WORK}/live"; chmod 777 "${WORK}/live"
printf '# Perfect Day log rules\n' > "${WORK}/live/rules.tsv"
name="$(run_one "${UFW}" "${WORK}/live" -e PD_LOG_RULES_EVERY=1)"
sleep 4
before="$(docker logs "${name}" 2>&1 | grep -c 'nuc:kernel' || true)"
printf '# Perfect Day log rules\nnuc:kernel\t\t[ufw \n' > "${WORK}/live/rules.tsv.tmp"
mv "${WORK}/live/rules.tsv.tmp" "${WORK}/live/rules.tsv"
sleep 4
settled="$(docker logs "${name}" 2>&1 | grep -c 'nuc:kernel' || true)"
sleep 4
after="$(docker logs "${name}" 2>&1 | grep -c 'nuc:kernel' || true)"
docker rm -f "${name}" >/dev/null
if [ "${before}" -gt 0 ] && [ "${after}" -eq "${settled}" ]; then
    echo "  ok   a rule added later drops lines after the reread (${before} kept before, none after)"
else
    echo "  FAIL live reread: before=${before} settled=${settled} after=${after}"; exit 1
fi

# The production config itself must load (syntax, plugin names, options).
if docker run --rm -e LOGS_WRITER_PASSWORD=x \
    -v "${ROOT}/deploy/fluent-bit/fluent-bit.yaml:/fluent-bit/etc/fluent-bit.yaml:ro" \
    -v "${ROOT}/deploy/fluent-bit/perfect-day.lua:/fluent-bit/etc/perfect-day.lua:ro" \
    "${IMAGE}" -c /fluent-bit/etc/fluent-bit.yaml --dry-run > "${WORK}/dry" 2>&1; then
    echo "  ok   production config loads"
else
    echo "  FAIL production config does not load"; cat "${WORK}/dry"; exit 1
fi
