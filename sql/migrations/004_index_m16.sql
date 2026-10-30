-- Rebuild the vector index with M=16 (was M=8). See README, "Index
-- settings": M=16 with mhnsw_ef_search 40 (set by search.py) reaches
-- recall@10 0.987 at 0.82 ms median (mean of 3 builds), with little
-- spread between builds.
-- Two statements on purpose (one ALTER per change on a table with a
-- vector index, see sql/repro_alter_fk_vector_index.sql). Searches are
-- exact (slower, still correct) between the two statements.
--   docker compose exec -T mariadb sh -c \
--     'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"' \
--     < sql/migrations/004_index_m16.sql

ALTER TABLE chunks DROP INDEX idx_embedding;
ALTER TABLE chunks ADD VECTOR INDEX idx_embedding (embedding) M=16 DISTANCE=cosine;
ANALYZE TABLE chunks;
