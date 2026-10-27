# mariadb-hackathon-2026
MariaDB Bachelor Hackathon 2026 group project


## Status

Selected project: Project 4 — Vector Search + RAG.
Status: Article download, import, chunking, embedding storage, and basic semantic search completed.
SQL filtering and search evaluation are next.


## Required software

- Git — to download the repository and share code changes.
- Python 3.13 — to run the Python scripts.
- Docker Desktop — to run MariaDB locally.
- VS Code or another code editor — to edit project files.

MariaDB runs inside Docker, so a separate MariaDB installation is not needed.


## Get the project

After accepting the GitHub repository invitation, run:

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

With MariaDB running, copy the schema into the container:

```bash
docker compose cp sql/schema.sql mariadb:/tmp/schema.sql
```

Connect to the database:

```bash
docker compose exec mariadb mariadb -u wikiuser -p wikipedia
```

Enter your MARIADB_PASSWORD, then run:

```sql
SOURCE /tmp/schema.sql;
SHOW TABLES;
```

Expected tables: articles, article_categories, and chunks.

Leave the database console:

```sql
exit;
```

## Download and import Wikipedia articles

Our initial collection contains 10 articles about the solar system.
The article titles are listed in `data/article_titles.txt`.

With the Python virtual environment active and dependencies installed:

1. Download the articles:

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

When prompted for an article title, enter a title such as Saturn
to search only that article, or press Enter to search all articles.
The article filter and vector similarity search run in the same SQL query.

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