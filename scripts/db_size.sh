#!/usr/bin/env bash
# On-disk size of the database, split into table data, the vector (HNSW)
# index and the FULLTEXT index. MariaDB stores the vector index in a hidden
# InnoDB table (chunks#i#NN) and FULLTEXT in FTS_* tables; both are listed
# in information_schema.INNODB_SYS_TABLESPACES, which needs the PROCESS
# privilege, so this runs as root inside the container.
#   bash scripts/db_size.sh
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose exec -T mariadb sh -c     'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" exec mariadb -uroot "$MARIADB_DATABASE" -t' <<'SQL'
SELECT IFNULL(part, 'total') AS part, size_mb FROM (
SELECT CASE
         WHEN LOCATE('chunks#i#', NAME) > 0 THEN 'chunks: vector index (HNSW)'
         WHEN LOCATE('/FTS_', NAME) > 0 THEN 'chunks: FULLTEXT index'
         ELSE CONCAT(SUBSTRING_INDEX(NAME, '/', -1), ': table + B-tree indexes')
       END AS part,
       ROUND(SUM(FILE_SIZE) / 1048576, 1) AS size_mb
FROM information_schema.INNODB_SYS_TABLESPACES
WHERE SUBSTRING_INDEX(NAME, '/', 1) = DATABASE()
GROUP BY part WITH ROLLUP
) AS sizes;
SQL
