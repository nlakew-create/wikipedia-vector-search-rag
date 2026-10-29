#!/usr/bin/env bash
# One command from a fresh clone to a searchable database:
#   start MariaDB -> download articles -> import -> chunk -> embed -> store
#
# Run from the project folder with the virtual environment active:
#   bash scripts/setup.sh            # skips the download if data/articles.json exists
#   bash scripts/setup.sh --refetch  # download the articles again
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from .env.example."
    echo "Open .env, set both passwords, then run this script again."
    exit 1
fi

if grep -q "replace_with_your" .env; then
    echo "Set both passwords in .env first (they still say replace_with_your...)."
    exit 1
fi

echo "==> Starting MariaDB and waiting until it is healthy"
docker compose up -d --wait

echo "==> Checking the connection"
python src/check_connection.py

if [ "${1:-}" = "--refetch" ] || [ ! -f data/articles.json ]; then
    echo "==> Downloading articles from Wikipedia"
    python src/fetch_articles.py
fi

echo "==> Importing articles, categories and links"
python src/import_articles.py

echo "==> Splitting articles into chunks"
python src/chunk_articles.py

echo "==> Creating embeddings (first run downloads the model)"
python src/embed_chunks.py

echo "==> Storing chunks and vectors in MariaDB"
python src/import_chunks.py

echo
echo "Done. Try:"
echo "  python src/search.py \"What are Saturn's rings made of?\" --show-sql"
