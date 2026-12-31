#!/usr/bin/env bash
# crowdsec_follow_checkout: after a rollback, make CrowdSec (tracker row 161) match the release
# that is checked out. With it: restarted on that release's settings (mounted files compose
# can't see change). Without it: stopped, as nothing asks it any more; the next deploy starts
# it again. Never fails: pages load without CrowdSec. Run from the deploy directory.
crowdsec_follow_checkout() {
    if grep -qE '^  crowdsec:' docker-compose.nuc.yml 2>/dev/null; then
        docker compose --profile nuc up -d --no-deps --force-recreate crowdsec ||
            echo "  WARNING: CrowdSec did not start; pages load without its checks" >&2
        return 0
    fi
    local id
    for id in $(docker ps -q --filter label=com.docker.compose.project=perfect-day \
        --filter label=com.docker.compose.service=crowdsec); do
        docker stop "${id}" >/dev/null && echo "  This release has no CrowdSec: stopped it"
    done
    return 0
}
