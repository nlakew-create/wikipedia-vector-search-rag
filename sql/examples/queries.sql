-- Copy-paste examples for the mariadb client, no Python needed:
--   docker compose exec -T mariadb sh -c \
--     'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE" -t' \
--     < sql/examples/queries.sql
-- The query vector here is a stored chunk's own vector ("passages like
-- this one"). src/search.py does the same with the vector of a question.

-- The project's search setting (src/search.py sets it on every connection).
SET SESSION mhnsw_ef_search = 40;

-- Query vector: the chunk of "Europa (moon)" about its subsurface ocean.
SET @q = (SELECT c.embedding
          FROM chunks AS c JOIN articles AS a ON a.id = c.article_id
          WHERE a.title = 'Europa (moon)' AND c.content LIKE '%subsurface ocean%'
          ORDER BY c.chunk_index LIMIT 1);

-- 1. Vector search (the fast path): HNSW top 5 on chunks, then join articles.
SELECT a.title, ROUND(v.distance, 3) AS distance, LEFT(v.content, 60) AS passage
FROM (SELECT id, article_id, content,
             VEC_DISTANCE_COSINE(embedding, @q) AS distance
      FROM chunks
      ORDER BY VEC_DISTANCE_COSINE(embedding, @q)
      LIMIT 5) AS v
JOIN articles AS a ON a.id = v.article_id
ORDER BY v.distance;

-- 2. Same search, only articles in one category, longer than 3,000 words.
SELECT a.title, a.word_count, ROUND(VEC_DISTANCE_COSINE(c.embedding, @q), 3) AS distance
FROM chunks AS c
STRAIGHT_JOIN articles AS a ON a.id = c.article_id
WHERE EXISTS (SELECT 1 FROM article_categories AS ac
              WHERE ac.article_id = a.id AND ac.category = 'Moons of Saturn')
  AND a.word_count >= 3000
ORDER BY VEC_DISTANCE_COSINE(c.embedding, @q)
LIMIT 5;

-- 3. Only articles that the article "Kuiper belt" links to.
SELECT a.title, ROUND(VEC_DISTANCE_COSINE(c.embedding, @q), 3) AS distance
FROM chunks AS c
STRAIGHT_JOIN articles AS a ON a.id = c.article_id
WHERE a.title IN (SELECT l.target_title FROM article_links AS l
                  JOIN articles AS src ON src.id = l.article_id
                  WHERE src.title = 'Kuiper belt')
ORDER BY VEC_DISTANCE_COSINE(c.embedding, @q)
LIMIT 5;

-- 4. Hybrid: vector top 50 and FULLTEXT top 50, fused with Reciprocal
--    Rank Fusion (score = sum of 1 / (60 + rank)) in one statement.
SET @words = 'ocean under the ice';
WITH vector_hits AS (
    SELECT id AS chunk_id, VEC_DISTANCE_COSINE(embedding, @q) AS distance
    FROM chunks
    ORDER BY VEC_DISTANCE_COSINE(embedding, @q)
    LIMIT 50
),
keyword_hits AS (
    SELECT id AS chunk_id,
           MATCH(content) AGAINST(@words IN NATURAL LANGUAGE MODE) AS score
    FROM chunks
    WHERE MATCH(content) AGAINST(@words IN NATURAL LANGUAGE MODE)
    ORDER BY score DESC, id
    LIMIT 50
),
ranked AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY distance, chunk_id) AS vector_rank,
           NULL AS keyword_rank
    FROM vector_hits
    UNION ALL
    SELECT chunk_id, NULL, ROW_NUMBER() OVER (ORDER BY score DESC, chunk_id)
    FROM keyword_hits
),
fused AS (
    SELECT chunk_id,
           SUM(1.0 / (60 + COALESCE(vector_rank, keyword_rank))) AS rrf_score,
           MAX(vector_rank) AS vector_rank, MAX(keyword_rank) AS keyword_rank
    FROM ranked
    GROUP BY chunk_id
)
SELECT a.title, ROUND(f.rrf_score, 4) AS rrf_score, f.vector_rank, f.keyword_rank
FROM fused AS f
JOIN chunks AS c ON c.id = f.chunk_id
JOIN articles AS a ON a.id = c.article_id
ORDER BY f.rrf_score DESC, c.id
LIMIT 5;

-- 5. Is the vector index used? (type=index, key=idx_embedding)
EXPLAIN SELECT id FROM chunks ORDER BY VEC_DISTANCE_COSINE(embedding, @q) LIMIT 5;
