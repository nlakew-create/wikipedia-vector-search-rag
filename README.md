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