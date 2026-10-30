A project for area 4, "Vector search and RAG, natively" for the [MariaDB student database projects, 2026-09](https://mariadb.org/bachelor_hackathon_2026-09/).

# mariadb-hackathon-2026

Semantic search over Wikipedia astronomy articles, stored and queried entirely
in MariaDB: the chunk text, the article metadata and the embedding vectors
live in the same database, and one SQL statement combines vector similarity
with ordinary filters (category, length, edit date, links).

Developed and measured on **MariaDB 11.8.9** (11.8 LTS). `compose.yaml` pins the
exact Docker image: `mariadb:11.8.9@sha256:6a4b3c20cffe…`. The two vector index
problems we found (see `sql/repro_*.sql`) also reproduce on 12.3.3 and 13.0.2.

## Quick start

With Docker Desktop running and the Python virtual environment active
(see the setup sections below):

```bash
cp .env.example .env      # then set both passwords in .env
bash scripts/setup.sh     # starts MariaDB, downloads, imports, chunks, embeds
python src/search.py "What are Saturn's rings made of?" --show-sql
```


## Required software

- Git — to download the repository and share code changes.
- Python 3.13 — to run the Python scripts.
- Docker Desktop — to run MariaDB locally.
- VS Code or another code editor — to edit project files.

MariaDB runs inside Docker, so a separate MariaDB installation is not needed.


## Get the project

Clone the repository:

```bash
git clone https://github.com/nlakew-create/mariadb-hackathon-2026.git
cd mariadb-hackathon-2026
```

## Set up Python

Install Python 3.13.

Open a terminal in the project folder and create a virtual environment:

```bash
python3 -m venv .venv
```

Activate it on macOS or Linux:

```bash
source .venv/bin/activate
```

Or on Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install the required Python packages:

```bash
python -m pip install -r requirements.txt
```

Repeat the activation step whenever you open a new terminal.
Run the installation command again when requirements.txt changes.


## Run MariaDB locally

1. Install and open Docker Desktop.
2. Copy the password template:

   ```bash
   cp .env.example .env
   ```

3. Open `.env` and replace both placeholders with your own passwords.
4. Start MariaDB:

   ```bash
   docker compose up -d
   ```

5. Check its status:

   ```bash
   docker compose ps
   ```

   Wait until the status includes `(healthy)`.

6. Connect to the database:

   ```bash
   docker compose exec mariadb mariadb -u wikiuser -p wikipedia
   ```

   Enter the password from `MARIADB_PASSWORD` when prompted.

7. Leave the database console:

   ```sql
   exit;
   ```

To stop MariaDB while keeping its data:

```bash
docker compose stop
```

Keep `.env` private. Never commit it to Git.

## Create the database tables

The tables are created automatically: `compose.yaml` mounts `sql/` into the
container, and MariaDB runs `sql/schema.sql` the first time the database
volume is created. Check them with:

```bash
docker compose exec mariadb mariadb -u wikiuser -p wikipedia -e "SHOW TABLES;"
```

Expected tables: `articles`, `article_categories`, `article_links`, `chunks`.

If you created the database before the schema last changed, the automatic
load does not run again. Delete the volume and start over (this removes the
stored data, which `bash scripts/setup.sh` rebuilds):

```bash
docker compose down -v
docker compose up -d --wait
```

## Download and import Wikipedia articles

Our initial collection contains 10 articles about the solar system.
The article titles are listed in `data/article_titles.txt`.

With the Python virtual environment active and dependencies installed:

1. Download the articles, with their categories and outgoing links:

   ```bash
   python src/fetch_articles.py
   ```

2. Start MariaDB:

   ```bash
   docker compose up -d
   ```

3. Import the articles:

   ```bash
   python src/import_articles.py
   ```

The download saves article text and metadata in `data/articles.json`.
The import stores articles in MariaDB and skips articles already stored.

## Split articles into chunks

After importing the articles, run:

```bash
python src/chunk_articles.py
```

This reads articles from MariaDB and saves chunks in `data/chunks.json`.
Each chunk contains up to 120 words, with 25 words repeated between
consecutive chunks to preserve context.

The initial 10 articles produced 908 chunks.


## Generate and import embeddings

We use [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5).
It produces 384-dimensional embeddings, matching our VECTOR(384) column.
The model name and its query prefix are set in one place,
`src/embedding_model.py`. bge expects the prefix
`Represent this sentence for searching relevant passages: ` in front of each
search question (not in front of the stored passages); `search.py` adds it.

Chunks contain up to 120 words with a 25-word overlap.
Chunks are shortened when necessary to fit 256 tokens.

### Why bge-small and not all-MiniLM-L6-v2

The project started with all-MiniLM-L6-v2. Both models give 384 numbers and
use the same tokenizer, so we compared them on the same 10,417 chunks, the same
HNSW settings (M=8, cosine) and the same 102 labelled questions
(`python src/compare_models.py`, which keeps the second model's vectors in a
separate table, `chunks_minilm`). Answerable questions, chunk level (a chunk
from the right article that contains an answer phrase):

| Question group (n)   | MiniLM hit@5 | bge hit@5 | MiniLM MRR | bge MRR |
|----------------------|-------------:|----------:|-----------:|--------:|
| all answerable (96)  | 0.67 | **0.77** | 0.46 | **0.61** |
| named (17)           | 0.82 | **0.94** | 0.65 | **0.82** |
| unnamed (37)         | 0.68 | **0.73** | 0.40 | **0.60** |
| reworded (17)        | 0.24 | **0.59** | 0.16 | **0.40** |
| cross_article (13)   | **1.00** | 0.92 | **0.68** | 0.67 |
| filtered (12)        | 0.67 | **0.75** | 0.54 | **0.62** |

| Cost (CPU, Apple M4)            | MiniLM | bge |
|---------------------------------|-------:|----:|
| embed all 10,417 chunks         | 88 s (119 chunks/s) | 248 s (42 chunks/s) |
| embed one question, median/p95  | 7.3 / 18.2 ms | 13.6 / 42.6 ms |
| database search, median/p95     | 5.1 / 10.6 ms | 5.1 / 12.2 ms |

![Chunk hit@5 and MRR per question group, MiniLM vs bge-small](docs/model_comparison.png)

bge is clearly better on questions that use different words from the article
("reworded": 0.24 to 0.59). It costs about 3x the time to embed the chunks
once and about 6 ms more per question. MariaDB's search time does not change:
same vector size, same index. 13 cross-article questions are too few to call
the small drop there a real difference.

With the virtual environment active, run:

```bash
python src/chunk_articles.py
python src/embed_chunks.py
python src/import_chunks.py
```

The first run downloads the model. Embeddings are generated locally
on the CPU in batches of 16 and normalized to unit length.

The generated data/embedded_chunks.json file is excluded from Git.
The import inserts new chunks and updates matching article/chunk pairs.

Verified: 908 chunks from 10 articles stored in MariaDB.

## Search the articles

With MariaDB running and the chunks and embeddings imported, run:

```bash
python src/search.py
```

Enter a question when prompted, for example:

- What are Saturn's rings made of?
- Why is Venus hotter than Mercury?

The script returns the five closest passages using cosine vector
distance, together with article titles and Wikipedia links.
Lower distances indicate closer matches; they are not confidence scores.

This retrieves source passages. It does not generate an answer.

### Hybrid search: vector similarity plus SQL filters

Every filter below is added to the same `SELECT` that ranks chunks by
`VEC_DISTANCE_COSINE`, so MariaDB does the semantic ranking, the relational
filtering and the join back to the article in one statement:

```bash
python src/search.py "Which moons may have liquid water?" --category "Moons of Jupiter"
python src/search.py "volcanic activity" --min-words 5000
python src/search.py "space probes" --edited-after 2026-01-01
python src/search.py "made of ice" --linked-from "Kuiper belt"
python src/search.py "made of ice" --linked-from "Kuiper belt" --show-sql   # print the SQL
```

`--show-sql` prints the exact statement and `--explain` prints the query
plan. For example:

```sql
SELECT c.id AS chunk_id, a.title, a.url, c.content,
       VEC_DISTANCE_COSINE(c.embedding, ?) AS distance
FROM chunks AS c
STRAIGHT_JOIN articles AS a ON a.id = c.article_id
WHERE a.title IN (SELECT l.target_title FROM article_links AS l
                  JOIN articles AS src ON src.id = l.article_id
                  WHERE src.title = ?)
ORDER BY VEC_DISTANCE_COSINE(c.embedding, ?)
LIMIT 5;
```

Two details matter for speed:

- `STRAIGHT_JOIN` keeps `chunks` as the first table. The vector index can
  only give `ORDER BY ... LIMIT` for the first table of a join. With a plain
  `JOIN`, the optimizer started from the small `articles` table and sorted
  every chunk (`EXPLAIN`: "Using filesort"); the index was never used.
- The question vector is sent as 384 raw float32 bytes, not as
  `VEC_FromText('[...]')`. When the index is not used, MariaDB parses that
  text again for every row: an exact scan of 2,203 chunks took 73 ms with
  text and 5 ms with the binary vector.

### The fast path: searches without filters

Without filters, `search.py` does not join first. It runs the vector search
alone on `chunks`, in a derived table with its own `LIMIT`, and joins only
those few rows to `articles`:

```sql
SELECT v.chunk_id, a.title, a.url, v.content, v.distance
FROM (SELECT id AS chunk_id, article_id, content,
             VEC_DISTANCE_COSINE(embedding, ?) AS distance
      FROM chunks
      ORDER BY VEC_DISTANCE_COSINE(embedding, ?)
      LIMIT 5) AS v
JOIN articles AS a ON a.id = v.article_id
ORDER BY v.distance;
```

`EXPLAIN` shows the vector index inside the derived table and a sort of only
5 rows outside it. With filters, `search.py` keeps the joined statement above
(the filters need the article columns), plus the exact fallback.
`python src/measure_fast_path.py` compares the forms on all 102 evaluation
questions (without their filters), 1 warm-up and 5 timed runs each, 10,417
chunks, bge-small vectors, `M=8`, `mhnsw_ef_search=20`
(`results/fast_path.csv`, plans in `results/fast_path_explain.txt`):

| Form (LIMIT 5 / 10)               | Median ms   | p95 ms      | Overlap with exact |
|-----------------------------------|-------------|-------------|--------------------|
| fast path (derived table)         | 1.66 / 1.84 | 2.91 / 2.64 | 0.967 / 0.963 |
| joined (`STRAIGHT_JOIN`), no filter | 5.31 / 5.59 | 5.93 / 6.18 | 1.000 / 1.000 |
| exact (`IGNORE INDEX`)            | 6.18 / 6.48 | 6.85 / 7.03 | 1.000 |

- The joined form also lists `idx_embedding` in `EXPLAIN`, but its results
  are always exactly the exact top rows, and it is almost as slow as the
  exact scan. MariaDB uses the index there for the order, not to skip work.
  The fast path is the real approximate (HNSW) search: about 3.3x faster,
  and it gives up some recall. On average 0.96 of the exact top 10 are found;
  the worst question got 2 of 10.
- No search came back short (0 of 204).
- The 12 questions with filters, on the filtered path: median 2.4–2.7 ms,
  overlap with exact 1.000 (the optimizer starts from the filter, see below).

### Index settings: M and mhnsw_ef_search

`M` is the number of graph links per node, fixed when the index is built.
`mhnsw_ef_search` is how many candidates a search keeps, and it can be changed
per session. `python src/experiment_index_params.py` builds the index on
copies of the 10,417 bge vectors (tables `exp_hnsw_*`, dropped at the end; the
main table is not touched), 3 times for each M, and measures every build at
every `ef_search` with the fast path's inner query (`SELECT id FROM t ORDER BY
VEC_DISTANCE_COSINE(...) LIMIT 10`), 102 questions, 1 warm-up + 5 timed runs
(`results/index_builds.csv`, `results/index_params.csv`).

![Recall@10 and latency vs mhnsw_ef_search, one line per M](docs/index_params.png)

| M | Build time | Index on disk | Recall@10 at ef 20, mean [min–max of 3 builds] | ef 40 | ef 80 | Median ms at ef 20 / 80 |
|---:|---:|---:|---|---|---|---|
| 4  | 0.5 s  | 18 MB | 0.768 [0.756–0.786] | 0.858 | 0.907 | 0.32 / 0.44 |
| 8  | 1.0 s  | 18 MB | 0.917 [0.888–0.936] | 0.955 | 0.975 | 0.43 / 0.51 |
| 16 | 3.3 s  | 19 MB | 0.958 [0.953–0.961] | 0.975 | 0.987 | 0.49 / 0.56 |
| 32 | 13.8 s | 22 MB | 0.970 [0.964–0.978] | 0.984 | 0.994 | 0.53 / 0.67 |

What we learned:

- **Builds differ.** The same vectors and the same settings give a different
  graph each time. At M=8 and the default `ef_search` 20, recall ranged from
  0.888 to 0.936 over 3 builds (at `ef_search` 10: 0.789 to 0.900). Larger M
  or larger `ef_search` makes the spread small (M=8, ef 80: 0.972–0.978).
  One measurement of one build is not enough to compare settings.
- **Recall changed over time without writes.** Each build was measured right
  after it was built and again after all 12 builds. All 12 were higher the
  second time (mean +0.03 at M=8). The main index showed the same: 0.883
  right after a rebuild, 0.963 about an hour later. We have not found the
  cause; `FLUSH TABLES` did not change it.
- **The index is mostly the vectors.** 18 MB at M=4 and 22 MB at M=32: M adds
  links, but each node also stores its 384-number vector.
- **M=32 gets slow at high `ef_search`** (median 1.8 ms at ef 160, p95 12 ms).
  Its index (22 MB) is larger than `mhnsw_max_cache_size` (16 MB), so
  probably parts of the graph are read again on each search. We did not
  prove this.
- **Two equal choices** reach recall 0.975 at about 0.5 ms: M=8 with
  `ef_search` 80, or M=16 with `ef_search` 40. The project keeps M=8 for now
  (decision pending).

### Filters and the vector index

An HNSW index finds the nearest vectors first and the `WHERE` filter is
applied to what it finds. With a selective filter, few of the nearest
chunks pass, so in theory the search can stop before `LIMIT` rows pass.
`python src/experiment_filter_selectivity.py` measures this: every category
and every article title as a filter (1,193 filters), 20 questions, `LIMIT`
10 and 50: 47,720 searches on 291 articles / 10,417 chunks (about 22
minutes). Each search runs three ways: the normal query, the same query
with the index forced, and an exact scan (`IGNORE INDEX`) as ground truth.

| Chunks matching the filter | Searches | Normal query uses the index | Normal query short of rows | Forced index short of rows (LIMIT 10 / 50) | Forced index recall (LIMIT 50) |
|---|---|---|---|---|---|
| 0–49 | 27,880 | 0% | 0% | 1% / 9% | 0.996 |
| 50–99 | 11,520 | 0% | 0% | 0% / 0% | 0.997 |
| 100–199 | 4,760 | 0% | 0% | 0% / 0% | 0.997 |
| 200–399 | 2,320 | 0% | 0% | 0% / 0% | 0.999 |
| 400–999 | 1,080 | 0% | 0% | 0% / 0% | 0.999 |
| 1000+ | 160 | 0% | 0% | 0% / 0% | 0.999 |

- The optimizer chooses the plan by cost. With a category or title filter
  it always started from the filter side (`article_categories` or the one
  article) and computed the distance for every matching chunk: an exact
  search. So the normal query never returned too few rows, and its results
  equal the exact scan. A filter on an `articles` column that matches most
  rows (for example `--min-words 1`) still uses the vector index.
- On the first 30 articles (2,203 chunks) the optimizer did use the index
  for wide category filters (38% of searches with 100–199 matching chunks,
  all with 200+); there, results differed from the exact top rows in 135
  of 1,240 indexed searches, by about one chunk (mean recall 0.9955).
- Worst case, index forced (`FORCE INDEX` alone is ignored; it also needs
  `optimizer_switch='semijoin=off'` and `join_cache_level=0`, and even then
  the optimizer avoided the index in 5,820 searches, which are left out):
  989 of 41,900 searches came back short. Most are filters with fewer than
  50 matching chunks at `LIMIT 50` (9%). A short result still had 94% of
  the rows on average (worst: 4 of 5). The index does not stop at
  `mhnsw_ef_search` (20) candidates; it keeps searching, but not perfectly.
- Safety net: if a filtered search returns fewer rows than `--limit`,
  `search.py` runs it once more as an exact scan and prints a note when
  that finds more rows.

Without arguments, the script asks for a question interactively.

The reusable search_articles(question, article_title="", limit=5)
function returns passages with chunk IDs, article IDs, titles,
source URLs, content, and cosine distances.

The terminal interface calls this function. The website and RAG
answer generator will also use it.

The embedding model is loaded once per Python process and reused.

### Transactions and foreign keys: vectors are ordinary rows

A chunk's vector is a column in the same InnoDB row as its text, so the
usual database guarantees apply to it. `python src/demo_transactions.py`
shows this with one temporary article that it removes at the end (full
output: `results/demo_transactions.txt`):

```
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
  DELETE FROM articles WHERE id = 969  (chunks still exist)
  -> blocked, error 1451: Cannot delete or update a parent row: a foreign key constraint fails ...
  correct order, in one transaction:
    DELETE FROM chunks WHERE article_id = 969  -> 1 row(s)
    DELETE FROM articles WHERE id = 969  -> 1 row(s)
    COMMIT
End: counts equal the start
```

- Before `COMMIT`, the new vector is visible to its own session and invisible
  to others (isolation). After `ROLLBACK`, the vector index has no stale entry.
- `chunks` uses `ON DELETE RESTRICT`, not `CASCADE`, because of a MariaDB bug:
  rows removed by a cascade stay in the vector index
  (`sql/repro_cascade_vector_index.sql`). So an article delete must remove its
  chunks first, which `import_articles.py` does.
- `python src/check_vector_index.py` after the demo: 0 of 102 searches
  short, overlap with exact search unchanged (0.963).

## Initial search evaluation

Run:

```bash
python src/evaluate_search.py
```

Questions and preliminary expected article labels are stored in
data/evaluation_questions.json.

Initial results on 10 articles and 908 chunks:
- Questions: 10
- Hit rate within the top 5 passages: 100%
- Mean expected-article recall within the top 5 passages: 100%
- Mean database request time: 78.4 ms
- Median search time, including query embedding: 88.6 ms

Model loading is excluded. Timings come from one local run and will vary.

These are development questions with preliminary article labels.
Article matches do not prove that retrieved passages answer the questions.
A larger collection and independently checked questions are still needed.

## Expanded collection

The collection now contains 30 astronomy articles and 2,202 embedded chunks.

Using the same 10 development questions:
- Hit rate within the top 5 passages: 100%
- Mean expected-article recall: 100%
- Mean database request time: 18.9 ms
- Median search time, including query embedding: 15.8 ms

These measurements come from one local run and exclude model loading.
Timing differences may reflect caching and system conditions.
Article matches do not establish answer accuracy.
The questions still primarily cover the original 10 articles.

## Prepare RAG context

Run:

```bash
python src/rag.py
```

Enter a question and an optional article title filter.

The script uses the shared search function to retrieve five passages
and prepares a prompt with numbered sources and citation instructions.

This step displays the prepared prompt. It does not call an answer
model or generate an answer yet.