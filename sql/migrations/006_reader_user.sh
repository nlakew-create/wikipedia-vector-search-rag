#!/bin/bash
# Adds the read-only user `wikireader` (SELECT only) to a database created
# before the web app existed. New databases get it from
# sql/init/reader_user.sh when the volume is first created.
#
# 1. Add WIKIREADER_PASSWORD=... to .env (see .env.example).
# 2. bash sql/migrations/006_reader_user.sh
#
# It runs the same script inside the running MariaDB container, with the
# password passed in for this one command; the container is not recreated.
# Safe to run again (CREATE USER IF NOT EXISTS, then ALTER USER and GRANT).
set -euo pipefail
cd "$(dirname "$0")/../.."
password=$(grep -E '^WIKIREADER_PASSWORD=' .env | head -n 1 | cut -d= -f2-)
if [ -z "$password" ]; then
    echo "Add WIKIREADER_PASSWORD=... to .env first (see .env.example)." >&2
    exit 1
fi
WIKIREADER_PASSWORD="$password" docker compose exec -T -e WIKIREADER_PASSWORD \
    mariadb bash -s < sql/init/reader_user.sh
