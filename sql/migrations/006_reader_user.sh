#!/bin/bash
# Add or rotate the dedicated web account on an existing Compose volume.
set -euo pipefail
cd "$(dirname "$0")/../.."
docker compose up -d --wait mariadb
docker compose run --rm --build reader-init
