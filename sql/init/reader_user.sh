#!/bin/bash
# New databases run this after schema.sql. For an existing volume, use
# sql/migrations/006_reader_user.sh to apply the Compose settings again.
(
    set -euo pipefail
    if [ -z "${WIKIREADER_PASSWORD:-}" ]; then
        echo "reader_user.sh: WIKIREADER_PASSWORD is not set; no read-only user created."
        exit 0
    fi
    db="${MARIADB_DATABASE:-wikipedia}"
    if [[ ! "$db" =~ ^[A-Za-z0-9_]+$ ]]; then
        echo "reader_user.sh: unsupported database name: $db" >&2
        exit 1
    fi

    # Send the password as a single hex-encoded record on stdin, not as SQL
    # or as a command-line argument. LOCAL is enabled on this socket client.
    # ALTER USER requires a literal authentication string on MariaDB 11.8,
    # so the server builds that statement from the hash it computes.
    {
        printf '%s' "$WIKIREADER_PASSWORD" | od -An -v -tx1 | tr -d '[:space:]'
        printf '\n'
    } | MYSQL_PWD="$MARIADB_ROOT_PASSWORD" mariadb --protocol=socket -uroot \
        --database="$db" --local-infile=1 --execute="$(cat <<'SQL'
CREATE TEMPORARY TABLE reader_input (password_hex LONGTEXT CHARACTER SET ascii);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE reader_input;
SELECT CONCAT('*', UPPER(SHA1(UNHEX(SHA1(UNHEX(password_hex)))))) INTO @reader_hash
  FROM reader_input
  WHERE password_hex REGEXP '^[0-9a-f]+$' AND MOD(LENGTH(password_hex), 2) = 0;
DROP TEMPORARY TABLE reader_input;
CREATE USER IF NOT EXISTS 'wikireader'@'%' ACCOUNT LOCK;
EXECUTE IMMEDIATE CONCAT(
    'ALTER USER ''wikireader''@''%'' IDENTIFIED VIA mysql_native_password USING ',
    QUOTE(@reader_hash), ' ACCOUNT UNLOCK'
);
-- Remove the old database grant before replacing it with a literal name.
-- MariaDB treats an unescaped underscore in a database grant as a wildcard.
SET @old_reader_grant = (
    SELECT COUNT(*) FROM information_schema.SCHEMA_PRIVILEGES
    WHERE GRANTEE = CONCAT(QUOTE('wikireader'), '@', QUOTE('%'))
      AND TABLE_SCHEMA = DATABASE() AND PRIVILEGE_TYPE = 'SELECT'
);
EXECUTE IMMEDIATE IF(
    LOCATE('_', DATABASE()) > 0 AND @old_reader_grant > 0,
    'REVOKE SELECT ON * FROM ''wikireader''@''%''',
    'DO 0'
);
EXECUTE IMMEDIATE CONCAT(
    'GRANT SELECT ON `', REPLACE(DATABASE(), '_', CONCAT(CHAR(92), '_')),
    '`.* TO ''wikireader''@''%'''
);
SQL
)"
    echo "reader_user.sh: wikireader has SELECT on $db."
)
