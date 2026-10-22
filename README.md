# mariadb-hackathon-2026
MariaDB Bachelor Hackathon 2026 group project

## Status

Selected project: Project 4 — Vector Search + RAG.
Status: Initial setup and planning.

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
Chunks will be stored in MariaDB after their embeddings are generated.