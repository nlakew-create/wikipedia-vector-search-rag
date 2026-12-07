A project for area 4, "Vector search and RAG, natively" for the [MariaDB student database projects, 2026-09](https://mariadb.org/bachelor_hackathon_2026-09/).

# Wikipedia astronomy search, natively in MariaDB

We built semantic search over 291 Wikipedia astronomy articles, split into 10,417
text chunks. Everything lives in MariaDB 11.8. Each chunk row holds its text and its
384-number embedding, in the same InnoDB database as the article tables, under one
`VECTOR INDEX`. A single SQL statement ranks chunks by `VEC_DISTANCE_COSINE`, filters
them with ordinary SQL (category, length, edit date, links from another article) and
joins back to the articles.

Then we measured how well it works and where it breaks. The headline results
below are backed by files in [`results/`](results/).
[`scripts/run_experiments.sh`](scripts/run_experiments.sh) reruns the main
experiments with the current evaluator. Two older records are kept for reference:
[`fast_path_cache16.csv`](results/fast_path_cache16.csv) (measured before we raised
the index cache) and [`fresh_clone_check.txt`](results/fresh_clone_check.txt). Two
small numbers in the text come from earlier in the project, and we say so where they
appear: the 73 ms text-parsing case and the 6 short searches caused by bug 1.

What we found:

| Finding | Result |
| --- | --- |
| Answer chunk in the top 5, 96 answerable questions | 0.77 vector, 0.78 hybrid (vector + FULLTEXT), 0.57 FULLTEXT alone |
| HNSW index vs exact search, recall@10 | 0.996 over all 102 questions (each build differs: a fresh clone gave [0.975](results/fresh_clone_check.txt)) |
| Database time per search, median / p95 | 2.2 / 3.4 ms (exact scan: 7.0 / 7.5 ms) |
| SQL filters, on the 12 filtered questions | answer chunk in the top 5: 0.58 without the filter, 0.75 with it |
| bge-small vs all-MiniLM-L6-v2 (same chunks, same index) | top 5: 0.67 → 0.77; reworded questions 0.24 → 0.59 |
| Vector index cache smaller than the index | lower recall (0.876 vs 0.996) and up to 11x slower p95 |
| Two MariaDB bugs, reproduced on 11.8.9, 12.3.3 and 13.0.2 | [`ON DELETE CASCADE` leaves stale vector index entries](#two-mariadb-bugs-we-found) (MDEV-41227); replacing a foreign key in one `ALTER` on a table with a vector index is not atomic |

We developed and measured everything on MariaDB 11.8.9, Docker image
`mariadb:11.8.9@sha256:6a4b3c20cffebc8b2d9248924f6a63285176c15a532b8e4840b8804e1c2c0443`
(pinned in [`compose.yaml`](compose.yaml) and in CI).

## Try one search

After the [quick start](#quick-start) loads the corpus, run:

```bash
python src/search.py "Which moons may have liquid water under the ice?" --category "Moons of Jupiter" --limit 3
```

Look for passages from **Galilean moons** and **Europa (moon)** among the top
results. The category is applied in MariaDB in the same SQL statement that
ranks the chunks by cosine distance. Add `--show-sql --explain` to see the
statement and the plan MariaDB chose.

## Contents

- [Quick start](#quick-start)
  - [Web interface](#web-interface)
  - [Troubleshooting](#troubleshooting)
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

You need Git, Docker with Compose, and Python 3.12. Run the commands in Bash
on Linux or macOS. On Windows, use Bash inside WSL 2 with Docker Desktop
integration enabled for your distribution. Install Python and create the
virtual environment inside WSL rather than reusing a Windows virtual
environment. If `python3 --version` does not show 3.12, use `python3.12` to
create the virtual environment. The first run downloads the embedding model
and can take several minutes ([fresh-clone check](results/fresh_clone_check.txt)).

```bash
git clone https://github.com/nlakew-create/wikipedia-vector-search-rag.git
cd wikipedia-vector-search-rag
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env        # then replace all three password placeholders
bash scripts/setup.sh       # one command: MariaDB -> import -> chunk -> embed -> store
python src/search.py "Which moons may have liquid water under the ice?" --category "Moons of Jupiter"
```

`scripts/setup.sh` does the whole load:

1. It starts MariaDB with `docker compose up -d --wait`. On the first start, the tables
   are created from [`sql/schema.sql`](sql/schema.sql).
2. It imports the articles from the committed [`data/articles.json`](data/articles.json).
   The pinned articles need no download. (`--refetch` fetches the latest revisions.)
3. It splits the articles into chunks.
4. It embeds the chunks on the CPU. On an Apple M4 this took 166 s for 10,417 chunks
   ([`results/model_comparison_timing.csv`](results/model_comparison_timing.csv)). The
   first run also downloads the model: 138 MB, no account needed. The Hugging Face
   warning about "unauthenticated requests" is harmless.
5. It stores the chunks and vectors.

Each stage prints its time.

If you generated embeddings with an older checkout, rerun
`python src/chunk_articles.py` and `python src/embed_chunks.py` before
running `python src/import_chunks.py` again.

**Windows with Git Bash.** If you would rather not open a WSL terminal, Git Bash
(installed with Git for Windows) also works. Docker Desktop must be running before you
start. Use Python 3.12 (`winget install Python.Python.3.12`, then reopen the terminal).
From the repository folder, in Git Bash:

```bash
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements.txt
cp .env.example .env        # then replace all three password placeholders
bash scripts/setup.sh
```

Run `bash scripts/setup.sh` in Git Bash, not in PowerShell: PowerShell's `bash`
starts WSL, and fails with `execvpe(/bin/bash) failed` if no WSL Linux distribution
is installed.

If port 3306 is in use on your machine, set `DB_PORT` in `.env`. To run a second copy
next to an existing one, also set `COMPOSE_PROJECT_NAME=<another name>` in `.env`. The
copy then gets its own container and volume.

```text
$ python src/search.py "Which moons may have liquid water under the ice?" --category "Moons of Jupiter" --limit 3
1. Galilean moons  (distance 0.3111, lower is closer)
   https://en.wikipedia.org/wiki/Galilean_moons
   and smoothness of the surface have led to the hypothesis that a water ocean exists beneath it, ...
2. Europa (moon)  (distance 0.3161, lower is closer)
   ...
```

The search options can be combined: `--category`, `--title`, `--min-words`,
`--edited-after YYYY-MM-DD`, `--linked-from TITLE`, `--hybrid` (vector + FULLTEXT),
`--show-sql` (print the statement), `--explain` (print the query plan) and `--limit`.

`python src/rag.py` asks for a question and an optional article title. It runs the
same search and prints a prompt with numbered sources for an answer model. It does not
call a model.

`docker compose stop` stops MariaDB and keeps the data in the Docker volume.
`docker compose down -v` deletes the volume; `bash scripts/setup.sh` builds it again.

### Web interface

The same search runs as a small interactive app in the browser. There are four screens:

- **Explore:** a star map of the 291 articles.
- **Compare:** vector, hybrid and keyword search race on the same question.
- **Index Lab:** `ef_search`, k and the query plan, live.
- **Expeditions:** twelve challenges.

The design notes are in [`docs/ui-design.md`](docs/ui-design.md).

![The Explore screen: a question on the star map, with results](docs/web-ui.png#gh-light-mode-only)
![The Explore screen: a question on the star map, with results](docs/web-ui-dark.png#gh-dark-mode-only)

![An example question, the answers with their passages, Go further, and the Compare race](docs/web-ui-demo.gif)

**With Docker (the main way).** Load the data first (`bash scripts/setup.sh`, see Quick
start), set `WIKIREADER_PASSWORD` in `.env`, then:

```bash
docker compose up -d       # MariaDB and the app; the first build takes about 7 minutes
# open http://127.0.0.1:8000  (APP_PORT in .env to change it)
```

Compose runs a small setup container before starting the web app. It uses the
local MariaDB socket, with networking disabled. It binds the reader's password
hash through the database driver and grants `SELECT` on the four project tables.
The web app sees only the reader password. To rotate it, update `.env`, run
`bash sql/migrations/006_reader_user.sh`, then run `docker compose up -d app`
to restart the app with the new password.

Measured on an Apple M4 (Docker Desktop, 2026-11-17): the image is 2.14 GB on disk
(0.48 GB to download; most of it is PyTorch and the embedding model, which is baked in, so
the container needs no internet). From `docker compose up -d` to a ready app: 3.5 s in the original setup, before the reader setup container was added.
After 20 searches the app container uses about 383 MiB of memory. Median time of a vector
search through the API, for questions it has not seen before: 61 ms in Docker,
22 ms with `serve.py` directly on the Mac (the embedding runs on the CPU in both;
Linux in Docker Desktop is slower). Docker and `serve.py` return the same passages in the
same order; the distances can differ in the 7th decimal (float rounding between the two
PyTorch builds).

**Run the web process outside Docker (the database still runs in Docker).**
After Quick start, from the active `.venv`:

```bash
bash sql/migrations/006_reader_user.sh  # create or update the reader
python -m pip install -r requirements-web.txt
# In Bash, enter the same value as WIKIREADER_PASSWORD in .env when prompted.
read -rsp 'Reader password: ' reader_password
printf '\n'
MARIADB_USER=wikireader MARIADB_PASSWORD="$reader_password" python src/web/serve.py
unset reader_password
# open http://127.0.0.1:8000
```

The app connects as `wikireader`, a user that can only read. It refuses to start with an
account that can write. Start it with `src/web/serve.py`, not plain `uvicorn`: plain
uvicorn believes the `X-Forwarded-For` header from 127.0.0.1, so anyone could reset their
rate limit.

The limits are kept in memory, per process:
- 30 searches per minute per client address (a compare search counts 3);
- 2 searches at a time, plus 4 waiting;
- 10 s per search.

With several worker processes, each one counts on its own. All settings are listed at the
top of [`src/web/app.py`](src/web/app.py). `/api/live` says the process is up; `/api/ready`
also checks the database. Both services restart on their own after Docker restarts
(`restart: unless-stopped`); `docker compose stop` stops them.

The browser tests need a running app (with a higher `APP_RATE_LIMIT`, because they search
a lot) and `playwright-core`:
`APP_URL=http://127.0.0.1:8012 node --test tests/ui/app.test.mjs`.

### Troubleshooting

- **Docker data on an external drive.** On our demo Mac, Docker Desktop's disk image
  (Settings → Resources → Advanced → Disk image location) is on an external SanDisk
  drive. Plug the drive in before you start Docker. Without it, Docker cannot find its
  data, and MariaDB does not start.
- **Disk full.** If the Mac's disk fills up, Docker's virtual disk cannot grow, and
  MariaDB can stop with damaged helper files. On the next start it then says
  `Bad magic header in tc log`. Back up the volume first. Then rename `tc.log` in the
  volume (for example to `tc.log.bad`) and start again. Check the tables with
  `CHECK TABLE`. If they are not OK, run `docker compose down -v` and
  `bash scripts/setup.sh`.

- **Docker is not running (Windows).** `setup.sh` stops with `failed to connect to the
  docker API at npipe:////./pipe/dockerDesktopLinuxEngine`. Start Docker Desktop,
  wait until it reports that it is running, then run the script again.
- **`Unknown column` while importing after you update the code.** The Docker volume
  still holds an older schema. Run `docker compose down -v`, then
  `bash scripts/setup.sh`. This deletes the local database, which the script rebuilds.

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

Python only turns text into vectors and sends SQL. MariaDB does all the ranking,
filtering, joining and fusing. Each script does one stage and can be run again on its
own. The imports are upserts inside one transaction, so a failed run leaves the
database as it was.

Settings come from `.env` ([`src/db.py`](src/db.py)); the code holds no credentials.
Every value goes to MariaDB as a query parameter. The only text joined into SQL is
fixed fragments and table names chosen in the code.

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
| --- | --- |
| Chunks get their own table, and the vector sits in the same row as its text | An article is too long for one embedding, so we split it. With text and vector in one row, one `INSERT` writes both and one transaction keeps them together. A search gets the passage back without a second lookup. |
| Categories and links are tables, not columns | An article has many categories and many links. As indexed tables they work as filters inside the vector search (`EXISTS`, `IN (SELECT ...)`). A link stores the target title, because most linked pages are not in our collection. A join on `articles.title` finds the ones that are. |
| `chunks` → `articles` is `ON DELETE RESTRICT`, not `CASCADE` | Rows removed by an InnoDB cascade stay in MariaDB's vector index ([bug 1](#two-mariadb-bugs-we-found)). Searches then return too few rows, and the deleted ids cannot be inserted again. With `RESTRICT`, a forgotten chunk delete fails with error 1451 and the index stays intact. `import_articles.py` deletes the chunks first. Categories and links keep `CASCADE` because they have no vector index. |
| `VECTOR(384)`, `DISTANCE=cosine` | bge-small-en-v1.5 gives 384 numbers. We normalize the vectors, and the model was trained for cosine similarity. |
| `M=16` (graph links per node), `mhnsw_ef_search=40` | We measured 3 builds per setting ([index settings](#index-settings-m-ef_search-cache)): recall@10 0.987 at 0.82 ms. M=8 has lower recall and varies more between builds. M=32 takes 3.6x longer to build for +0.009 recall. `search.py` sets `ef_search` for every session. |
| `mhnsw_max_cache_size` = 64 MB (server option in `compose.yaml`) | Our index is 19 MB, and MariaDB's default cache is 16 MB. With the smaller cache we measured lower recall and much slower worst cases. |
| Embedding model BAAI/bge-small-en-v1.5 | It is the same size class as all-MiniLM-L6-v2 (384 numbers, runs on a CPU) but did better on our questions. The gap is largest when a question uses different words from the article ([comparison](#embedding-model-bge-small-vs-minilm)). Questions get bge's query prefix ([`src/embedding_model.py`](src/embedding_model.py)); passages do not. |
| Chunks of 120 words, 25 words overlap, at most 256 tokens | 120 words is about one paragraph. That is small enough for a chunk to be about one thing and large enough to hold an answer with some context. The overlap means a sentence that crosses a chunk boundary is whole in at least one chunk. 256 tokens was the limit of our first model. We kept it so the chunks are identical in every measurement (both models use the same tokenizer; bge reads up to 512). We picked these sizes and did not compare others. |
| `FULLTEXT` on `chunks.content` | This is the keyword baseline in the evaluation and the keyword half of hybrid search, in the same table and the same SQL. |
| `data/articles.json` committed, revisions pinned | Wikipedia changes every day. With the exact revisions in the repository, every reader gets the same 291 articles and 10,417 chunks, so the evaluation labels and these numbers still apply. |
| InnoDB, `utf8mb4` | We need transactions and foreign keys, and the article text contains many scripts and symbols. |

On disk ([`results/db_size.txt`](results/db_size.txt)) the database takes 109.5 MB.
The chunks table is 36.0 MB, the vector index 19.0 MB and the FULLTEXT index 24.2 MB.

The scripts in [`sql/migrations/`](sql/migrations/) bring a database created earlier
up to date. Each one says what it changes and why.

## Querying: copy-paste SQL

[`sql/examples/queries.sql`](sql/examples/queries.sql) runs in the plain `mariadb`
client, with no Python. It takes a stored chunk's vector as the query vector, so it
finds "passages like this one". `search.py` does the same with the vector of your
question. The output is in [`results/example_queries.txt`](results/example_queries.txt).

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

Example 4 in the file does hybrid search in one statement. A CTE takes the vector top
50 and the `FULLTEXT` top 50, each with its own `ORDER BY ... LIMIT`, numbers them with
`ROW_NUMBER()` and stacks them with `UNION ALL`. Reciprocal Rank Fusion then adds up
`1 / (60 + rank)` per chunk. We took k=60 from the RRF paper and did not tune it on our
questions. Example 5 is an `EXPLAIN`; it shows `key=idx_embedding` when the index is
used.

Four things we measured that matter for speed:

- Without filters, put the vector search in a derived table with its own `LIMIT`
  (example 1). In a join, `EXPLAIN` names the index, but MariaDB does as much work as
  an exact scan ([the fast path](#the-fast-path-hnsw-vs-exact)).
  
- With filters, keep `chunks` as the first table (`STRAIGHT_JOIN`). The vector index
  can only produce `ORDER BY ... LIMIT` for the first table of a join. With a plain
  `JOIN`, the optimizer started from `articles` and sorted every chunk.
  
- Send the query vector as binary, not as `VEC_FromText('[...]')`. When the index is
  not used, MariaDB parses that text again for every row. In an early measurement an
  exact scan of 2,203 chunks took 73 ms that way instead of 5 ms. `search.py` sends
  384 little-endian float32 numbers as a binary parameter.
  
- Run `ANALYZE TABLE` after bulk loads and `ALTER`s. After one index rebuild, InnoDB
  estimated 1 row for `chunks`, and the optimizer stopped using the vector index.
  `import_chunks.py` now runs it after every import.

## Evaluation

### Method

Questions. [`data/evaluation_questions.json`](data/evaluation_questions.json) holds
102 questions in six groups:

| Group | n | What it tests |
| --- | --- | --- |
| named | 17 | the article is named in the question |
| unnamed | 37 | the article is not named |
| reworded | 17 | key words replaced by other words |
| cross_article | 13 | the answer is in more than one article |
| filtered | 12 | a SQL filter is part of the question |
| unanswerable | 6 | the answer is not in the collection |

Labels. Each question lists the article(s) that answer it and a few answer phrases. A
chunk counts as relevant if it comes from an expected article and contains an answer
phrase. Every run matches the labels against the live chunks, and a label that matches
no chunk stops the evaluation. So a label cannot go stale without us noticing.

The questions and answers were drafted with AI help. Some answer phrases were
added after inspecting retrieved passages, as recorded in the question file.
All methods use the same labels, but the benchmark is not an independent holdout;
treat the scores as results on this corpus and question set.

Methods. We ran four methods on the same chunks:

- `vector_hnsw`: the production query of `search.py`
- `vector_exact`: `IGNORE INDEX`, so every distance is computed; this is the ground
  truth for the index
- `fulltext`: `MATCH ... AGAINST`, a keyword baseline
- `hybrid_rrf`: vector and keyword search fused with RRF

Metrics. hit@k is 1 if a relevant chunk is in the top k. MRR is 1 / the rank of the
first relevant chunk. We report both at chunk level and at article level, plus the
index's recall@10 against exact search.

Latency. Each query has one untimed warm-up and five timed runs. The archived
run used a fixed method order; fresh runs rotate which method starts for each
question and repeat. We time the database call (execute + fetch), report the
median and p95 over 510 samples per method, and time query embedding
separately. Model loading is excluded.

The script is [`src/evaluate_search.py`](src/evaluate_search.py). Every per-question
result is in [`results/eval_per_question.csv`](results/eval_per_question.csv), and the
machine and settings are in [`results/environment.json`](results/environment.json).

**Chunk Recall@10 correction (6 December 2026).** The archived
`eval_per_question.csv` and `eval_summary.csv` use a denominator capped at 10
for their `chunk_recall@10` column. The evaluator now divides by the total
number of labeled relevant chunks. Of the 102 benchmark questions, 22 had
more than 10 labeled relevant chunks.

The following corrected values use the **same archived search results**. We
recovered each original top-10 hit count from the archived ratio, then divided
by all labeled chunks for that question. The per-question calculations are in
[`results/eval_archived_standard_recall.csv`](results/eval_archived_standard_recall.csv),
with all 96 answerable questions for each method:

| Search method | Archived chunk Recall@10, corrected |
| --- | ---: |
| HNSW vector search | 0.4159 |
| Exact vector search | 0.4159 |
| Full-text search | 0.2996 |
| Hybrid search (RRF) | 0.4424 |

After Quick start, regenerate this derived CSV with
`python src/reconstruct_archived_recall.py --output /tmp/archived-recall.csv`.
This uses the generated chunk text and the committed archive. It does not rerun
searches. The archived timings and CSVs remain unchanged.

A separate rerun on Apple M2 reported 0.4159, 0.4159, 0.3048, and 0.4488,
respectively. Those are from a different run, whose raw output is not included.
Chunk hit rates and HNSW overlap with exact search use separate formulas.

To save a fresh evaluation alongside the archived results, choose a new
output directory after completing Quick start:

```bash
python src/evaluate_search.py --output-dir results/local-evaluation
```

This writes the per-question results, summaries, latency samples and run
metadata to that directory. The default still writes to `results/`, which
the plotting scripts read.

### Results

Answerable questions (96), [`results/eval_summary.csv`](results/eval_summary.csv):

| Method | Chunk hit@1 | Chunk hit@5 | Chunk hit@10 | Chunk MRR | Article hit@5 | Article MRR |
| --- | --- | --- | --- | --- | --- | --- |
| Vector (HNSW) | 0.49 | 0.77 | 0.85 | 0.61 | 0.84 | 0.70 |
| Vector (exact) | 0.49 | 0.77 | 0.85 | 0.61 | 0.84 | 0.70 |
| FULLTEXT | 0.24 | 0.57 | 0.67 | 0.37 | 0.79 | 0.54 |
| Hybrid (RRF) | 0.48 | **0.78** | **0.88** | 0.60 | **0.90** | **0.73** |

![Chunk hit@5 and MRR per question group for vector, FULLTEXT and hybrid search](docs/eval_quality.png)

| Question group (n) | Vector hit@5 | FULLTEXT hit@5 | Hybrid hit@5 |
| --- | --- | --- | --- |
| named (17) | **0.94** | 0.53 | 0.88 |
| unnamed (37) | 0.73 | 0.68 | **0.84** |
| reworded (17) | **0.59** | 0.35 | 0.53 |
| cross_article (13) | **0.92** | 0.46 | 0.85 |
| filtered (12) | 0.75 | 0.75 | 0.75 |

How sure can we be? We resampled the 96 answerable questions 10,000 times to get 95%
intervals ([`src/bootstrap_ci.py`](src/bootstrap_ci.py),
[`results/eval_confidence.csv`](results/eval_confidence.csv)):

| Chunk hit@5 | Value | 95% interval |
| --- | --- | --- |
| Vector (HNSW) | 0.771 | 0.688 – 0.854 |
| FULLTEXT | 0.573 | 0.469 – 0.667 |
| Hybrid (RRF) | 0.781 | 0.698 – 0.865 |
| Vector – FULLTEXT (paired) | +0.198 | +0.094 – +0.302 |
| Hybrid – vector (paired) | +0.010 | −0.073 – +0.094 |

Vector search beats keyword search: the whole interval of that difference is above 0. Hybrid and vector search we cannot tell apart with 96 questions: the interval
of their difference contains 0.

Per group, vector search beats keyword search everywhere except the filtered group,
where they tie. Hybrid helps most on unnamed questions, which often reuse the
article's own words. It also finds the right article more often (0.90 vs 0.84 in the
top 5), but at chunk level it is about equal to vector search alone.

The SQL filter pays off. On the 12 filtered questions, vector search puts the answer
chunk in the top 5 for 0.58 of them without the filter and for 0.75 with it.

HNSW and the exact scan tied on chunk hit@10 in this run. Their ranked results
were not identical: HNSW recovered 0.996 of the exact top 10 on average across
all 102 questions.

Latency, [`results/latency_summary.csv`](results/latency_summary.csv):

| Stage (510 samples) | Median ms | p95 ms |
| --- | --- | --- |
| Vector (HNSW) | 2.16 | 3.36 |
| Vector (exact) | 6.96 | 7.51 |
| FULLTEXT | 10.45 | 20.97 |
| Hybrid (RRF) | 12.06 | 20.73 |
| Embed the question (CPU, bge-small) | 9.61 | 10.69 |

![Latency per method, median and p95](docs/eval_latency.png)

Can a distance cut-off say "this is not in the collection"? Only partly. The best
chunk's median distance is 0.255 for the 84 unfiltered answerable questions and
0.364 for the six unanswerable questions. The smallest cut-off that keeps all 84
(0.372, rounded) rejects three of the six unanswerable ones
([`results/environment.json`](results/environment.json)). The 12 filtered questions
were left out because their filters change which passages can match. The other three
unanswerable questions are close to the collection's topic: the Mimas "Death Star"
crater, the discoverer of 433 Eros, and a walk on Mars. FULLTEXT returned rows for
all six.

![Best-chunk distance for unfiltered answerable and unanswerable questions](docs/eval_unanswerable.png)

## The fast path: HNSW vs exact

[`src/measure_fast_path.py`](src/measure_fast_path.py) runs all 102 questions without
their filters, 1 warm-up + 5 timed runs. Results are in
[`results/fast_path.csv`](results/fast_path.csv), plans in
[`results/fast_path_explain.txt`](results/fast_path_explain.txt):

| Form (LIMIT 5 / 10) | Median ms | p95 ms | Overlap with exact | Short results |
| --- | --- | --- | --- | --- |
| fast path: derived table with `LIMIT` (production, no filter) | 1.81 / 2.06 | 2.28 / 2.51 | 0.996 / 0.996 | 0 |
| joined: `chunks STRAIGHT_JOIN articles ... LIMIT` | 6.06 / 6.19 | 7.26 / 6.74 | 1.000 / 1.000 | 0 |
| exact: `IGNORE INDEX` | 6.54 / 6.74 | 7.07 / 7.25 | 1.000 / 1.000 | 0 |
| the 12 filtered questions, production path | 2.38 / 2.45 | 6.41 / 6.70 | 1.000 / 1.000 | 0 |

In the joined form, `EXPLAIN` lists `idx_embedding`. But the results are always the
exact top rows, and the time is close to the exact scan. The index gives the order,
not a shortcut. In a derived table, MariaDB runs the real approximate search and joins
only the few rows it returns. That is 3.3x faster and costs 0.4% of recall.

## Filters and the vector index

HNSW finds the nearest vectors first, and a `WHERE` filter is applied to what it
finds. With a selective filter, few of the nearest chunks pass, so in theory the
search can stop before `LIMIT` rows pass. We tested this.
[`src/experiment_filter_selectivity.py`](src/experiment_filter_selectivity.py) uses
every category and every article title as a filter (1,193 filters), with 20 questions
at `LIMIT` 10 and 50. That is 47,720 searches. Each one runs three ways: the normal
query, the same query with the index forced, and an exact scan as ground truth.
Results: [`results/filter_selectivity_summary.csv`](results/filter_selectivity_summary.csv).

| Chunks matching the filter | Searches | Normal query uses the index | Normal query short of rows | Index forced: short (LIMIT 10 / 50) | Index forced: recall (LIMIT 50) |
| --- | --- | --- | --- | --- | --- |
| 0–49 | 27,880 | 0% | 0% | 0.3% / 9.4% | 0.996 |
| 50–99 | 11,520 | 0% | 0% | 0% / 0% | 0.998 |
| 100–199 | 4,760 | 0% | 0% | 0% / 0% | 0.999 |
| 200–399 | 2,320 | 0% | 0% | 0% / 0% | 0.998 |
| 400–999 | 1,080 | 0% | 0% | 0% / 0% | 1.000 |
| 1000+ | 160 | 0% | 0% | 0% / 0% | 0.999 |

The optimizer protected us. With a category or title filter, it always started from
the filter side and computed the distance for every matching chunk. That is an exact
search, so the normal query never came back short and always matched the exact
result.

Forced onto the index, small filters do break. 938 of 41,900 forced searches came back
short, almost all of them at `LIMIT 50` with fewer than 50 matching chunks. Forcing
the index took `FORCE INDEX` plus `optimizer_switch='semijoin=off'` and
`join_cache_level=0`. Even then the optimizer avoided the index in 5,820 searches; we
left those out of the forced columns.

As a safety net, when a filtered search returns fewer rows than asked for, `search.py`
runs it once more as an exact scan and says so.

## Index settings: M, ef_search, cache

`M` (graph links per node) is fixed when the index is built. `mhnsw_ef_search`
(candidates kept during a search) can be set per session.
The archived run copied the 10,417 vectors into 12 tables (3 graphs per M),
then measured each index at each `ef_search`: 102 questions, 1 warm-up and 5
timed runs, using the fast path's inner query. The table shows the mean and
[min–max over the 3 builds], from [`results/index_builds.csv`](results/index_builds.csv)
and [`results/index_params.csv`](results/index_params.csv).

The [current runner](src/experiment_index_params.py) uses one scratch graph at a
time to avoid pressure from the other graphs on the shared index cache. It
measures recall immediately at ef 20 and again during that graph's sweep.
Use `python src/experiment_index_params.py --output-dir results/local-index`
to keep a new run separate. To reproduce the archived multi-graph timing
protocol, use the [runner at cbb6e81](https://github.com/nlakew-create/wikipedia-vector-search-rag/blob/cbb6e81e1d8314dab8b5b501936b81766c7c8cc0/src/experiment_index_params.py).

| M | Build time | Index on disk | Recall@10, ef 20 | ef 40 | ef 80 | Median ms at ef 40 |
| --- | --- | --- | --- | --- | --- | --- |
| 4 | 0.40 s | 18 MB | 0.727 [0.705–0.742] | 0.816 [0.812–0.823] | 0.873 | 0.63 |
| 8 | 0.97 s | 18–19 MB | 0.928 [0.922–0.935] | 0.964 [0.960–0.968] | 0.978 | 0.70 |
| 16 (ours) | 3.26 s | 19 MB | 0.973 [0.969–0.978] | 0.987 [0.986–0.987] | 0.993 | 0.82 |
| 32 | 11.88 s | 22 MB | 0.991 [0.987–0.996] | 0.996 [0.994–0.999] | 1.000 | 0.90 |

![Recall@10 and latency vs mhnsw_ef_search, one line per M, band = min to max over 3 builds](docs/index_params.png)

We use M=16 with `ef_search` 40: recall 0.987 at 0.82 ms. At this size, a larger M or
`ef_search` buys recall for little search time, but M=32 takes 3.6x longer to build.

Builds differ. The same vectors and settings give a different graph each time; at
M=4 and ef 20, recall ranged from 0.705 to 0.742. One build is not enough to compare
settings.

The index is mostly the vectors: 18 MB at M=4 and 22 MB at M=32.

In the archived experiment, recall rose after the build, with no writes in between. We measured each build
right after building it and again after all 12 builds. All 12 were higher the second
time (M=8: 0.887 → 0.928 mean). It happens with the larger cache too. We have not
found the cause.

The cache size changes recall, not only speed. MariaDB keeps the index graph in a
cache of `mhnsw_max_cache_size` bytes, 16 MB by default, and our M=16 index is 19 MB.
We ran the same procedure with a 16 MB and a 64 MB cache, 1 build each
([`results/index_params_cache16.csv`](results/index_params_cache16.csv),
[`results/index_params_cache64.csv`](results/index_params_cache64.csv)):

| Setting and timing | 16 MB cache | 64 MB cache |
| --- | --- | --- |
| M=32, ef 160: median / p95 | 1.66 / 11.37 ms | 1.15 / 1.43 ms |
| M=32, ef 320: median / p95 | 3.40 / 18.07 ms | 1.30 / 1.65 ms |
| M=16, ef 320: p95 | 5.51 ms | 1.35 ms |

On the main index (M=16, ef 40), with the 16 MB cache and other queries running
between the searches, the fast path's overlap with exact search was 0.876 at 3.0 ms
([`results/fast_path_cache16.csv`](results/fast_path_cache16.csv), kept from before
the change). With the cache at 64 MB it is 0.996 at 2.1 ms
([`results/fast_path.csv`](results/fast_path.csv)). That is why `compose.yaml` starts
MariaDB with `--mhnsw-max-cache-size=67108864`. Our advice: make this cache larger
than the index.

## Embedding model: bge-small vs MiniLM

We started with sentence-transformers/all-MiniLM-L6-v2 and switched to
BAAI/bge-small-en-v1.5 after this comparison. Both give 384 numbers and use the same
tokenizer, so we compared them on the same 10,417 chunks, with the same index options
and the same queries. [`src/compare_models.py`](src/compare_models.py) keeps MiniLM's
vectors in its own temporary table. Chunk-level results,
[`results/model_comparison.csv`](results/model_comparison.csv):

| Question group (n) | MiniLM hit@5 | bge hit@5 | MiniLM MRR | bge MRR |
| --- | --- | --- | --- | --- |
| all answerable (96) | 0.67 | **0.77** | 0.46 | **0.61** |
| named (17) | 0.82 | **0.94** | 0.65 | **0.82** |
| unnamed (37) | 0.68 | **0.73** | 0.40 | **0.60** |
| reworded (17) | 0.24 | **0.59** | 0.16 | **0.40** |
| cross_article (13) | **1.00** | 0.92 | **0.68** | 0.67 |
| filtered (12) | 0.67 | **0.75** | 0.54 | **0.62** |

| Cost (CPU, Apple M4), [`results/model_comparison_timing.csv`](results/model_comparison_timing.csv) | MiniLM | bge |
| --- | --- | --- |
| Embed all 10,417 chunks | 82.7 s (126 chunks/s) | 165.9 s (63 chunks/s) |
| Embed one question, median / p95 | 6.10 / 6.84 ms | 11.53 / 12.73 ms |
| Database search, median / p95 | 1.97 / 5.64 ms | 2.85 / 5.82 ms |

![Chunk hit@5 and MRR per question group, MiniLM vs bge-small](docs/model_comparison.png)

bge is much better when the question uses different words from the article (reworded:
0.24 → 0.59). It costs about 5 ms more per question. There are only 13 cross-article
questions, too few to call the small drop there a real difference.

## Transactions and foreign keys

A vector is a column in an ordinary InnoDB row, so transactions and foreign keys apply
to it. [`src/demo_transactions.py`](src/demo_transactions.py) shows this with one
temporary article, which it removes at the end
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

Before `COMMIT`, only the session that inserted the vector can find it. After
`ROLLBACK`, the index has no stale entry. And an article that still has chunks cannot
be deleted.

## Two MariaDB bugs we found

Both bugs reproduce in pure SQL, with a few rows, on 11.8.9, 12.3.3 and 13.0.2.
`bash scripts/repro_versions.sh` runs them in throwaway containers and writes the
output to [`results/repro/`](results/repro/). Our drafts for the MariaDB Jira are in
[`docs/MDEV-draft.md`](docs/MDEV-draft.md).

### 1. `ON DELETE CASCADE` leaves stale entries in the vector index

This one is [MDEV-41227](https://jira.mariadb.org/browse/MDEV-41227), already reported
and confirmed; our draft adds new facts. Script:
[`sql/repro_cascade_vector_index.sql`](sql/repro_cascade_vector_index.sql). It makes 4
child rows and deletes one parent, which cascades to 2 of them. Afterwards:

```text
| 1. after cascade delete | rows_left 2 | index_search 0 | exact_search 2 |
ERROR 1062 (23000): Duplicate entry '1' for key 'PRIMARY'    <- re-inserting a deleted id
after OPTIMIZE TABLE: index_search 0;  after ALTER TABLE ... FORCE: index_search 0
after DROP INDEX + ADD VECTOR INDEX: correct.  A direct DELETE of the same rows: correct.
```

In our project it showed up after we removed 4 articles: 6 of 102 searches returned 0
to 5 rows instead of 10. It also breaks writes, because the deleted id cannot be
inserted again. It is not specific to cosine distance. We work around it with the
`RESTRICT` foreign key and by deleting chunks first.

### 2. Replacing a foreign key in one `ALTER` is not atomic on a table with a vector index

Script: [`sql/repro_alter_fk_vector_index.sql`](sql/repro_alter_fk_vector_index.sql).
`ALTER TABLE t DROP FOREIGN KEY fk_old, ADD CONSTRAINT fk_new FOREIGN KEY ...` fails
with errno 152, and it leaves the table with no foreign key at all. The same `ALTER`
works on the same table without the vector index. We hit it while moving `chunks` from
`CASCADE` to `RESTRICT`; [`sql/migrations/001_chunks_fk_restrict.sql`](sql/migrations/001_chunks_fk_restrict.sql)
now uses two statements. We found no existing report. A related one is
[MDEV-35241](https://jira.mariadb.org/browse/MDEV-35241).

## Native vectors vs a separate vector store

Keeping the vectors in MariaDB gave us things a separate vector database would not:

| What | How it showed up here |
| --- | --- |
| Filters and joins in the same statement | Category, length, edit date and "linked from" are plain SQL over plain tables (`EXISTS`, `IN (SELECT ...)`, joins). We did not copy metadata into a vector store and keep it in sync. The optimizer even switched to an exact scan for selective filters, so filtered searches never came back short ([above](#filters-and-the-vector-index)). |
| One transaction for text, metadata and vector | A chunk and its vector commit or roll back together. Search never sees a vector without its text, and there is no sync job to fail. |
| Referential integrity | A foreign key stops an article from being deleted while it still has chunks. |
| Hybrid search without a second system | `FULLTEXT` and the vector index are fused in one SQL statement. |
| One system to run and inspect | `EXPLAIN`, `ANALYZE TABLE` and `SHOW CREATE TABLE` work on the vectors too. One container, one backup. |

There are also cases where we would not use it:

- If you delete through `ON DELETE CASCADE`. It damaged the index on every version we
  tried (bug 1), so you have to design around it.
  
- If filters match millions of rows. Filtered searches here are exact scans of the
  matching rows. That is fast and correct for thousands of chunks. A store with
  filter-aware approximate search may scale better for much larger filters; we did
  not measure that.
  
- If the index cache cannot hold the index. Recall and worst-case latency then suffer,
  and for much larger collections that is a real memory cost.
  
- If search must scale separately from the transactional database, for very large
  collections or high query rates. We measured 10,417 vectors on one machine and
  nothing about scale.

## What these measurements do not show

- No answers are generated. We measure retrieval only. `rag.py` builds the prompt but
  calls no model.
  
- The test questions and answers were drafted with AI help ([method](#method)).
  The groups have 12 to 37 questions, so differences of a few points are within noise
  (see the [95% intervals](#results)).
  
- Everything ran on one machine, in one evaluation run: an Apple M4 laptop with
  MariaDB in Docker ([environment](#environment)). Latency is for a single client with
  warm caches and covers the database call only. We did not test concurrency, cold
  starts or a network in between.
  
- We used one corpus at one size (291 astronomy articles, 10,417 chunks). We do not
  know recall or latency at 100x the size.
  
- We did not study chunking. 120/25 words was a choice, not a tuned value.
  
- We did not measure write cost: index maintenance under a steady insert or update
  load.
  
- We cannot explain the "recall rises later" effect. It may come from how we measure.

## Reproduce every number

```bash
bash scripts/setup.sh                     # the database, as in the quick start
bash scripts/run_experiments.sh           # regenerate experiment outputs (about 26 min)
bash scripts/run_experiments.sh --quick   # without the 17-minute filter experiment
                                          # and the other MariaDB versions
```

Run the suite in a separate checkout if you want to keep the archived CSVs and
charts: the scripts overwrite their outputs, and a rebuilt vector index can
produce different results. Temporary tables created by the experiments are
dropped afterward; the main tables are read-only during measurement. The
one exception is the transaction demo, which adds one temporary article and removes
it. To check only the index's health, run `python src/check_vector_index.py`; it exits
with code 1 if any search comes back short.

### Tests

pytest is not in `requirements.txt`. Install it with
`python -m pip install -r requirements-test.txt`. Then `python -m pytest` runs 115 unit
tests. 23 cover chunking and every SQL builder: each filter, combined filters,
rejected unknown filters, placeholders matching parameters, the fast path and hybrid
search. Two check the benchmark timing order and archived recall calculation.
90 test the web API with a fake database and a fake embedding
([`tests/webfakes.py`](tests/webfakes.py)): input checks, every mode, rate limits,
time limits, the read-only account check, error answers and the data version.

With a MariaDB test database, pytest also runs 14 integration tests
([`tests/test_integration.py`](tests/test_integration.py)). They load the schema,
import a 5-article fixture with precomputed vectors, and check that vector search
returns k rows and the right article, that the category and linked-from filters work,
and that `RESTRICT` blocks the delete. The integration test never reads `.env`, and it
refuses a database that already has tables:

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

CI ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) runs all 128 tests on
every push, against the pinned `mariadb:11.8.9` image and without the embedding model.

## Environment

From [`results/environment.json`](results/environment.json):

- MariaDB `11.8.9-MariaDB-ubu2404`, image
  `mariadb:11.8.9@sha256:6a4b3c20cffebc8b2d9248924f6a63285176c15a532b8e4840b8804e1c2c0443`.
  We pin the digest because Docker Hub has since rebuilt the `11.8.9` tag.
  `mhnsw_ef_search=40` (per session), `mhnsw_max_cache_size=67108864`; index `M=16`,
  cosine.
  
- Apple M4, 16 GB RAM, macOS 26.1; Docker VM with 10 CPUs and 7.7 GB of memory.
- Additional development and testing: MacBook Air (2022), Apple M2, 8 GB RAM, macOS Sonoma 14.8.7; Python 3.13. All 124 tests passed against the pinned MariaDB 11.8.9 test container on 5 December 2026.
- Python 3.12.10; BAAI/bge-small-en-v1.5 on the CPU; packages pinned in
  [`requirements.txt`](requirements.txt).
  
- Corpus: 291 articles, 10,417 chunks; revisions pinned in `data/articles.json`.

Fresh-clone verification on 5 December 2026 (Nathan Lakew, Apple M2):
`bash scripts/setup.sh` populated a separate database with 10,417 chunks
and 384-dimensional embeddings in 316 seconds. CLI and web searches worked.
Across 102 questions at k=10, no searches returned fewer than 10 rows;
mean overlap with exact search was 0.980. This check reused the installed
Python environment, cached model, and previously built Docker app image.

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
results/                    archived measurements and derived recall evidence
tests/                      unit and integration tests, fixture
docs/                       charts, MariaDB Jira drafts
```

## Team

- Hillary Ssemanda
- Kelly Ndungu
- Nahom Tesfaye
- Nathan Lakew

We built this with help from Claude, an AI assistant. Under our direction it
drafted the evaluation questions and answers from the extracted articles, ran
the tests as an external user would, drafted the CSV result files after the
runs, and made the charts from those CSV files.

## License

The project's original code is licensed under the [MIT License](LICENSE).
Wikipedia content retains its original licenses and attribution requirements;
it is not relicensed under MIT.
