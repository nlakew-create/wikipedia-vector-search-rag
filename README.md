A project for area 4, "Vector search and RAG, natively" for the [MariaDB student database projects, 2026-09](https://mariadb.org/bachelor_hackathon_2026-09/).

# mariadb-hackathon-2026

Semantic search over Wikipedia astronomy articles, stored and queried entirely
in MariaDB: the chunk text, the article metadata and the embedding vectors
live in the same database, and one SQL statement combines vector similarity
with ordinary filters (category, length, edit date, links).

Developed against **MariaDB 11.8 LTS** (Docker image `mariadb:11.8`).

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

We use sentence-transformers/all-MiniLM-L6-v2.
It produces 384-dimensional embeddings, matching our VECTOR(384) column.

Chunks contain up to 120 words with a 25-word overlap.
Chunks are shortened when necessary to fit the model's 256-token limit.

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

`--show-sql` prints the exact statement, for example:

```sql
SELECT c.id AS chunk_id, a.title, a.url, c.content,
       VEC_DISTANCE_COSINE(c.embedding, VEC_FromText(?)) AS distance
FROM chunks AS c
JOIN articles AS a ON a.id = c.article_id
WHERE a.title IN (SELECT l.target_title FROM article_links AS l
                  JOIN articles AS src ON src.id = l.article_id
                  WHERE src.title = ?)
ORDER BY VEC_DISTANCE_COSINE(c.embedding, VEC_FromText(?))
LIMIT 5;
```

Without arguments, the script asks for a question interactively.

The reusable search_articles(question, article_title="", limit=5)
function returns passages with chunk IDs, article IDs, titles,
source URLs, content, and cosine distances.

The terminal interface calls this function. The website and RAG
answer generator will also use it.

The embedding model is loaded once per Python process and reused.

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