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
SERVICES="api worker beat web admin edge crowdsec postgres redis garage cloudflare-ddns"

# The NUC's view: both files, the nuc profile, the settings app.env gives. In a scratch
# copy, because compose needs the containers' env file (apps/api/.env), which a fresh
# checkout and CI don't have.
mkdir -p "${WORK}/proj/apps/api"
cp "${ROOT}"/docker-compose.yml "${ROOT}"/docker-compose.nuc.yml "${ROOT}"/docker-compose.dev.yml "${WORK}/proj/"
: > "${WORK}/proj/apps/api/.env"
cd "${WORK}/proj"
NUC_ENV=(LOGS_WRITER_PASSWORD=w LOGS_READER_PASSWORD=r LOGS_PRUNER_PASSWORD=p PD_MONITOR_PASSWORD=m CROWDSEC_BOUNCER_KEY=cskey
    ENV=production BUILD_SHA=abc1234 OTEL_EXPORTER_OTLP_ENDPOINT=http://telemetry:4318
    GRAFANA_OTLP_TOKEN=leaked-token)
env -i PATH="${PATH}" HOME="${HOME}" "${NUC_ENV[@]}" \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.nuc.yml --profile nuc \
    config --format json > "${WORK}/nuc.json"
# The NUC once Grafana is set up (row 81): the telemetry profile on too. Compose reads the
# service's env_file, root's /etc/perfect-day/grafana.env, so this copy points it at a
# stand-in; the path itself is checked unresolved.
env -i PATH="${PATH}" HOME="${HOME}" "${NUC_ENV[@]}" \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.nuc.yml \
    --profile nuc --profile telemetry config --no-interpolate --format json > "${WORK}/tel-raw.json" 2>&1 || true
printf 'GRAFANA_OTLP_ENDPOINT=https://otlp.example\nGRAFANA_INSTANCE_ID=1\nGRAFANA_OTLP_TOKEN=grafana-token\n' > "${WORK}/grafana.env"
sed "s|/etc/perfect-day/grafana.env|${WORK}/grafana.env|" docker-compose.nuc.yml > docker-compose.tel.yml
env -i PATH="${PATH}" HOME="${HOME}" "${NUC_ENV[@]}" \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.tel.yml \
    --profile nuc --profile telemetry config --format json > "${WORK}/tel.json" 2>&1 || true
env -i PATH="${PATH}" HOME="${HOME}" \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.dev.yml \
    config --format json > "${WORK}/dev.json"
# Before 40-update.sh has added the monitor password (and with Grafana not set up), every
# compose command on the NUC must still work: the boot unit, a rollback, admin.sh.
NO_MONITOR_ENV=()
for kv in "${NUC_ENV[@]}"; do [[ "${kv}" == PD_MONITOR_PASSWORD=* ]] || NO_MONITOR_ENV+=("${kv}"); done
no_monitor_ok=no
if env -i PATH="${PATH}" HOME="${HOME}" "${NO_MONITOR_ENV[@]}" \
    docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.nuc.yml --profile nuc \
    config --format json > /dev/null 2> "${WORK}/no-monitor.err"; then no_monitor_ok=yes; fi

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

# Row 81: the telemetry collector. NUC only, its own profile, no published port, a memory
# limit, the Grafana key from its own root-only file and nowhere else.
t() { jq -r "$1" "${WORK}/tel.json" 2>/dev/null || echo "(no config: $(head -c 300 "${WORK}/tel.json"))"; }
traw() { jq -r "$1" "${WORK}/tel-raw.json" 2>/dev/null || echo "(no config)"; }
check "telemetry is not in the base or dev compose files" \
    bash -c "! grep -qE '^  telemetry:' '${ROOT}/docker-compose.yml' '${ROOT}/docker-compose.dev.yml'"
check "dev has no telemetry service" test "$(jq '.services | has("telemetry")' "${WORK}/dev.json")" = false
check "telemetry is not started by the nuc profile alone" test "$(q '.services | has("telemetry")')" = false
check "telemetry runs only in its own profile" test "$(t '.services.telemetry.profiles | join(",")')" = telemetry
check "telemetry image is grafana/alloy pinned by digest" \
    grep -qE '^grafana/alloy:v[0-9]+\.[0-9]+\.[0-9]+@sha256:[0-9a-f]{64}$' <<<"$(t '.services.telemetry.image')"
