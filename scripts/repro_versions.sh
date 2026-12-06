#!/usr/bin/env bash
# Run the two pure-SQL bug reproductions on several MariaDB versions, each
# in a throwaway container (no port, no volume; removed at the end), and
# save the output as results/repro/<version>-<script>.txt.
#   bash scripts/repro_versions.sh                     # the versions below
#   bash scripts/repro_versions.sh mariadb:12.3.3      # chosen images
set -euo pipefail
cd "$(dirname "$0")/.."

images=("$@")
if [ ${#images[@]} -eq 0 ]; then
    images=(
        "mariadb:11.8.9@sha256:6a4b3c20cffebc8b2d9248924f6a63285176c15a532b8e4840b8804e1c2c0443"
        "mariadb:12.3.3"
        "mariadb:13.0.2"
    )
fi

mkdir -p results/repro
for image in "${images[@]}"; do
    name="mdev-repro-$$"
    echo "==> $image"
    MARIADB_ROOT_PASSWORD=$(openssl rand -hex 24)
    MARIADB_ROOT_PASSWORD="$MARIADB_ROOT_PASSWORD" \
        docker run -d --rm --name "$name" -e MARIADB_ROOT_PASSWORD "$image" >/dev/null
    trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
    until docker exec "$name" healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1; do
        sleep 1
    done
    root_sql() {
        docker exec -i "$name" sh -c \
            'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb -uroot "$@"' sh "$@"
    }
    version=$(root_sql -N -e 'SELECT VERSION()' | cut -d- -f1)
    for script in repro_cascade_vector_index repro_alter_fk_vector_index; do
        # --force: some steps are expected to fail; errors go into the file.
        root_sql -t --force \
            < "sql/$script.sql" > "results/repro/$version-$script.txt" 2>&1 || true
        echo "    wrote results/repro/$version-$script.txt"
    done
    docker rm -f "$name" >/dev/null
    trap - EXIT
done
