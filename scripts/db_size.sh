#!/usr/bin/env bash
# On-disk size of the database, split into table data, the vector (HNSW)
# index and the FULLTEXT index. MariaDB stores the vector index in a hidden
# InnoDB table (chunks#i#NN) and FULLTEXT in FTS_* tables; both are listed
# in information_schema.INNODB_SYS_TABLESPACES, which needs the PROCESS
# privilege, so this runs as root inside the container.
#   bash scripts/db_size.sh
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose exec -T mariadb sh -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -t -e "
SELECT CASE
         WHEN NAME LIKE \"%chunks#i#%\" THEN \"chunks: vector index (HNSW)\"
         WHEN NAME LIKE \"%/FTS\\_%\" THEN \"chunks: FULLTEXT index\"
         ELSE CONCAT(SUBSTRING_INDEX(NAME, \"/\", -1), \": table + B-tree indexes\")
       END AS part,
       ROUND(SUM(FILE_SIZE) / 1048576, 1) AS size_mb
FROM information_schema.INNODB_SYS_TABLESPACES
WHERE NAME LIKE CONCAT(\"$MARIADB_DATABASE\", \"/%\")
GROUP BY part WITH ROLLUP;"'
