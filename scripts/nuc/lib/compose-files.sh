#!/usr/bin/env bash
# compose_files_follow_checkout <env file>: make COMPOSE_FILE in app.env match the code
# that is checked out (tracker row 115). Run from the deploy directory after every
# checkout. A release with docker-compose.nuc.yml gets
# COMPOSE_FILE=docker-compose.yml:docker-compose.nuc.yml, so every `docker compose`
# call, the boot service's included, loads the production override. A rollback to a
# release without the file removes the setting: compose would otherwise refuse to start
# anything, at the rollback and at every boot after it. 40-update.sh adds it back.

PD_ENVFILE_PY="${PD_ENVFILE_PY:-$(dirname "${BASH_SOURCE[0]}")/envfile.py}"

compose_files_follow_checkout() {
    local env_file="$1"
    if [ -f docker-compose.nuc.yml ]; then
        python3 "${PD_ENVFILE_PY}" ensure-value "${env_file}" COMPOSE_FILE docker-compose.yml:docker-compose.nuc.yml
    elif grep -q '^COMPOSE_FILE=' "${env_file}" 2>/dev/null; then
        python3 "${PD_ENVFILE_PY}" unset "${env_file}" COMPOSE_FILE
        echo "  This release has no docker-compose.nuc.yml: COMPOSE_FILE removed from ${env_file}"
        echo "  (its containers log to Docker's own files again until the next deploy)"
    fi
}
