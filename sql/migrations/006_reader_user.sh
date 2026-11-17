#!/bin/bash
# Adds the read-only user `wikireader` to a database created before the web
# app existed. New databases get it from sql/init/reader_user.sh.
#
# 1. Add WIKIREADER_PASSWORD=... to .env (see .env.example).
# 2. docker compose up -d mariadb   (recreates the container with the new
#    setting and the mounted script; the data volume is kept)
# 3. bash sql/migrations/006_reader_user.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
docker compose exec -T mariadb bash /docker-entrypoint-initdb.d/02-reader-user.sh
