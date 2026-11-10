-- src/compare_models.py now creates and drops its own table (exp_minilm),
-- so the permanent experiment table from migration 003 is not used.
--   docker compose exec -T mariadb sh -c \
--     'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"' \
--     < sql/migrations/005_drop_chunks_minilm.sql

DROP TABLE IF EXISTS chunks_minilm;
