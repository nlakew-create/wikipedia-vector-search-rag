-- The project switched its embedding model from all-MiniLM-L6-v2 to
-- bge-small-en-v1.5 (src/embedding_model.py). chunks.embedding now holds
-- bge vectors, so the comparison table now holds the other model, MiniLM.
-- Run once on databases created before this change:
--   docker compose exec -T mariadb sh -c \
--     'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"' \
--     < sql/migrations/003_chunks_minilm.sql
-- Then re-embed: python src/embed_chunks.py && python src/import_chunks.py

CREATE TABLE IF NOT EXISTS chunks_minilm (
    chunk_id BIGINT UNSIGNED PRIMARY KEY,
    embedding VECTOR(384) NOT NULL,
    VECTOR INDEX idx_embedding_minilm (embedding) M=8 DISTANCE=cosine
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- The old experiment table (bge vectors) is no longer used.
DROP TABLE IF EXISTS chunks_bge;
