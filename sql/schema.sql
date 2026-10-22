USE wikipedia;

-- Wikipedia articles and their metadata.
CREATE TABLE IF NOT EXISTS articles (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    page_id BIGINT UNSIGNED NOT NULL UNIQUE,
    title VARCHAR(512) NOT NULL,
    url TEXT NOT NULL,
    content LONGTEXT NOT NULL,
    word_count INT UNSIGNED NOT NULL,
    last_edited DATETIME,
    INDEX idx_word_count (word_count),
    INDEX idx_last_edited (last_edited)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- An article can belong to several categories.
CREATE TABLE IF NOT EXISTS article_categories (
    article_id BIGINT UNSIGNED NOT NULL,
    category VARCHAR(255) NOT NULL,
    PRIMARY KEY (article_id, category),
    INDEX idx_category (category),
    FOREIGN KEY (article_id) REFERENCES articles(id)
        ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Smaller text pieces and their embeddings.
CREATE TABLE IF NOT EXISTS chunks (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    article_id BIGINT UNSIGNED NOT NULL,
    chunk_index INT UNSIGNED NOT NULL,
    content TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,
    UNIQUE KEY uq_article_chunk (article_id, chunk_index),
    FOREIGN KEY (article_id) REFERENCES articles(id)
        ON DELETE CASCADE,
    VECTOR INDEX (embedding) M=8 DISTANCE=cosine
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;