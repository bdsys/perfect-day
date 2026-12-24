#!/usr/bin/env bash
# CI only: fetch Docker Hub images from Google's public copy, which has no pull limit for us,
# and give them their usual names, so the tests find them already here.
# https://docs.cloud.google.com/artifact-registry/docs/pull-cached-dockerhub-images.md
# Usage: pull-from-mirror.sh <image:tag>...   An image it can't get is left to Docker Hub.
set -uo pipefail
MIRROR=mirror.gcr.io

for image in "$@"; do
    path="$image"
    case "$image" in */*) ;; *) path="library/$image" ;; esac
    if timeout 120 docker pull -q "$MIRROR/$path" >/dev/null && docker tag "$MIRROR/$path" "$image"; then
        echo "from the copy: $image"
    else
        echo "::notice::$image not fetched from $MIRROR; Docker Hub is asked when a test needs it"
    fi
done
exit 0
