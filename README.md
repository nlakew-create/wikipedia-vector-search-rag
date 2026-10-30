A project for area 4, "Vector search and RAG, natively" for the [MariaDB student database projects, 2026-09](https://mariadb.org/bachelor_hackathon_2026-09/).

# Wikipedia astronomy search, natively in MariaDB

Semantic search over 291 Wikipedia astronomy articles (10,417 text chunks), stored
and queried entirely in MariaDB 11.8: the article metadata, the chunk text and the
384-number embedding of every chunk live in the same InnoDB tables, under one
`VECTOR INDEX`. One SQL statement ranks chunks by `VEC_DISTANCE_COSINE` **and**
filters them with ordinary SQL (category, length, edit date, links from another
article) **and** joins back to the article rows.

**What we found** (every number comes from a file in [`results/`](results/), made by
[`scripts/run_experiments.sh`](scripts/run_experiments.sh)):

| | |
|---|---|
| Answer chunk in the top 5, 96 answerable questions | **0.77** vector, **0.78** hybrid (vector + FULLTEXT), 0.57 FULLTEXT alone |
| HNSW index vs exact search, recall@10 | **0.996** over all 102 questions (each build differs: a fresh clone gave [0.975](results/fresh_clone_check.txt)) |
| Database time per search, median / p95 | **2.2 / 3.4 ms** (exact scan: 7.0 / 7.5 ms) |
| SQL filters, on the 12 filtered questions | answer chunk in the top 5: 0.58 without the filter, **0.75** with it |
| bge-small vs all-MiniLM-L6-v2 (same chunks, same index) | top 5: 0.67 → **0.77**; reworded questions 0.24 → **0.59** |
| Vector index cache smaller than the index | **lower recall** (0.876 vs 0.996) and up to 11x slower p95 |
| Two MariaDB bugs, reproduced on 11.8.9, 12.3.3 and 13.0.2 | [`ON DELETE CASCADE` leaves stale vector index entries](#two-mariadb-bugs-we-found) (MDEV-41227); replacing a foreign key in one `ALTER` on a table with a vector index is not atomic |

Developed and measured on **MariaDB 11.8.9**, Docker image
`mariadb:11.8.9@sha256:6a4b3c20cffebc8b2d9248924f6a63285176c15a532b8e4840b8804e1c2c0443`
(pinned in [`compose.yaml`](compose.yaml) and in CI).

## Contents

- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Data model, and why](#data-model-and-why)
- [Querying: copy-paste SQL](#querying-copy-paste-sql)
- [Evaluation](#evaluation)
- [The fast path: HNSW vs exact](#the-fast-path-hnsw-vs-exact)
- [Filters and the vector index](#filters-and-the-vector-index)
- [Index settings: M, ef_search, cache](#index-settings-m-ef_search-cache)
- [Embedding model: bge-small vs MiniLM](#embedding-model-bge-small-vs-minilm)
- [Transactions and foreign keys](#transactions-and-foreign-keys)
- [Two MariaDB bugs we found](#two-mariadb-bugs-we-found)
- [Native vectors vs a separate vector store](#native-vectors-vs-a-separate-vector-store)
- [What these measurements do not show](#what-these-measurements-do-not-show)
- [Reproduce every number](#reproduce-every-number)
- [Environment](#environment)
- [Repository layout](#repository-layout)
- [Team](#team)

## Quick start

You need Git, Docker (Docker Desktop on macOS/Windows) and Python 3.12
(tested with 3.12.10; if `python3 --version` shows another version, use `python3.12`
in the `venv` line). About 1.4 GB of disk for the Python packages and the model, and 4 minutes
for the setup ([fresh-clone check](results/fresh_clone_check.txt)).

```bash
git clone https://github.com/nlakew-create/mariadb-hackathon-2026.git
cd mariadb-hackathon-2026
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
cp .env.example .env        # then open .env and set both passwords
bash scripts/setup.sh       # one command: MariaDB -> import -> chunk -> embed -> store
python src/search.py "Which moons may have liquid water under the ice?" --category "Moons of Jupiter"
```

`scripts/setup.sh` starts MariaDB (`docker compose up -d --wait`; the tables are
created from [`sql/schema.sql`](sql/schema.sql) on first start), imports the
articles from the committed [`data/articles.json`](data/articles.json) (no
download needed; `--refetch` downloads the latest revisions), splits them into
chunks, embeds them on the CPU (166 s for 10,417 chunks on an Apple M4,
[`results/model_comparison_timing.csv`](results/model_comparison_timing.csv); the
first run also downloads the model, 138 MB, no account needed; the Hugging Face
"unauthenticated requests" warning is harmless) and stores them. Each stage prints
its time.

If port 3306 is in use, set `DB_PORT` in `.env`. To run a second copy next to an
existing one, also set `COMPOSE_PROJECT_NAME=<another name>` in `.env`, so it gets its
own container and volume.

```text
$ python src/search.py "Which moons may have liquid water under the ice?" --category "Moons of Jupiter" --limit 3
1. Galilean moons  (distance 0.3111, lower is closer)
   https://en.wikipedia.org/wiki/Galilean_moons
   and smoothness of the surface have led to the hypothesis that a water ocean exists beneath it, ...
2. Europa (moon)  (distance 0.3161, lower is closer)
   ...
```

Search options: `--category`, `--title`, `--min-words`, `--edited-after YYYY-MM-DD`,
`--linked-from TITLE` (any combination), `--hybrid` (vector + FULLTEXT),
`--show-sql` (print the statement), `--explain` (print the query plan), `--limit`.
`python src/rag.py` asks for a question (and an optional article title) and prints a
cited prompt for an answer model from the same search (it does not call a model).

Stop MariaDB with `docker compose stop` (the data stays in the Docker volume).
`docker compose down -v` deletes the volume; `bash scripts/setup.sh` rebuilds it.

## Architecture

```mermaid
flowchart LR
    W[(Wikipedia API)] -->|fetch_articles.py<br/>pinned revisions| J[data/articles.json]
    J -->|import_articles.py| A
    subgraph M[MariaDB 11.8.9 - one InnoDB database]
        A[articles<br/>+ article_categories<br/>+ article_links]
        C[chunks<br/>content TEXT + FULLTEXT<br/>embedding VECTOR 384<br/>VECTOR INDEX M=16 cosine]
        A ---|FK ON DELETE RESTRICT| C
    end
    A -->|chunk_articles.py<br/>120 words, 25 overlap| K[data/chunks.json]
    K -->|embed_chunks.py<br/>bge-small-en-v1.5, CPU| E[data/embedded_chunks.json]
    E -->|import_chunks.py<br/>one transaction + ANALYZE| C
    Q[question] -->|search.py: embed with<br/>the query prefix| S{one SQL statement}
    S -->|VEC_DISTANCE_COSINE<br/>+ WHERE filters + JOIN| M
    M --> R[ranked passages<br/>title, URL, text]
    R --> P[rag.py: cited prompt]
```

Python only embeds text and sends SQL; every ranking, filter, join and fusion
happens in MariaDB. Each script does one stage and can be re-run on its own:
imports are upserts in one transaction, so a failed run leaves the database as it
was. Settings come from `.env` ([`src/db.py`](src/db.py)); no credentials are in the
code. Every value reaches MariaDB as a query parameter; only fixed SQL fragments
and table names chosen in the code are joined into the SQL text.

## Data model, and why

[`sql/schema.sql`](sql/schema.sql), shortened:

```sql
CREATE TABLE articles (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    page_id BIGINT UNSIGNED NOT NULL UNIQUE,  revision_id BIGINT UNSIGNED NOT NULL,
    title VARCHAR(512) NOT NULL,  url TEXT NOT NULL,  content LONGTEXT NOT NULL,
    word_count INT UNSIGNED NOT NULL,  last_edited DATETIME NOT NULL,
    UNIQUE KEY uq_title (title), INDEX idx_word_count (word_count),
    INDEX idx_last_edited (last_edited));
CREATE TABLE article_categories (article_id ..., category VARCHAR(255) ...,
    PRIMARY KEY (article_id, category), INDEX idx_category (category),
    FOREIGN KEY (article_id) REFERENCES articles(id) ON DELETE CASCADE);
CREATE TABLE article_links (article_id ..., target_title VARCHAR(512) ...,
    PRIMARY KEY (article_id, target_title), INDEX idx_target_title (target_title),
    FOREIGN KEY (article_id) REFERENCES articles(id) ON DELETE CASCADE);
CREATE TABLE chunks (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    article_id BIGINT UNSIGNED NOT NULL,  chunk_index INT UNSIGNED NOT NULL,
    content TEXT NOT NULL,
    embedding VECTOR(384) NOT NULL,
    UNIQUE KEY uq_article_chunk (article_id, chunk_index),
    CONSTRAINT fk_chunks_article FOREIGN KEY (article_id)
        REFERENCES articles(id) ON DELETE RESTRICT,
    VECTOR INDEX idx_embedding (embedding) M=16 DISTANCE=cosine,
    FULLTEXT INDEX ft_content (content));
```

| Choice | Why |
|---|---|
| **Chunks in their own table, the vector in the same row as its text** | An article is too long for one embedding, so it is split. With text and vector in one row, one `INSERT` writes both and one transaction keeps them consistent, and a search returns the passage without a second lookup. |
| **Categories and links as tables, not columns** | An article has many categories and many links (many-to-many). As indexed tables they can be used as filters inside the vector search (`EXISTS`, `IN (SELECT ...)`). Links store the target *title*, because most linked pages are not in the collection; joining on `articles.title` finds the ones that are. |
| **`chunks` → `articles` is `ON DELETE RESTRICT`, not `CASCADE`** | Rows removed by an InnoDB cascade stay in MariaDB's vector index ([bug 1](#two-mariadb-bugs-we-found)): searches then return too few rows, and the deleted ids cannot be inserted again. With `RESTRICT`, a forgotten chunk delete fails loudly (error 1451) instead of damaging the index; `import_articles.py` deletes chunks first. Categories and links keep `CASCADE`: they have no vector index. |
| **`VECTOR(384)`, `DISTANCE=cosine`** | bge-small-en-v1.5 gives 384 numbers. The vectors are normalized, and the model is trained for cosine similarity. |
| **`M=16`** (graph links per node), **`mhnsw_ef_search=40`** | Measured on 3 builds per setting ([index settings](#index-settings-m-ef_search-cache)): recall@10 0.987 at 0.82 ms. M=8 is lower and varies more between builds; M=32 takes 3.6x longer to build for +0.009 recall. `search.py` sets `ef_search` for every session. |
| **`mhnsw_max_cache_size` = 64 MB** (server option in `compose.yaml`) | The index is 19 MB and MariaDB's default cache is 16 MB. With the smaller cache we measured lower recall and much slower worst cases. |
| **Embedding model: BAAI/bge-small-en-v1.5** | Same size class as all-MiniLM-L6-v2 (384 numbers, runs on a CPU), but clearly better on our questions, most of all when the question uses other words than the article ([comparison](#embedding-model-bge-small-vs-minilm)). Questions get bge's query prefix ([`src/embedding_model.py`](src/embedding_model.py)); passages do not. |
| **Chunks of 120 words, 25 words overlap, at most 256 tokens** | 120 words is about one paragraph: small enough that a chunk is about one thing, large enough to hold an answer with its context. The overlap keeps a sentence that crosses a chunk boundary whole in at least one chunk. 256 tokens was the limit of our first model; we kept it so the chunks stay identical across all measurements (both models use the same tokenizer; bge reads up to 512). Chosen, not tuned: we did not compare other sizes. |
| **`FULLTEXT` on `chunks.content`** | The keyword baseline of the evaluation and the keyword half of hybrid search, in the same table and the same SQL. |
| **`data/articles.json` committed, revisions pinned** | Wikipedia changes every day. With the exact revisions in the repository, every reader gets the same 291 articles and 10,417 chunks, so the evaluation labels and these numbers stay valid. |
| **InnoDB, `utf8mb4`** | Transactions and foreign keys; article text contains every script and symbol. |

On disk ([`results/db_size.txt`](results/db_size.txt)): 109.5 MB in total, of which
the chunks table is 36.0 MB, the vector index 19.0 MB and the FULLTEXT index 24.2 MB.

Databases created earlier are brought up to date with the scripts in
[`sql/migrations/`](sql/migrations/) (each says what it changes and why).

## Querying: copy-paste SQL

[`sql/examples/queries.sql`](sql/examples/queries.sql) runs in the plain `mariadb`
client, no Python needed. It uses a stored chunk's vector as the query vector
("passages like this one"); `search.py` does the same with the vector of your
question. Output: [`results/example_queries.txt`](results/example_queries.txt).

```bash
docker compose exec -T mariadb sh -c \
  'mariadb -u"$MARIADB_USER" -p"$MARIADB_PASSWORD" "$MARIADB_DATABASE" -t' \
  < sql/examples/queries.sql
```

```sql
SET SESSION mhnsw_ef_search = 40;
SET @q = (SELECT c.embedding FROM chunks AS c JOIN articles AS a ON a.id = c.article_id
          WHERE a.title = 'Europa (moon)' AND c.content LIKE '%subsurface ocean%'
          ORDER BY c.chunk_index LIMIT 1);

-- 1. Vector search: HNSW top 5 on chunks, then join the article.
SELECT a.title, ROUND(v.distance, 3) AS distance, LEFT(v.content, 60) AS passage
FROM (SELECT id, article_id, content, VEC_DISTANCE_COSINE(embedding, @q) AS distance
      FROM chunks
      ORDER BY VEC_DISTANCE_COSINE(embedding, @q)
      LIMIT 5) AS v
JOIN articles AS a ON a.id = v.article_id
ORDER BY v.distance;

-- 2. Filtered: only one category, only articles over 3,000 words.
SELECT a.title, a.word_count, ROUND(VEC_DISTANCE_COSINE(c.embedding, @q), 3) AS distance
FROM chunks AS c
STRAIGHT_JOIN articles AS a ON a.id = c.article_id
WHERE EXISTS (SELECT 1 FROM article_categories AS ac
              WHERE ac.article_id = a.id AND ac.category = 'Moons of Saturn')
  AND a.word_count >= 3000
ORDER BY VEC_DISTANCE_COSINE(c.embedding, @q)
LIMIT 5;

-- 3. Linked from: only articles that "Kuiper belt" links to.
SELECT a.title, ROUND(VEC_DISTANCE_COSINE(c.embedding, @q), 3) AS distance
FROM chunks AS c
STRAIGHT_JOIN articles AS a ON a.id = c.article_id
WHERE a.title IN (SELECT l.target_title FROM article_links AS l
                  JOIN articles AS src ON src.id = l.article_id
                  WHERE src.title = 'Kuiper belt')
ORDER BY VEC_DISTANCE_COSINE(c.embedding, @q)
LIMIT 5;
```

```text
+----------------+----------+--------------------------------------------------------------+
| title          | distance | passage                                                      |
+----------------+----------+--------------------------------------------------------------+
| Europa (moon)  |    0.000 | surface striated by light tan cracks and streaks; the surfac |
| Galilean moons |    0.102 | and smoothness of the surface have led to the hypothesis tha |
| Io (moon)      |    0.112 | rock under the surface. The movement of this magma would gen |
...
```

Example 4 in the file is **hybrid search in one statement**: the vector top 50 and the
`FULLTEXT` top 50 are each taken with their own `ORDER BY ... LIMIT` in a CTE,
numbered with `ROW_NUMBER()`, stacked with `UNION ALL` and fused with Reciprocal Rank
Fusion (`SUM(1 / (60 + rank))`; k=60 is the value from the RRF paper, not tuned on our
questions). Example 5 is `EXPLAIN`, which shows `key=idx_embedding` when the index is
used.

Details that matter for speed (measured, see below):

- **Without filters, put the vector search in a derived table with its own `LIMIT`**
  (example 1). In a join, MariaDB names the index in `EXPLAIN` but does as much work
  as an exact scan.
- **With filters, keep `chunks` first (`STRAIGHT_JOIN`).** The vector index can only
  give `ORDER BY ... LIMIT` for the first table of a join; with a plain `JOIN` the
  optimizer started from `articles` and sorted every chunk.
- **Send the query vector as binary**, not as `VEC_FromText('[...]')`. When the index
  is not used, MariaDB parses that text again for every row (73 ms instead of 5 ms for
  an exact scan of 2,203 chunks, in an early measurement). `search.py` sends 384
  little-endian float32 numbers as a binary parameter.
- **Run `ANALYZE TABLE` after bulk loads and `ALTER`s.** After an index rebuild,
  InnoDB estimated 1 row for `chunks` and the optimizer stopped using the vector
  index. `import_chunks.py` runs it after every import.

## Evaluation

### Method

- **102 questions** in [`data/evaluation_questions.json`](data/evaluation_questions.json),
  in six groups: *named* (17; the article is named in the question), *unnamed* (37),
  *reworded* (17; key words replaced by other words), *cross_article* (13; the answer
  is in more than one article), *filtered* (12; a SQL filter is part of the question)
  and *unanswerable* (6; not in the collection).
- **Labels:** each question lists the article(s) that answer it and a few answer
  phrases. A chunk is *relevant* if it is from an expected article **and** contains an
  answer phrase. Labels are matched against the live chunks on every run, and a label
  that matches no chunk stops the evaluation, so labels cannot silently go stale.
  **The questions and labels were drafted by Claude (an AI assistant) from the article
  text; they have not been checked by a person.** Read the absolute numbers with that
  in mind; the comparisons between methods use the same labels.
- **Four methods on the same chunks:** `vector_hnsw` (the production query of
  `search.py`), `vector_exact` (`IGNORE INDEX`: every distance computed, the ground
  truth for the index), `fulltext` (`MATCH ... AGAINST`, a keyword baseline) and
  `hybrid_rrf`.
- **Metrics:** hit@k (a relevant chunk in the top k) and MRR (1 / rank of the first
  relevant chunk), at chunk and at article level; recall@10 of the index against
  exact search.
- **Latency:** one untimed warm-up run of every query, then 5 timed runs (the methods
  take turns). Only the database call (execute + fetch) is timed; model loading is
  excluded and embedding the question is timed separately. Median and p95 over 510
  samples.
- Script: [`src/evaluate_search.py`](src/evaluate_search.py). Every per-question result
  is in [`results/eval_per_question.csv`](results/eval_per_question.csv); the machine
  and settings are in [`results/environment.json`](results/environment.json).

### Results

Answerable questions (96), [`results/eval_summary.csv`](results/eval_summary.csv):

| Method | Chunk hit@1 | Chunk hit@5 | Chunk hit@10 | Chunk MRR | Article hit@5 | Article MRR |
|---|---:|---:|---:|---:|---:|---:|
| Vector (HNSW) | 0.49 | 0.77 | 0.85 | 0.61 | 0.84 | 0.70 |
| Vector (exact) | 0.49 | 0.77 | 0.85 | 0.61 | 0.84 | 0.70 |
| FULLTEXT | 0.24 | 0.57 | 0.67 | 0.37 | 0.79 | 0.54 |
| Hybrid (RRF) | 0.48 | **0.78** | **0.88** | 0.60 | **0.90** | **0.73** |

![Chunk hit@5 and MRR per question group for vector, FULLTEXT and hybrid search](docs/eval_quality.png)

| Question group (n) | Vector hit@5 | FULLTEXT hit@5 | Hybrid hit@5 |
|---|---:|---:|---:|
| named (17) | **0.94** | 0.53 | 0.88 |
| unnamed (37) | 0.73 | 0.68 | **0.84** |
| reworded (17) | **0.59** | 0.35 | 0.53 |
| cross_article (13) | **0.92** | 0.46 | 0.85 |
| filtered (12) | 0.75 | 0.75 | 0.75 |

**How sure are these numbers?** Resampling the 96 answerable questions 10,000 times
gives 95% intervals ([`src/bootstrap_ci.py`](src/bootstrap_ci.py),
[`results/eval_confidence.csv`](results/eval_confidence.csv)):

| Chunk hit@5 | Value | 95% interval |
|---|---:|---|
| Vector (HNSW) | 0.771 | 0.688 – 0.854 |
| FULLTEXT | 0.573 | 0.469 – 0.667 |
| Hybrid (RRF) | 0.781 | 0.698 – 0.865 |
| Vector − FULLTEXT (paired) | +0.198 | +0.094 – +0.302 |
| Hybrid − vector (paired) | +0.010 | −0.073 – +0.094 |

Vector and hybrid search are clearly better than keyword search. Hybrid and vector
search **cannot be told apart** with 96 questions: the interval of their difference
contains 0.

- Vector search beats keyword search in every group except *filtered* (equal).
  Hybrid adds most on *unnamed* questions, which often reuse the article's own words,
  and finds the right **article** more often (0.90 vs 0.84 in the top 5); at chunk
  level it is about equal to vector search alone.
- **The SQL filter is worth it:** on the 12 filtered questions, vector search has the
  answer chunk in the top 5 for 0.58 of them without the filter and 0.75 with it.
- **HNSW = exact here:** the index gave the same quality as the exact scan, and its
  recall@10 against exact search is 0.996 over all 102 questions.

Latency, [`results/latency_summary.csv`](results/latency_summary.csv):

| Stage (510 samples) | Median ms | p95 ms |
|---|---:|---:|
| Vector (HNSW) | 2.16 | 3.36 |
| Vector (exact) | 6.96 | 7.51 |
| FULLTEXT | 10.45 | 20.97 |
| Hybrid (RRF) | 12.06 | 20.73 |
| Embed the question (CPU, bge-small) | 9.61 | 10.69 |

![Latency per method, median and p95](docs/eval_latency.png)

**Can a distance cut-off say "not in the collection"?** Only partly. The median
distance of the best chunk is 0.255 for answerable and 0.364 for unanswerable
questions. The loosest cut-off that keeps every answerable question (0.372) rejects
3 of the 6 unanswerable ones ([`results/environment.json`](results/environment.json)).
Questions close to the collection's topic (the Mimas "Death Star" crater, the
discoverer of 433 Eros, a walk on Mars) look answerable. FULLTEXT returned rows for
all 6.

![Best-chunk distance for answerable and unanswerable questions](docs/eval_unanswerable.png)

## The fast path: HNSW vs exact

[`src/measure_fast_path.py`](src/measure_fast_path.py): all 102 questions without
their filters, 1 warm-up + 5 timed runs,
[`results/fast_path.csv`](results/fast_path.csv), plans in
[`results/fast_path_explain.txt`](results/fast_path_explain.txt):

| Form (LIMIT 5 / 10) | Median ms | p95 ms | Overlap with exact | Short results |
|---|---|---|---|---|
| fast path: derived table with `LIMIT` (production, no filter) | **1.81 / 2.06** | 2.28 / 2.51 | 0.996 / 0.996 | 0 |
| joined: `chunks STRAIGHT_JOIN articles ... LIMIT` | 6.06 / 6.19 | 7.26 / 6.74 | 1.000 / 1.000 | 0 |
| exact: `IGNORE INDEX` | 6.54 / 6.74 | 7.07 / 7.25 | 1.000 / 1.000 | 0 |
| the 12 filtered questions, production path | 2.38 / 2.45 | 6.41 / 6.70 | 1.000 / 1.000 | 0 |

In the joined form, `EXPLAIN` lists `idx_embedding`, but the results are always the
exact top rows and the time is almost that of the exact scan: the index gives the
order, not a shortcut. The derived table makes MariaDB run the real approximate
search and join only the few rows it returns: 3.3x faster, for 0.4% of recall.

## Filters and the vector index

HNSW finds the nearest vectors first, and a `WHERE` filter is applied to what it
finds. With a selective filter, few of the nearest chunks pass, so in theory the
search can stop before `LIMIT` rows pass.
[`src/experiment_filter_selectivity.py`](src/experiment_filter_selectivity.py) tests
every category and every article title as a filter (1,193 filters), 20 questions,
`LIMIT` 10 and 50: 47,720 searches, each run three ways (the normal query, the index
forced, and exact as ground truth).
[`results/filter_selectivity_summary.csv`](results/filter_selectivity_summary.csv):

| Chunks matching the filter | Searches | Normal query uses the index | Normal query short of rows | Index forced: short (LIMIT 10 / 50) | Index forced: recall (LIMIT 50) |
|---|---:|---:|---:|---|---:|
| 0–49 | 27,880 | 0% | 0% | 0.3% / 9.4% | 0.996 |
| 50–99 | 11,520 | 0% | 0% | 0% / 0% | 0.998 |
| 100–199 | 4,760 | 0% | 0% | 0% / 0% | 0.999 |
| 200–399 | 2,320 | 0% | 0% | 0% / 0% | 0.998 |
| 400–999 | 1,080 | 0% | 0% | 0% / 0% | 1.000 |
| 1000+ | 160 | 0% | 0% | 0% / 0% | 0.999 |

- **The optimizer protects you.** With a category or title filter it always started
  from the filter side and computed the distance for every matching chunk: an exact
  search. The normal query never came back short and always matched the exact result.
- **Forced onto the index, small filters break.** 938 of 41,900 forced searches came
  back short, almost all with fewer than 50 matching chunks at `LIMIT 50`. Forcing it
  took `FORCE INDEX` *and* `optimizer_switch='semijoin=off'` and
  `join_cache_level=0`; even then the optimizer avoided the index in 5,820 searches
  (left out of the forced columns).
- **Safety net:** if a filtered search returns fewer rows than asked for, `search.py`
  runs it once more as an exact scan and says so.

## Index settings: M, ef_search, cache

`M` (graph links per node) is fixed when the index is built; `mhnsw_ef_search`
(candidates kept during a search) can be set per session.
[`src/experiment_index_params.py`](src/experiment_index_params.py) builds the index on
copies of the 10,417 vectors (in its own tables, dropped at the end), **3 times per
M**, and measures every build at every `ef_search` (102 questions, 1 warm-up + 5 timed
runs, the fast path's inner query). Mean [min–max over the 3 builds],
[`results/index_builds.csv`](results/index_builds.csv),
[`results/index_params.csv`](results/index_params.csv):

| M | Build time | Index on disk | Recall@10, ef 20 | ef 40 | ef 80 | Median ms at ef 40 |
|---:|---:|---:|---|---|---|---:|
| 4 | 0.40 s | 18 MB | 0.727 [0.705–0.742] | 0.816 [0.812–0.823] | 0.873 | 0.63 |
| 8 | 0.97 s | 18–19 MB | 0.928 [0.922–0.935] | 0.964 [0.960–0.968] | 0.978 | 0.70 |
| **16** | 3.26 s | 19 MB | 0.973 [0.969–0.978] | **0.987 [0.986–0.987]** | 0.993 | 0.82 |
| 32 | 11.88 s | 22 MB | 0.991 [0.987–0.996] | 0.996 [0.994–0.999] | 1.000 | 0.90 |

![Recall@10 and latency vs mhnsw_ef_search, one line per M, band = min to max over 3 builds](docs/index_params.png)

- **We use M=16 with `ef_search` 40:** recall 0.987 at 0.82 ms. At this size, a larger
  M or `ef_search` buys recall for little time; M=32 builds 3.6x slower.
- **Builds differ.** The same vectors and settings give a different graph each time
  (M=4, ef 20: 0.705 to 0.742). One build is not enough to compare settings.
- **The index is mostly the vectors:** 18 MB at M=4, 22 MB at M=32.
- **Recall rises after the build, without writes.** Each build was measured right
  after it was built and again after all 12 builds: all 12 were higher the second time
  (M=8: 0.887 → 0.928 mean). It also happens with the larger cache. We have not found
  the cause.

**The cache size matters for recall, not only for speed.** MariaDB keeps the index
graph in a cache of `mhnsw_max_cache_size` bytes, 16 MB by default; our M=16 index is
19 MB. The same procedure with 16 MB and with 64 MB (1 build each,
[`results/index_params_cache16.csv`](results/index_params_cache16.csv),
[`results/index_params_cache64.csv`](results/index_params_cache64.csv)):

| | 16 MB cache | 64 MB cache |
|---|---|---|
| M=32, ef 160: median / p95 | 1.66 / 11.37 ms | 1.15 / 1.43 ms |
| M=32, ef 320: median / p95 | 3.40 / 18.07 ms | 1.30 / 1.65 ms |
| M=16, ef 320: p95 | 5.51 ms | 1.35 ms |

On the main index (M=16, ef 40), with the 16 MB cache and other queries running
between the searches, the fast path's overlap with exact search was 0.876 at 3.0 ms;
with the cache at 64 MB it is 0.996 at 2.1 ms (`results/fast_path.csv` in commits
3923843 and 0b9f6b0). So `compose.yaml` starts MariaDB with
`--mhnsw-max-cache-size=67108864`. **Make this cache larger than the index.**

## Embedding model: bge-small vs MiniLM

The project started with sentence-transformers/all-MiniLM-L6-v2 and switched to
BAAI/bge-small-en-v1.5 after this comparison. Both give 384 numbers and use the same
tokenizer, so they were compared on the same 10,417 chunks, with the same index
options and the same queries ([`src/compare_models.py`](src/compare_models.py) keeps
MiniLM's vectors in its own temporary table).
[`results/model_comparison.csv`](results/model_comparison.csv), chunk level:

| Question group (n) | MiniLM hit@5 | bge hit@5 | MiniLM MRR | bge MRR |
|---|---:|---:|---:|---:|
| all answerable (96) | 0.67 | **0.77** | 0.46 | **0.61** |
| named (17) | 0.82 | **0.94** | 0.65 | **0.82** |
| unnamed (37) | 0.68 | **0.73** | 0.40 | **0.60** |
| reworded (17) | 0.24 | **0.59** | 0.16 | **0.40** |
| cross_article (13) | **1.00** | 0.92 | **0.68** | 0.67 |
| filtered (12) | 0.67 | **0.75** | 0.54 | **0.62** |

| Cost (CPU, Apple M4), [`results/model_comparison_timing.csv`](results/model_comparison_timing.csv) | MiniLM | bge |
|---|---:|---:|
| Embed all 10,417 chunks | 82.7 s (126 chunks/s) | 165.9 s (63 chunks/s) |
| Embed one question, median / p95 | 6.10 / 6.84 ms | 11.53 / 12.73 ms |
| Database search, median / p95 | 1.97 / 5.64 ms | 2.85 / 5.82 ms |

![Chunk hit@5 and MRR per question group, MiniLM vs bge-small](docs/model_comparison.png)

bge is much better when the question uses other words than the article (reworded:
0.24 → 0.59) and costs about 5 ms more per question. The 13 cross-article questions
are too few to call the small drop there a real difference.

## Transactions and foreign keys

A vector is a column in an ordinary InnoDB row, so transactions and foreign keys apply
to it. [`src/demo_transactions.py`](src/demo_transactions.py) shows this with one
temporary article that it removes at the end
([`results/demo_transactions.txt`](results/demo_transactions.txt)):

```text
1. INSERT a chunk with its vector, then ROLLBACK
  same session, before COMMIT:
    1. Demo article (temporary, demo_transactions.py)  (distance 0.289)
    2. Comet nucleus  (distance 0.344)
  second session, same moment:
    1. Comet nucleus  (distance 0.344)
  ROLLBACK
  after ROLLBACK:
    1. Comet nucleus  (distance 0.344)
  a top-10 search after ROLLBACK returns 10 rows (no stale index entry)

2. ON DELETE RESTRICT and the correct delete order
  DELETE FROM articles WHERE id = ...  (chunks still exist)
  -> blocked, error 1451: Cannot delete or update a parent row: a foreign key constraint fails ...
  correct order, in one transaction:
    DELETE FROM chunks WHERE article_id = ...  -> 1 row(s)
    DELETE FROM articles WHERE id = ...  -> 1 row(s)
    COMMIT
End: counts equal the start
```

An uncommitted vector is visible to its own session only; after `ROLLBACK` the index
has no stale entry; an article that still has chunks cannot be deleted.

## Two MariaDB bugs we found

Both reproduce with a few rows in pure SQL on **11.8.9, 12.3.3 and 13.0.2**
(`bash scripts/repro_versions.sh` runs them in throwaway containers; outputs in
[`results/repro/`](results/repro/)). Drafts for the MariaDB Jira are in
[`docs/MDEV-draft.md`](docs/MDEV-draft.md).

**1. `ON DELETE CASCADE` leaves stale entries in the vector index**
([MDEV-41227](https://jira.mariadb.org/browse/MDEV-41227), already reported and
confirmed; our draft adds new facts). Script:
[`sql/repro_cascade_vector_index.sql`](sql/repro_cascade_vector_index.sql). With 4 child
rows, deleting one parent cascades to 2 of them; afterwards:

```text
| 1. after cascade delete | rows_left 2 | index_search 0 | exact_search 2 |
ERROR 1062 (23000): Duplicate entry '1' for key 'PRIMARY'    <- re-inserting a deleted id
after OPTIMIZE TABLE: index_search 0;  after ALTER TABLE ... FORCE: index_search 0
after DROP INDEX + ADD VECTOR INDEX: correct.  A direct DELETE of the same rows: correct.
```

In this project it showed up as 6 of 102 searches returning 0 to 5 rows instead of 10,
after 4 articles were removed. It also breaks writes (the deleted id cannot be inserted
again), and it is not specific to cosine distance. Our workaround is the `RESTRICT`
foreign key and deleting chunks first.

**2. Replacing a foreign key in one `ALTER` is not atomic on a table with a vector
index.** Script: [`sql/repro_alter_fk_vector_index.sql`](sql/repro_alter_fk_vector_index.sql).
`ALTER TABLE t DROP FOREIGN KEY fk_old, ADD CONSTRAINT fk_new FOREIGN KEY ...` fails
with errno 152 **and leaves the table with no foreign key at all**; the same `ALTER`
works on the same table without the vector index. We found it while moving `chunks`
from `CASCADE` to `RESTRICT`
([`sql/migrations/001_chunks_fk_restrict.sql`](sql/migrations/001_chunks_fk_restrict.sql)
now uses two statements). We found no existing report; related:
[MDEV-35241](https://jira.mariadb.org/browse/MDEV-35241).

## Native vectors vs a separate vector store

What keeping the vectors in MariaDB gave us that a separate vector database would not:

- **Filters and joins in the same statement.** Category, length, edit date and
  "linked from" are ordinary SQL over ordinary tables (`EXISTS`, `IN (SELECT ...)`,
  joins), not metadata copied into a vector store and kept in sync. The optimizer
  even switches to an exact scan when a filter is selective, so filtered searches
  never came back short ([above](#filters-and-the-vector-index)).
- **One transaction for text, metadata and vector.** A chunk and its vector commit or
  roll back together; search never sees a vector without its text, and there is no
  sync job that can fail.
- **Referential integrity.** A foreign key stops an article from being deleted while
  its chunks exist.
- **Hybrid search without a second system.** `FULLTEXT` and the vector index, fused in
  one SQL statement.
- **One thing to run, back up and inspect:** `EXPLAIN`, `ANALYZE TABLE`,
  `SHOW CREATE TABLE`, one container, one backup.

When **not** to use it, from what we saw:

- **Deletes through `ON DELETE CASCADE`** damage the index on every version we tried
  (bug 1). Design around it.
- **Filtered searches are exact scans of the matching rows.** That is fast and correct
  for thousands of matching chunks; for filters that match millions of rows, a store
  with filter-aware approximate search may scale better. We did not measure that.
- **The index cache must hold the index**, or recall and worst-case latency suffer; at
  much larger collections this is a real memory cost.
- **Very large collections or high query rates** that need search to scale separately
  from the transactional database: we measured 10,417 vectors on one machine and
  nothing about scale.

## What these measurements do not show

- **No answers are generated.** We measure retrieval only; `rag.py` builds the prompt
  but calls no model.
- **The labels are AI-drafted and not checked by a person** ([method](#method)).
  Groups have 12 to 37 questions, so differences of a few points are within noise
  (see the [95% intervals](#results)).
- **One machine, one evaluation run**: an Apple M4 laptop with MariaDB in Docker
  ([environment](#environment)). Latency is single-client, with warm caches, the
  database call only: no concurrency, no cold start, no network.
- **One corpus at one size** (291 astronomy articles, 10,417 chunks). Recall and
  latency at 100x the size are unknown.
- **No chunking study:** 120/25 words was chosen, not tuned.
- **Write cost** (index maintenance under a steady insert or update load) is not
  measured.
- **The "recall rises later" effect is unexplained**; it may come from how we measure.

## Reproduce every number

```bash
bash scripts/setup.sh                     # the database, as in the quick start
bash scripts/run_experiments.sh           # every CSV in results/ and chart in docs/ (26 min)
bash scripts/run_experiments.sh --quick   # without the 17-minute filter experiment
                                          # and the other MariaDB versions
```

Each experiment creates and drops its own tables; the main tables are only read (the
transaction demo adds one temporary article and removes it). The index health check
alone: `python src/check_vector_index.py` (exit code 1 if any search comes back
short).

**Tests:** `python -m pip install -r requirements-test.txt` (pytest is not in
`requirements.txt`), then `python -m pytest` runs 23 unit tests (chunking; every SQL builder: each
filter, combined filters, unknown filters rejected, placeholders match parameters, the
fast path, hybrid). With a MariaDB test database it also runs 8 integration tests
([`tests/test_integration.py`](tests/test_integration.py): schema load, import of a
5-article fixture with precomputed vectors, vector search returns k rows and the right
article, category and linked-from filters, `RESTRICT` blocks the delete). The
integration test never reads `.env` and refuses a database that already has tables:

```bash
docker run -d --rm --name wikitest -p 127.0.0.1:3399:3306 \
  -e MARIADB_ROOT_PASSWORD=root -e MARIADB_DATABASE=wikitest \
  -e MARIADB_USER=test -e MARIADB_PASSWORD=test \
  mariadb:11.8.9@sha256:6a4b3c20cffebc8b2d9248924f6a63285176c15a532b8e4840b8804e1c2c0443
# wait until MariaDB accepts connections (about 10 s)
until docker exec wikitest healthcheck.sh --connect --innodb_initialized; do sleep 2; done
TEST_DB_HOST=127.0.0.1 TEST_DB_PORT=3399 TEST_DB_USER=test \
  TEST_DB_PASSWORD=test TEST_DB_NAME=wikitest python -m pytest
docker rm -f wikitest
```

CI ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) runs all 31 tests on
every push, against the pinned `mariadb:11.8.9` image and without the embedding model.

## Environment

From [`results/environment.json`](results/environment.json):

- MariaDB `11.8.9-MariaDB-ubu2404`, image
  `mariadb:11.8.9@sha256:6a4b3c20cffebc8b2d9248924f6a63285176c15a532b8e4840b8804e1c2c0443`
  (Docker Hub has since rebuilt the `11.8.9` tag, so the digest is pinned);
  `mhnsw_ef_search=40` (per session), `mhnsw_max_cache_size=67108864`; index `M=16`,
  cosine.
- Apple M4, 16 GB RAM, macOS 26.1; Docker VM with 10 CPUs and 7.7 GB of memory.
- Python 3.12.10; BAAI/bge-small-en-v1.5 on the CPU; packages pinned in
  [`requirements.txt`](requirements.txt).
- Corpus: 291 articles, 10,417 chunks; revisions pinned in `data/articles.json`.

## Repository layout

```text
compose.yaml                MariaDB 11.8.9 (pinned digest, 64 MB vector index cache)
sql/schema.sql              the tables (loaded on first start)
sql/migrations/             changes for databases created earlier, with the reasons
sql/examples/queries.sql    copy-paste vector, filtered, linked-from and hybrid SQL
sql/repro_*.sql             the two MariaDB bug reproductions
scripts/setup.sh            one command: MariaDB -> import -> chunk -> embed -> store
scripts/run_experiments.sh  regenerates results/ and docs/
scripts/repro_versions.sh   the bug reproductions on several MariaDB versions
src/search.py               the search: SQL builders, filters, fast path, hybrid, CLI
src/embedding_model.py      the model name and query prefix
src/fetch_articles.py, import_articles.py, chunk_articles.py, embed_chunks.py,
    import_chunks.py        the ingest stages
src/evaluate_search.py, measure_fast_path.py, experiment_*.py, compare_models.py,
    check_vector_index.py, demo_transactions.py   measurements and demos
src/plot_evaluation.py      the charts in docs/
data/                       article titles, pinned articles, evaluation questions
results/                    every measured number (CSV and TXT)
tests/                      unit and integration tests, fixture
docs/                       charts, MariaDB Jira drafts
```

## Team

<!-- TODO: team names and roles -->
- TODO: name, role
- TODO: name, role

Built with help from Claude (Anthropic), an AI assistant, which wrote much of the
code, the measurements and the evaluation question drafts under the team's direction.