check "telemetry publishes no ports" test "$(t '.services.telemetry.ports // [] | length')" = 0
check "telemetry has a 256 MB memory limit" test "$(t '.services.telemetry.mem_limit')" = 268435456
check "telemetry's Go heap is capped below it" test "$(t '.services.telemetry.environment.GOMEMLIMIT')" = 200MiB
check "telemetry reads /etc/perfect-day/grafana.env and no other env file" \
    test "$(traw '[.services.telemetry.env_file[].path] | join(",")')" = /etc/perfect-day/grafana.env
check "telemetry gets the Grafana key from that file" test "$(t '.services.telemetry.environment.GRAFANA_OTLP_TOKEN')" = grafana-token
check "telemetry gets the monitor password" test "$(t '.services.telemetry.environment.PD_MONITOR_PASSWORD')" = m
check "telemetry gets nothing else from app.env" \
    test "$(t '.services.telemetry.environment | keys | join(",")')" = "GOMEMLIMIT,GRAFANA_INSTANCE_ID,GRAFANA_OTLP_ENDPOINT,GRAFANA_OTLP_TOKEN,PD_MONITOR_PASSWORD,POSTGRES_DB"
check "telemetry logs to Fluent Bit" test "$(t '.services.telemetry.logging.driver')" = fluentd
check "telemetry mounts its config read-only" \
    test "$(t '[.services.telemetry.volumes[] | select(.target=="/etc/alloy/config.alloy" and .read_only==true)] | length')" = 1
