-- Adds the experiment table for the embedding model comparison
-- (src/compare_models.py) to databases created before it was in
-- sql/schema.sql. Run once, like 001:
--   docker compose exec -T mariadb sh -c \
--     'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE"' \
--     < sql/migrations/002_chunks_bge.sql

CREATE TABLE IF NOT EXISTS chunks_bge (
    chunk_id BIGINT UNSIGNED PRIMARY KEY,
    embedding VECTOR(384) NOT NULL,
    VECTOR INDEX idx_embedding_bge (embedding) M=8 DISTANCE=cosine
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
