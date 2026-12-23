# Grafana dashboards (row 81)

Three dashboards for the Grafana Cloud stack that the NUC's collector sends to
(`deploy/nuc-ops.md` § B-Telemetry):

| File | Shows |
|---|---|
| `overview.json` | Requests per minute, error rate, p50 and p95 by route, time spent in the database, Redis, photo storage (Garage) and outgoing calls (httpx, by host). |
| `components.json` | PostgreSQL, Redis, Garage, Caddy, the NUC (memory, swap, processor, disk) and each app's own memory and processor time. |
| `tasks.json` | Celery task duration and failures, by task name. |

**Check the panel queries against real data in production check C2.** Grafana had no data
when these were written: the metric names are derived from what the code emits, as Grafana
Cloud's OTLP endpoint stores them (dots to underscores, `_seconds`, `_total`, `_bucket`),
and the Garage, Caddy, PostgreSQL, Redis and host names are the exporters' documented ones.
Fix any panel that stays empty once its source has been sending for a few minutes.

## Import

1. In Grafana Cloud: **Dashboards → New → Import → Upload dashboard JSON file**.
2. Pick one of the files above. The data sources are already named in the file
   (`grafanacloud-prom` for metrics, `grafanacloud-traces` for traces), so there is nothing
   to map. Import each file once.
3. Importing a file again with the same `uid` replaces that dashboard (after a fix here).

Imported 2026-12-22 by Claude through Grafana's API (`POST /api/dashboards/db`, `overwrite: true`) with the admin service-account key Andrew allowed for this; the Grafana connector itself runs with writes off. Re-import the same way after a fix, or by hand as above.

**Empty is not always broken.** "Error rate (5xx)" and "S3 errors per second" read 0 until the first error (Garage creates its error counter only then). The outgoing-call panels stay empty until the apps first call Google, Open-Meteo, an AI provider or Resend, and "Failed runs per minute" until a task fails.

## Where the "time by dependency" numbers come from

The overview's dependency panels, and the failed-tasks panel, query **traces** in the Tempo
data source (`grafanacloud-traces`) with TraceQL metrics (`quantile_over_time(duration, …)`,
`rate()`). The apps send one span per database, Redis, S3 and outgoing call, but no metric
for them, and Grafana Cloud's span-metrics generator is not known to be switched on, so the
dashboards don't depend on it. Traces are kept 14 days on the free plan; these panels
cannot look further back than that. The average outgoing-call time by host is also there
from metrics, which keep longer.

Nothing here filters or groups by a person, a diary or a client: the apps never send
those (`apps/api/tests/unit/test_grafana_dashboards.py` checks the queries).
