#!/usr/bin/env bash
# CI only: let the runner's Docker look in Google's public copy of Docker Hub first, which
# has no pull limit for us. What isn't there still comes from Docker Hub.
# https://docs.cloud.google.com/artifact-registry/docs/pull-cached-dockerhub-images.md
set -euo pipefail
FILE="${DOCKER_DAEMON_JSON:-/etc/docker/daemon.json}"
MIRROR=https://mirror.gcr.io

# Keep what the runner's own file says.
old='{}'
[ -s "$FILE" ] && old="$(cat "$FILE")"
new="$(jq --arg m "$MIRROR" '.["registry-mirrors"] = ((.["registry-mirrors"] // []) + [$m] | unique)' <<<"$old")"
if [ -n "${DOCKER_DAEMON_JSON:-}" ]; then # a test's file: no Docker to restart
    printf '%s\n' "$new" > "$FILE"
    exit 0
fi
printf '%s\n' "$new" | sudo tee "$FILE" >/dev/null
sudo systemctl restart docker
docker info --format 'Registry mirrors: {{.RegistryConfig.Mirrors}}'
