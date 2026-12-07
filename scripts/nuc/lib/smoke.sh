# scripts/nuc/lib/smoke.sh — run the smoke test after a deploy (sourced by 40-update.sh).
#
# Shows why a check failed (the smoke test prints failures to stderr), and tries once more
# after SMOKE_RETRY_SECONDS (default 15) if the first run fails: right after a restart the
# edge proxy can drop one request (seen 2026-12-06, PR #138: /healthz failed once, then
# 17/17). Two failures in a row fail the deploy.

# run_smoke <smoke script> <base URL>: 0 when a run passes.
run_smoke() {
    local script="$1" base="$2"
    # SMOKE_CLEANUP=1: this runs beside the database, so the smoke test deletes its accounts.
    if SMOKE_CLEANUP=1 "${script}" "${base}" 2>&1; then
        return 0
    fi
    echo "Smoke test failed once (reasons above); trying again in ${SMOKE_RETRY_SECONDS:-15} s..."
    sleep "${SMOKE_RETRY_SECONDS:-15}"
    SMOKE_CLEANUP=1 "${script}" "${base}" 2>&1
}
