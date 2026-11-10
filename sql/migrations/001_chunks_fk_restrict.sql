-- Migration for databases created before ON DELETE RESTRICT on chunks.
-- New databases get it from sql/schema.sql.
--
-- Why: MariaDB's vector index is not updated when InnoDB removes rows
-- through ON DELETE CASCADE. The index keeps entries for deleted chunks
-- and vector searches then return fewer than LIMIT rows (see
-- sql/repro_cascade_vector_index.sql). With RESTRICT, deleting an article
-- that still has chunks fails, so chunks must be deleted first, directly.
--
-- Run once against the wikipedia database:
--   docker compose exec -T mariadb sh -c \
--     'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"' \
--     < sql/migrations/001_chunks_fk_restrict.sql

-- Two statements on purpose. On a table with a VECTOR INDEX, MariaDB
-- 11.8 fails "DROP FOREIGN KEY ..., ADD CONSTRAINT ..." in a single ALTER
-- with errno 152 ("Cannot delete a parent row") and leaves the table with
-- no foreign key at all (the same ALTER works on a table without a vector
-- index).
ALTER TABLE chunks DROP FOREIGN KEY IF EXISTS chunks_ibfk_1;
ALTER TABLE chunks
    ADD CONSTRAINT fk_chunks_article FOREIGN KEY IF NOT EXISTS (article_id)
        REFERENCES articles(id) ON DELETE RESTRICT;

-- ALTER TABLE can leave the optimizer statistics wrong (we saw an
-- estimate of 1 row for 10,417 chunks); the optimizer then stops using
-- the vector index. Refresh them.
ANALYZE TABLE chunks, articles;

-- If an earlier cascade delete already left stale entries in the vector
-- index, this migration does not repair them (neither do OPTIMIZE TABLE
-- or ALTER TABLE ... FORCE; see sql/repro_cascade_vector_index.sql).
-- Check with: python src/check_vector_index.py
-- Repair by dropping and re-adding the index (M=16 since migration 004):
--   ALTER TABLE chunks DROP INDEX idx_embedding;
--   ALTER TABLE chunks ADD VECTOR INDEX idx_embedding (embedding)
--       M=16 DISTANCE=cosine;