for m in /proc:/host/proc /sys:/host/sys /:/host/root; do
    check "telemetry mounts ${m%%:*} read-only at ${m#*:}" \
        test "$(t "[.services.telemetry.volumes[] | select(.source==\"${m%%:*}\" and .target==\"${m#*:}\" and .read_only==true)] | length")" = 1
done
check "telemetry never gets the Docker socket" \
    test "$(t '[.services.telemetry.volumes[] | select(.source | test("docker.sock"))] | length')" = 0
check "no other service gets a Grafana setting" \
    test "$(t '[.services | to_entries[] | select(.key != "telemetry") | .value.environment // {} | keys[] | select(startswith("GRAFANA_"))] | length')" = 0
check "no other service gets the Grafana key's value" \
    test "$(t '[.services | to_entries[] | select(.key != "telemetry") | .value.environment // {} | .[] | select(. == "grafana-token")] | length')" = 0
# A GRAFANA_OTLP_TOKEN in app.env (compose's .env) must not reach any service, under any name.
for f in nuc tel; do
    check "no service's environment carries app.env's GRAFANA_OTLP_TOKEN (${f})" \
        test "$(jq -r '[.services[] | .environment // {} | .[] | strings | select(contains("leaked-token"))] | length' "${WORK}/${f}.json" 2>/dev/null || echo error)" = 0
done
check "compose works without PD_MONITOR_PASSWORD while telemetry is off" test "${no_monitor_ok}" = yes
# The collector is unprivileged: it reads the host's /proc, /sys and / for its numbers,
# never app.env, the database files or the root-only dumps.
check "telemetry runs as the image's alloy user" test "$(t '.services.telemetry.user')" = 473:473
check "telemetry drops every capability" test "$(t '.services.telemetry.cap_drop | join(",")')" = ALL
check "telemetry adds no capability" test "$(t '.services.telemetry.cap_add // [] | length')" = 0
check "telemetry can't gain privileges" test "$(t '.services.telemetry.security_opt | join(",")')" = no-new-privileges:true
check "telemetry's own filesystem is read-only" test "$(t '.services.telemetry.read_only')" = true
check "telemetry keeps its state in memory" \
    grep -qE '^/var/lib/alloy/data:.*uid=473' <<<"$(t '.services.telemetry.tmpfs[]')"
check "telemetry can't read kdump's world-readable crash dumps" \
    grep -qE '^/host/root/var/crash(:|$)' <<<"$(t '.services.telemetry.tmpfs[]')"
check "telemetry is not privileged" test "$(t '.services.telemetry.privileged // false')" = false
check "telemetry shares no host namespace" \
    test "$(t '[.services.telemetry.pid, .services.telemetry.network_mode, .services.telemetry.ipc] | map(select(. == "host")) | length')" = 0
check "edge still publishes only 80 and 8081" \
    test "$(t '[.services.edge.ports[] | "\(.published):\(.target)"] | sort | join(",")')" = "8081:8081,80:80"
for svc in api worker beat; do
    check "${svc} is built with the deployed commit" test "$(q ".services[\"${svc}\"].build.args.BUILD_SHA")" = abc1234
    check "${svc} keeps the commit baked into its image" test "$(q ".services[\"${svc}\"].environment | has(\"PD_BUILD_SHA\")")" = false
done
check "web keeps the commit baked into its image" test "$(q '.services.web.environment | has("PD_BUILD_SHA")')" = false
check "web reports the API's deploy environment" test "$(q '.services.web.environment.OTEL_DEPLOYMENT_ENVIRONMENT')" = production
check "web sends to the collector when app.env names it" \
    test "$(q '.services.web.environment.OTEL_EXPORTER_OTLP_ENDPOINT')" = http://telemetry:4318
check "dev web never sends" test "$(jq -r '.services.web.environment.OTEL_EXPORTER_OTLP_ENDPOINT // ""' "${WORK}/dev.json")" = ""
check "telemetry sends Grafana Labs no usage report" \
    test "$(t '[.services.telemetry.command[] | select(. == "--disable-reporting")] | length')" = 1
check "telemetry serves no support bundle" \
    test "$(t '[.services.telemetry.command[] | select(. == "--server.http.disable-support-bundle")] | length')" = 1
check "telemetry serves no pprof" \
    test "$(t '[.services.telemetry.command[] | select(. == "--server.http.enable-pprof=false")] | length')" = 1
# What it scrapes: Caddy's metrics-only site (never per host; Caddy has no path label) and
# Garage's admin API, both on the compose network only.
CADDY="${ROOT}/deploy/caddy/Caddyfile.tmpl"
check "Caddy serves its metrics on :9180" grep -qE '^:9180 \{$' "${CADDY}"
check "Caddy's metrics are never per host" bash -c "! grep -q per_host '${CADDY}'"
check "the collector scrapes edge:9180 and garage:3903" \
    bash -c "grep -qF '\"edge:9180\"' '${ROOT}/deploy/telemetry/config.alloy' && grep -qF '\"garage:3903\"' '${ROOT}/deploy/telemetry/config.alloy'"
check "Garage's metrics need no token on the internal admin port" \
    grep -qx 'metrics_require_token = false' "${ROOT}/deploy/garage/garage.toml"

# Row 161: CrowdSec, the web firewall Caddy asks. NUC only, no published port, capped memory,
# nothing shared with its makers, its alerts (which hold the words that matched) in memory.
check "crowdsec image is pinned by version and digest" \
    grep -qE '^crowdsecurity/crowdsec:v[0-9]+\.[0-9]+\.[0-9]+@sha256:[0-9a-f]{64}$' <<<"$(q '.services.crowdsec.image')"
check "crowdsec publishes no ports" test "$(q '.services.crowdsec.ports // [] | length')" = 0
check "crowdsec has a 512 MB memory limit" test "$(q '.services.crowdsec.mem_limit')" = 536870912
check "crowdsec shares nothing with its makers" test "$(q '.services.crowdsec.environment.DISABLE_ONLINE_API')" = true
check "crowdsec has no env_file" test "$(q '.services.crowdsec.env_file // [] | length')" = 0
check "crowdsec gets no other setting from app.env" \
    test "$(q '.services.crowdsec.environment | keys | join(",")')" = "BOUNCER_KEY_edge,COLLECTIONS,DISABLE_ONLINE_API"
check "crowdsec keeps its alerts in memory" \
    grep -qE '^/run/crowdsec:.*mode=0700' <<<"$(q '.services.crowdsec.tmpfs[]')"
for f in acquis.yaml:/etc/crowdsec/acquis.d/appsec.yaml appsec-watch.yaml:/etc/crowdsec/appsec-configs/perfect-day-watch.yaml \
    config.yaml.local:/etc/crowdsec/config.yaml.local profiles.yaml:/etc/crowdsec/profiles.yaml \
    firewall-log.yaml:/etc/crowdsec/notifications/file.yaml \
    perfect-day-before.conf:/var/lib/crowdsec/data/crs-plugins/perfect-day/perfect-day-before.conf; do
    check "crowdsec mounts ${f%%:*} read-only" test "$(q "[.services.crowdsec.volumes[] | select((.source | endswith(\"/deploy/crowdsec/${f%%:*}\")) and .target==\"${f#*:}\" and .read_only==true)] | length")" = 1
    check "  ...and it exists" test -f "${ROOT}/deploy/crowdsec/${f%%:*}"
done
check "crowdsec only watches: the answer is always allow" \
    bash -c "grep -qx 'default_remediation: allow' '${ROOT}/deploy/crowdsec/appsec-watch.yaml' && grep -qF 'SetRemediation(\"allow\")' '${ROOT}/deploy/crowdsec/appsec-watch.yaml' && grep -qx '  - perfect-day/watch' '${ROOT}/deploy/crowdsec/acquis.yaml'"
check "crowdsec makes no bans" bash -c "! grep -q '^decisions' '${ROOT}/deploy/crowdsec/profiles.yaml'"
check "the edge runs our Caddy, not a moving tag" \
    grep -qE '^ghcr\.io/bdsys/perfect-day-edge:[0-9][^:]*$' <<<"$(q '.services.edge.image')"
check "the edge and crowdsec share one key" \
    test "$(q '.services.edge.environment.CROWDSEC_BOUNCER_KEY')|$(q '.services.crowdsec.environment.BOUNCER_KEY_edge')" = "cskey|cskey"
check "the edge never waits for crowdsec" test "$(q '.services.edge.depends_on | has("crowdsec")')" = false
edge_dir() { env -i PATH="${PATH}" HOME="${HOME}" "${NUC_ENV[@]}" "$@" docker compose --env-file /dev/null \
    -f docker-compose.yml -f docker-compose.nuc.yml --profile nuc config --format json |
    jq -r '.services.edge.volumes[] | select(.target=="/etc/caddy/crowdsec") | .source | split("/") | last'; }
check "CrowdSec is asked by default" test "$(edge_dir)" = on
check "EDGE_CROWDSEC=off turns it off" test "$(edge_dir EDGE_CROWDSEC=off)" = off
check "dev has no crowdsec service" test "$(jq '.services | has("crowdsec")' "${WORK}/dev.json")" = false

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
# Row 81: the collector has its own profile, so `--profile nuc --profile dev down` leaves it
# running on the compose network. Both full stops remove it first, by its compose labels
# (a `--profile telemetry` down would need root's grafana.env to exist).
for f in 99-teardown.sh 20-deploy.sh; do
    S="${ROOT}/scripts/nuc/${f}"
    rm_line="$(grep -n '^[^#]*telemetry_collector_remove' "${S}" | head -1 | cut -d: -f1 || true)"
    down_line="$(grep -n '^[[:space:]]*docker compose --profile nuc --profile dev down' "${S}" | head -1 | cut -d: -f1 || true)"
    check "${f} removes the collector before compose down" \
        test -n "${rm_line}" -a -n "${down_line}" -a "${rm_line:-0}" -lt "${down_line:-0}"
done

# Row 161: CrowdSec's key exists before compose needs it; it starts before the edge asks it,
# never fails a deploy, and its daily rules update is on.
cs_key="$(line_of 'ensure "\$\{ENV_FILE\}" CROWDSEC_BOUNCER_KEY hex32')"
cs_up="$(line_of '^[^#]*up -d --no-deps "\$\{CROWDSEC_ARGS\[@\]\}" crowdsec \|\|')"
edge_up="$(line_of '^[^#]*up -d --no-deps --force-recreate edge')"
check "40-update makes CrowdSec's key before its first compose call" \
    test -n "${cs_key}" -a "${cs_key:-999999}" -lt "${first_compose:-0}"
check "40-update starts CrowdSec before the edge, and only warns if it can't" \
    test -n "${cs_up}" -a "${cs_up:-999999}" -lt "${edge_up:-0}"
check "40-update pulls CrowdSec's image before anything stops" grep -qE '^[^#]*pull edge garage logs crowdsec' "${U}"
check "40-update turns the daily rules update on, and only warns if it can't" \
    grep -qE '^[^#]*crowdsec-rules.sh --install \|\|' "${U}"
# Rolled back to a release without it, CrowdSec would keep running with nothing using it.
# shellcheck source=../lib/crowdsec.sh
source "${ROOT}/scripts/nuc/lib/crowdsec.sh" 2>/dev/null || true
cs_calls="${WORK}/cs-calls"; mkdir -p "${WORK}/cs-new" "${WORK}/cs-old"
cp "${ROOT}/docker-compose.nuc.yml" "${WORK}/cs-new/"; printf 'services:\n  logs:\n    image: x\n' > "${WORK}/cs-old/docker-compose.nuc.yml"
cs_rollback() { : > "${cs_calls}"; (docker() { echo "docker $*" >> "${cs_calls}"; [ "$1" != ps ] || echo abc123; }
    cd "$1" && crowdsec_follow_checkout) >/dev/null 2>&1 || true; }
cs_rollback "${WORK}/cs-old"
check "rolled back past CrowdSec: it is stopped" grep -qx 'docker stop abc123' "${cs_calls}"
check "  ...only Perfect Day's" grep -q 'label=com.docker.compose.project=perfect-day.*label=com.docker.compose.service=crowdsec' "${cs_calls}"
cs_rollback "${WORK}/cs-new"
check "rolled back to a release with it: started on that release's settings" \
    grep -qx 'docker compose --profile nuc up -d --no-deps --force-recreate crowdsec' "${cs_calls}"
check "50-rollback does so before the edge restarts" bash -c "
    a=\$(grep -n '^[^#]*crowdsec_follow_checkout' '${ROOT}/scripts/nuc/50-rollback.sh' | head -1 | cut -d: -f1)
    b=\$(grep -n '^[^#]*force-recreate edge' '${ROOT}/scripts/nuc/50-rollback.sh' | head -1 | cut -d: -f1)
    test -n \"\$a\" -a \"\${a:-999999}\" -lt \"\${b:-0}\""
# The edge image: compose names the tag GitHub publishes, built from the Dockerfile's versions.
check "the edge tag starts with the Dockerfile's Caddy version" bash -c "
    v=\$(sed -nE 's/^FROM caddy:([0-9.]+)-alpine\$/\1/p' '${ROOT}/deploy/caddy/Dockerfile')
    grep -qF \"ghcr.io/bdsys/perfect-day-edge:\${v}-\" '${ROOT}/docker-compose.nuc.yml' &&
    grep -qF \"caddy:\${v}-builder-alpine\" '${ROOT}/deploy/caddy/Dockerfile' && grep -qF \"xcaddy build v\${v} \" '${ROOT}/deploy/caddy/Dockerfile'"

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

# Row 81: the collector runs only while Grafana Cloud is set up (lib/telemetry.sh).
# An explicit --profile replaces COMPOSE_PROFILES, so the boot unit's `--profile nuc` (it
# runs as perfectday, who can't read root's grafana.env) never loads the collector;
# Docker's restart policy brings it back after a reboot. A plain `docker compose` does.
profiles_seen() { # profiles_seen <COMPOSE_PROFILES> [compose flags...]
    local p="$1"; shift
    env -i PATH="${PATH}" HOME="${HOME}" "${NUC_ENV[@]}" COMPOSE_PROFILES="${p}" \
        docker compose --env-file /dev/null -f docker-compose.yml -f docker-compose.tel.yml "$@" \
        config --services 2>/dev/null | sort | tr '\n' ' '
}
check "--profile nuc ignores COMPOSE_PROFILES=telemetry (the boot unit)" \
    bash -c '! grep -qw telemetry <<<"$1"' _ "$(profiles_seen telemetry --profile nuc)"
check "a plain compose call follows COMPOSE_PROFILES=telemetry" \
    grep -qw telemetry <<<"$(profiles_seen telemetry)"
check "the collector restarts on its own after a reboot" test "$(t '.services.telemetry.restart')" = unless-stopped

# 40-update.sh: the monitor password and the switch before the first compose call; the
# collector started or removed after the app restarts, never failing the deploy.
monitor_ensure="$(line_of 'ensure "\$\{ENV_FILE\}" PD_MONITOR_PASSWORD hex32')"
telemetry_switch="$(line_of '^[^#]*telemetry_env_update "\$\{ENV_FILE\}"')"
telemetry_apply_at="$(line_of '^[^#]*telemetry_apply')"
check "40-update ensures PD_MONITOR_PASSWORD before its first compose call" \
    test -n "${monitor_ensure}" -a "${monitor_ensure:-999999}" -lt "${first_compose:-0}"
check "40-update sets the telemetry switch before its first compose call" \
    test -n "${telemetry_switch}" -a "${telemetry_switch:-999999}" -lt "${first_compose:-0}"
check "40-update starts or removes the collector after the app restarts" \
    test -n "${telemetry_apply_at}" -a "${telemetry_apply_at:-0}" -gt "${app_restart:-999999}"
check "40-update doesn't fail the deploy on the collector" grep -qE '^[^#]*telemetry_apply .*\|\|' "${U}"
check "50-rollback follows the checkout for telemetry" \
    bash -c "grep -q '^[^#]*telemetry_env_update' '${R}' && grep -q '^[^#]*telemetry_apply' '${R}'"
check "50-rollback loads the telemetry helpers" bash -c "
    set -euo pipefail; cd '${ROOT}/scripts/nuc'
    for l in ${libs//$'\n'/ }; do source \"\$l\"; done
    declare -F telemetry_env_update telemetry_apply pd_monitor_db_setup >/dev/null"

# The helpers, with a stand-in for docker and psql.
pd_logs_psql() { echo "$*" > "${WORK}/psql.args"; cat > "${WORK}/psql.in"; return "${PSQL_RC:-0}"; }
# shellcheck source=../lib/logs-db.sh
source "${ROOT}/scripts/nuc/lib/logs-db.sh"
# shellcheck source=../lib/telemetry.sh
source "${ROOT}/scripts/nuc/lib/telemetry.sh"
DOCKER_LOG="${WORK}/docker.log"
docker() {
    echo "docker $*" >> "${DOCKER_LOG}"
    if [ "$1 $2" = "ps -aq" ]; then cat "${WORK}/collector-ids" 2>/dev/null || true; fi
    if [ "$1" = compose ]; then return "${COMPOSE_RC:-0}"; fi
}
mkdir -p "${WORK}/tel-new" "${WORK}/tel-old"
cp "${ROOT}/docker-compose.nuc.yml" "${WORK}/tel-new/"
printf 'services:\n  logs:\n    image: x\n' > "${WORK}/tel-old/docker-compose.nuc.yml"
export PD_GRAFANA_ENV="${WORK}/grafana.env" PD_CRASH_DIR="${WORK}/crash"
export PD_MONITOR_SQL="${ROOT}/deploy/logs/monitor.sql"
TE="${WORK}/tel-app.env"
printf 'POSTGRES_DB=perfectday\nPD_MONITOR_PASSWORD=monpw0123456789\n' > "${TE}"
export PD_LOGS_ENV_FILE="${TE}"
tv() { python3 "${PD_ENVFILE_PY}" get "${TE}" "$1" 2>/dev/null; }
switch() { (cd "${WORK}/$1" && telemetry_env_update "${TE}") 2>&1; }

OUT="$(switch tel-new)" || true
check "Grafana set up: the apps send to the collector" test "$(tv OTEL_EXPORTER_OTLP_ENDPOINT)" = http://telemetry:4318
check "Grafana set up: the admin card reads the collector" test "$(tv ADMIN_TELEMETRY_URL)" = http://telemetry:12345
check "Grafana set up: the telemetry profile is on" test "$(tv COMPOSE_PROFILES)" = telemetry
check "the switch prints no value" bash -c '! grep -q monpw <<<"$1"' _ "${OUT}"
n_bak="$({ ls "${TE}".bak-* 2>/dev/null || true; } | wc -l)"; sum="$(sha256sum "${TE}")"
switch tel-new >/dev/null || true
check "a second deploy changes nothing (no rewrite, no copy)" \
    test "$(sha256sum "${TE}")|$({ ls "${TE}".bak-* 2>/dev/null || true; } | wc -l)" = "${sum}|${n_bak}"
python3 "${PD_ENVFILE_PY}" set "${TE}" COMPOSE_PROFILES debug >/dev/null
switch tel-new >/dev/null || true
check "other profiles are kept" test "$(tv COMPOSE_PROFILES)" = debug,telemetry
mv "${PD_GRAFANA_ENV}" "${WORK}/grafana.away"
switch tel-new >/dev/null || true
check "no grafana.env: the apps don't send" bash -c "! grep -q '^OTEL_EXPORTER_OTLP_ENDPOINT=' '${TE}'"
check "no grafana.env: no admin card address" bash -c "! grep -q '^ADMIN_TELEMETRY_URL=' '${TE}'"
check "no grafana.env: the profile is off, others kept" test "$(tv COMPOSE_PROFILES)" = debug
python3 "${PD_ENVFILE_PY}" set "${TE}" COMPOSE_PROFILES telemetry >/dev/null
switch tel-new >/dev/null || true
check "telemetry alone: the profile line goes" bash -c "! grep -q '^COMPOSE_PROFILES=' '${TE}'"
sum="$(sha256sum "${TE}")"; n_bak="$({ ls "${TE}".bak-* 2>/dev/null || true; } | wc -l)"
OUT="$(switch tel-new)" || true
check "already off: a quiet deploy (no 'was not set' lines)" bash -c '! grep -q "was not set" <<<"$1"' _ "${OUT}"
check "already off: app.env not rewritten" \
    test "$(sha256sum "${TE}")|$({ ls "${TE}".bak-* 2>/dev/null || true; } | wc -l)" = "${sum}|${n_bak}"
mv "${WORK}/grafana.away" "${PD_GRAFANA_ENV}"
switch tel-old >/dev/null || true
check "a release without the collector: off even with grafana.env" \
    bash -c "! grep -qE '^(OTEL_EXPORTER_OTLP_ENDPOINT|ADMIN_TELEMETRY_URL|COMPOSE_PROFILES)=' '${TE}'"
check "the monitor password is kept" test "$(tv PD_MONITOR_PASSWORD)" = monpw0123456789

: > "${DOCKER_LOG}"
RC=0; OUT="$(cd "${WORK}/tel-new" && telemetry_apply --force-recreate 2>&1)" || RC=$?
check "on: succeeds" test "${RC}" = 0
check "on: makes /var/crash for the collector's mount" test -d "${PD_CRASH_DIR}"
check "on: starts the collector" \
    grep -qx 'docker compose --profile telemetry up -d --no-deps --force-recreate telemetry' "${DOCKER_LOG}"
check "on: sets the monitor role's password first" \
    test "$(head -1 "${WORK}/psql.in" 2>/dev/null)" = '\set monitor_pw monpw0123456789'
check "on: then runs monitor.sql" grep -q 'GRANT pg_monitor TO pd_monitor' "${WORK}/psql.in"
check "on: the password is not on psql's command line" \
    bash -c "test -f '${WORK}/psql.args' && ! grep -q monpw '${WORK}/psql.args'"
check "on: removes nothing" bash -c "! grep -q 'docker rm' '${DOCKER_LOG}'"
: > "${DOCKER_LOG}"; rm -f "${WORK}/psql.in"
RC=0; OUT="$(cd "${WORK}/tel-new" && PSQL_RC=1 telemetry_apply 2>&1)" || RC=$?
check "monitor role fails: the collector still starts" \
    grep -qx 'docker compose --profile telemetry up -d --no-deps telemetry' "${DOCKER_LOG}"
check "monitor role fails: a warning" grep -q WARNING <<<"${OUT}"
RC=0; (cd "${WORK}/tel-new" && COMPOSE_RC=1 telemetry_apply >/dev/null 2>&1) || RC=$?
check "collector won't start: telemetry_apply fails (the deploy warns)" test "${RC}" != 0
: > "${DOCKER_LOG}"; echo abc123 > "${WORK}/collector-ids"
RC=0; (cd "${WORK}/tel-old" && telemetry_apply >/dev/null 2>&1) || RC=$?
check "off: succeeds" test "${RC}" = 0
check "off: finds only Perfect Day's collector" grep -q \
    'docker ps -aq --filter label=com.docker.compose.project=perfect-day --filter label=com.docker.compose.service=telemetry' "${DOCKER_LOG}"
check "off: stops and removes it" grep -qx 'docker rm -f abc123' "${DOCKER_LOG}"
check "off: starts nothing" bash -c "! grep -q 'docker compose' '${DOCKER_LOG}'"
: > "${DOCKER_LOG}"; rm -f "${WORK}/collector-ids" "${PD_GRAFANA_ENV}"
(cd "${WORK}/tel-new" && telemetry_apply >/dev/null 2>&1) || true
check "off with no collector: removes nothing" bash -c "! grep -q 'docker rm' '${DOCKER_LOG}'"
unset -f docker

if [ "${FAILS}" -gt 0 ]; then echo "compose-nuc: ${FAILS} failed"; exit 1; fi
echo "compose-nuc: all passed"
