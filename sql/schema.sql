-- Loaded automatically by Docker the first time the database is created
-- (see compose.yaml). To load it by hand, connect to the wikipedia database
-- and run: SOURCE /path/to/schema.sql;

-- Wikipedia articles and their metadata.
-- These columns are what the hybrid search filters on: word_count,
-- last_edited and, through the tables below, categories and links.
CREATE TABLE IF NOT EXISTS articles (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    page_id BIGINT UNSIGNED NOT NULL UNIQUE,
    revision_id BIGINT UNSIGNED NOT NULL,
    title VARCHAR(512) NOT NULL,
    url TEXT NOT NULL,
    content LONGTEXT NOT NULL,
    word_count INT UNSIGNED NOT NULL,
    last_edited DATETIME NOT NULL,
    UNIQUE KEY uq_title (title),
    INDEX idx_word_count (word_count),
    INDEX idx_last_edited (last_edited)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- An article can belong to several categories (many-to-many),
-- so categories get their own table instead of a column.
CREATE TABLE IF NOT EXISTS article_categories (
    article_id BIGINT UNSIGNED NOT NULL,
    category VARCHAR(255) NOT NULL,
    PRIMARY KEY (article_id, category),
    INDEX idx_category (category),
    FOREIGN KEY (article_id) REFERENCES articles(id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Outgoing links from each article to other Wikipedia pages.
-- The target is stored by title, not by id, because most linked pages
-- are not in our collection. Joining on articles.title finds the ones
-- that are.
CREATE TABLE IF NOT EXISTS article_links (
    article_id BIGINT UNSIGNED NOT NULL,
    target_title VARCHAR(512) NOT NULL,
    PRIMARY KEY (article_id, target_title),
    INDEX idx_target_title (target_title),
    FOREIGN KEY (article_id) REFERENCES articles(id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Smaller text pieces and their embeddings, in the same table and the
-- same transaction as the text they were computed from.
CREATE TABLE IF NOT EXISTS chunks (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    article_id BIGINT UNSIGNED NOT NULL,
    chunk_index INT UNSIGNED NOT NULL,
    content TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,
    UNIQUE KEY uq_article_chunk (article_id, chunk_index),
    -- RESTRICT, not CASCADE: rows removed by an InnoDB cascade are not
    -- removed from the vector index, which then returns too few rows
    -- (sql/repro_cascade_vector_index.sql). Delete chunks directly first.
    CONSTRAINT fk_chunks_article FOREIGN KEY (article_id)
        REFERENCES articles(id) ON DELETE RESTRICT,
    -- M=16: recall@10 0.975 at ef_search 40 and little spread between
    -- builds (README, "Index settings"). search.py sets ef_search 40.
    VECTOR INDEX idx_embedding (embedding) M=16 DISTANCE=cosine,
    -- Keyword index, used only as a baseline in src/evaluate_search.py.
    FULLTEXT INDEX ft_content (content)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Experiment only: chunk vectors from the project's first embedding
-- model (sentence-transformers/all-MiniLM-L6-v2, also 384 numbers), so
-- it can be compared with bge-small (in chunks.embedding) on the same
-- chunks. src/compare_models.py empties and reloads it on every run. No
-- foreign key on purpose: the main pipeline must not depend on this table.
CREATE TABLE IF NOT EXISTS chunks_minilm (
    chunk_id BIGINT UNSIGNED PRIMARY KEY,
    embedding VECTOR(384) NOT NULL,
    VECTOR INDEX idx_embedding_minilm (embedding) M=8 DISTANCE=cosine
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
