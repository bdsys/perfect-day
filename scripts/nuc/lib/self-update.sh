# scripts/nuc/lib/self-update.sh — for a script that updates its own repository.
#
# Bash keeps running the copy of a script it started with, even after `git pull`
# replaces the file. So a fix to 40-update.sh would only take effect one deploy late
# (on 2026-11-17 the smoke-test cleanup was skipped for that reason). Call
# self_update_snapshot at the start, and self_update_rerun_if_changed "$@" right after
# the pull: if the file changed, the new copy runs from the beginning instead.
# The helpers in the lib/ folder beside the script count too: the script sources them
# before the pull, so a change to one alone (2026-12-23, #271: lib/status.sh) would also
# take effect one deploy late.
# The new copy runs the whole script again, so everything before the pull must be
# safe to repeat (the pull itself is then a no-op).

# Remembers which file is running and what it held when it started.
self_update_snapshot() {
    SELF_UPDATE_PATH="$(readlink -f "$0")"
    SELF_UPDATE_SUM="$(_self_update_sum)"
}

# One checksum over the script and every file in lib/ beside it (names included, so a
# helper added or removed counts as a change). Not Python's cache, which Python
# writes on its own whenever lib/envfile.py is imported.
_self_update_sum() {
    local dir; dir="$(dirname "${SELF_UPDATE_PATH}")"
    {
        sha256sum "${SELF_UPDATE_PATH}"
        if [ -d "${dir}/lib" ]; then
            find "${dir}/lib" -type f -not -path '*/__pycache__/*' -print0 \
                | LC_ALL=C sort -z | xargs -0 -r sha256sum
        fi
    } | sha256sum | cut -d' ' -f1
}

# Restarts the script with the new copy if it or a helper changed since the snapshot.
# Restarts at most once: the restarted copy has SELF_UPDATE_RERUN set.
self_update_rerun_if_changed() {
    if [ -n "${SELF_UPDATE_RERUN:-}" ]; then
        return 0
    fi
    if [ "$(_self_update_sum)" != "${SELF_UPDATE_SUM}" ]; then
        echo "  $(basename "${SELF_UPDATE_PATH}") or its lib/ helpers changed in this update; running the new copy"
        exec env SELF_UPDATE_RERUN=1 "${SELF_UPDATE_PATH}" "$@"
    fi
}
