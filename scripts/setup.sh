#!/usr/bin/env bash
# One command from a fresh clone to a searchable database:
#   start MariaDB -> download articles -> import -> chunk -> embed -> store
#
# Run from the project folder with the virtual environment active:
#   bash scripts/setup.sh            # downloads only titles not yet in data/articles.json
#   bash scripts/setup.sh --refetch  # download every article again (latest revisions)
# Each stage prints how long it took.
set -euo pipefail
cd "$(dirname "$0")/.."

stage_start=$SECONDS
stage_name=""
stage() {
    if [ -n "$stage_name" ]; then
        echo "    ($stage_name: $((SECONDS - stage_start)) s)"
    fi
    stage_name="$1"
    stage_start=$SECONDS
    if [ -n "$1" ]; then echo "==> $1"; fi
}

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from .env.example."
    echo "Open .env, set the passwords, then run this script again."
    exit 1
fi

if grep -q "replace_with_your" .env; then
    echo "Set the passwords in .env first (they still say replace_with_your...)."
    exit 1
fi

stage "Starting MariaDB and waiting until it is healthy"
docker compose up -d --wait mariadb

stage "Checking the connection"
python src/check_connection.py

stage "Downloading articles not yet in data/articles.json (none on a fresh clone)"
if [ "${1:-}" = "--refetch" ]; then
    python src/fetch_articles.py --latest
else
    python src/fetch_articles.py
fi

stage "Importing articles, categories and links"
python src/import_articles.py

stage "Splitting articles into chunks"
python src/chunk_articles.py

stage "Creating embeddings with bge-small (first run downloads the model)"
python src/embed_chunks.py

stage "Storing chunks and vectors in MariaDB"
python src/import_chunks.py
stage ""
echo "Total: ${SECONDS} s"
echo
echo "Done. Try:"
echo "  python src/search.py \"What are Saturn's rings made of?\" --show-sql"
