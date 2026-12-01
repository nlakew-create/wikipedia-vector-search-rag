"""Integration test against a real MariaDB server.

Runs only when TEST_DB_HOST is set (CI sets it; see
.github/workflows/tests.yml). It never reads .env, so it cannot reach the
project database by accident, and it refuses to run on a database that
already has tables. It loads sql/schema.sql, imports the 5-article fixture
with the project's own import functions, and checks vector search,
filters and ON DELETE RESTRICT. The tables are dropped at the end.

Local run against a throwaway container (no waiting needed: the fixture
retries until MariaDB answers; --tmpfs leaves no volume behind):
    docker run -d --rm --name wikitest -p 127.0.0.1:3399:3306 \\
      --tmpfs /var/lib/mysql \\
      -e MARIADB_ROOT_PASSWORD=root -e MARIADB_DATABASE=wikitest \\
      -e MARIADB_USER=test -e MARIADB_PASSWORD=test mariadb:11.8.9
    TEST_DB_HOST=127.0.0.1 TEST_DB_PORT=3399 TEST_DB_USER=test \\
      TEST_DB_PASSWORD=test TEST_DB_NAME=wikitest python -m pytest
    docker rm -f wikitest
"""

import json
import os
import re
import struct
from pathlib import Path

import pymysql
import pytest

from dbwait import connect_when_ready
from import_articles import store_articles
from import_chunks import store_chunks
from search import build_query

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "mini_corpus.json")
                     .read_text(encoding="utf-8"))

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DB_HOST"),
    reason="set TEST_DB_HOST (and TEST_DB_*) to run the MariaDB test")


def schema_statements():
    text = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    text = re.sub(r"--[^\n]*", "", text)
    return [s.strip() for s in text.split(";") if s.strip()]


def vector_bytes(values):
    return struct.pack(f"<{len(values)}f", *values)


@pytest.fixture(scope="module")
def db():
    # A fresh container may still be setting up: retry every 0.5 s, up to
    # 60 s, until a real query works (tests/dbwait.py).
    connection = connect_when_ready(timeout=60, every=0.5)
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES")
        tables = cursor.fetchall()
    if tables:
        connection.close()
        pytest.fail(f"{os.environ['TEST_DB_NAME']} is not empty: {tables}. "
                    "Use an empty test database.")
    try:
        with connection.cursor() as cursor:
            for statement in schema_statements():
                cursor.execute(statement)
        connection.commit()

        store_articles(connection, FIXTURE["articles"], log=lambda _: None)
        with connection.cursor() as cursor:
            cursor.execute("SELECT title, id FROM articles")
            ids = dict(cursor.fetchall())
        chunks = [{**c, "article_id": ids[c["title"]]}
                  for c in FIXTURE["chunks"]]
        store_chunks(connection, chunks)
        yield connection
    finally:
        with connection.cursor() as cursor:
            for table in ("chunks", "article_links", "article_categories",
                          "articles"):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
        connection.close()


def search(db, question, limit=5, **filters):
    with db.cursor(pymysql.cursors.DictCursor) as cursor:
        cursor.execute("SET SESSION mhnsw_ef_search = 40")
        cursor.execute(*build_query(vector_bytes(question["vector"]), limit,
                                    **filters))
        return cursor.fetchall()


def test_import_stored_everything(db):
    with db.cursor() as cursor:
        cursor.execute("SELECT (SELECT COUNT(*) FROM articles), "
                       "(SELECT COUNT(*) FROM chunks)")
        assert cursor.fetchone() == (len(FIXTURE["articles"]),
                                     len(FIXTURE["chunks"]))


def test_the_vector_index_exists(db):
    with db.cursor() as cursor:
        cursor.execute("SHOW CREATE TABLE chunks")
        assert "VECTOR KEY `idx_embedding`" in cursor.fetchone()[1]


@pytest.mark.parametrize("question", FIXTURE["questions"],
                         ids=lambda q: q["expected_title"])
def test_vector_search_returns_k_rows_and_the_right_article(db, question):
    rows = search(db, question, limit=5)
    assert len(rows) == 5
    assert rows[0]["title"] == question["expected_title"]
    distances = [r["distance"] for r in rows]
    assert distances == sorted(distances)


def test_category_filter_keeps_only_that_category(db):
    category = "Moons of Jupiter"
    members = {a["title"] for a in FIXTURE["articles"]
               if category in a["categories"]}
    assert members, "fixture must contain this category"
    rows = search(db, FIXTURE["questions"][1], limit=5, category=category)
    assert rows and {r["title"] for r in rows} <= members


def test_linked_from_filter(db):
    source = next(a for a in FIXTURE["articles"] if a["links"])
    rows = search(db, FIXTURE["questions"][0], limit=20,
                  linked_from=source["title"])
    assert rows and {r["title"] for r in rows} <= set(source["links"])


def test_restrict_blocks_deleting_an_article_with_chunks(db):
    with db.cursor() as cursor:
        cursor.execute("SELECT id FROM articles WHERE title = 'Comet'")
        article_id = cursor.fetchone()[0]
        with pytest.raises(pymysql.err.IntegrityError) as error:
            cursor.execute("DELETE FROM articles WHERE id = %s",
                           (article_id,))
        assert error.value.args[0] == 1451
        db.rollback()

        # The correct order works, and the index stays consistent.
        cursor.execute("DELETE FROM chunks WHERE article_id = %s",
                       (article_id,))
        cursor.execute("DELETE FROM articles WHERE id = %s", (article_id,))
        db.commit()
    rows = search(db, FIXTURE["questions"][0], limit=10)
    assert len(rows) == 10
    assert "Comet" not in {r["title"] for r in rows}
