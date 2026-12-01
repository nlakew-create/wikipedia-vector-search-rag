#!/bin/bash
# Creates the read-only database user `wikireader` (SELECT only) that the
# web app connects as. The password comes from WIKIREADER_PASSWORD in .env.
#
# New database: compose.yaml mounts this file into
# /docker-entrypoint-initdb.d, so it runs once, right after schema.sql.
# Existing database: run sql/migrations/006_reader_user.sh.
#
# Safe to run again: it creates the user if needed, sets the password and
# grants SELECT. Everything runs in a subshell, so `exit` cannot stop the
# image's entrypoint if this file is sourced instead of executed.
(
    set -euo pipefail
    if [ -z "${WIKIREADER_PASSWORD:-}" ]; then
        echo "reader_user.sh: WIKIREADER_PASSWORD is not set; no read-only user created."
        exit 0
    fi
    db="${MARIADB_DATABASE:-wikipedia}"
    if [[ ! "$db" =~ ^[A-Za-z0-9_]+$ ]]; then
        echo "reader_user.sh: unexpected database name: $db" >&2
        exit 1
    fi
    # Escape \ and ' for an SQL string literal.
    password=$(printf '%s' "$WIKIREADER_PASSWORD" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g")
    MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --protocol=socket -uroot <<SQL
CREATE USER IF NOT EXISTS 'wikireader'@'%' IDENTIFIED BY '$password';
ALTER USER 'wikireader'@'%' IDENTIFIED BY '$password';
GRANT SELECT ON \`$db\`.* TO 'wikireader'@'%';
SQL
    echo "reader_user.sh: wikireader has SELECT on $db."
)
