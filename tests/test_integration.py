"""Integration tests against a separate MariaDB test database.

Runs only when TEST_DB_HOST is set. Never reads .env, refuses to use a
database that already contains tables, and drops its tables afterward.
"""

import json
import os
import re
import struct
from pathlib import Path

import pymysql
import pytest

from hashlib import sha256
from dbwait import connect_when_ready
from import_articles import store_articles
from import_chunks import store_chunks
from search import build_query

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = json.loads(
    (ROOT / "tests" / "fixtures" / "mini_corpus.json").read_text(
        encoding="utf-8"
    )
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DB_HOST"),
    reason="set TEST_DB_HOST (and TEST_DB_*) to run the MariaDB test",
)


def schema_statements():
    text = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    text = re.sub(r"--[^\n]*", "", text)
    return [statement.strip() for statement in text.split(";")
            if statement.strip()]


def vector_bytes(values):
    return struct.pack(f"<{len(values)}f", *values)


def fixture_chunks(connection):
    with connection.cursor() as cursor:
        cursor.execute("SELECT title, id FROM articles")
        ids = dict(cursor.fetchall())

    fingerprints = {
        article["title"]: sha256(article["content"].encode("utf-8")).hexdigest()
        for article in FIXTURE["articles"]
    }
    return [
        {
            **chunk,
            "article_id": ids[chunk["title"]],
            "source_sha256": fingerprints[chunk["title"]],
        }
        for chunk in FIXTURE["chunks"]
    ]


def restore_corpus(connection):
    """Restore the fixture's articles and chunks."""
    store_articles(connection, FIXTURE["articles"], log=lambda _: None)
    store_chunks(connection, fixture_chunks(connection))


@pytest.fixture(scope="module")
def db():
    connection = connect_when_ready(timeout=60, every=0.5)

    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES")
        tables = cursor.fetchall()

    if tables:
        connection.close()
        pytest.fail(
            f"{os.environ['TEST_DB_NAME']} is not empty: {tables}. "
            "Use an empty test database."
        )

    try:
        with connection.cursor() as cursor:
            for statement in schema_statements():
                cursor.execute(statement)
        connection.commit()

        restore_corpus(connection)
        yield connection

    finally:
        connection.rollback()
        with connection.cursor() as cursor:
            for table in (
                "chunks",
                "article_links",
                "article_categories",
                "articles",
            ):
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
        connection.close()


def search(db, question, limit=5, **filters):
    with db.cursor(pymysql.cursors.DictCursor) as cursor:
        cursor.execute("SET SESSION mhnsw_ef_search = 40")
        cursor.execute(
            *build_query(
                vector_bytes(question["vector"]),
                limit,
                **filters,
            )
        )
        return cursor.fetchall()


def test_import_stored_everything(db):
    with db.cursor() as cursor:
        cursor.execute(
            "SELECT (SELECT COUNT(*) FROM articles), "
            "(SELECT COUNT(*) FROM chunks)"
        )
        assert cursor.fetchone() == (
            len(FIXTURE["articles"]),
            len(FIXTURE["chunks"]),
        )


def test_the_vector_index_exists(db):
    with db.cursor() as cursor:
        cursor.execute("SHOW CREATE TABLE chunks")
        assert "VECTOR KEY `idx_embedding`" in cursor.fetchone()[1]


@pytest.mark.parametrize(
    "question",
    FIXTURE["questions"],
    ids=lambda question: question["expected_title"],
)
def test_vector_search_returns_k_rows_and_the_right_article(db, question):
    rows = search(db, question, limit=5)
    assert len(rows) == 5
    assert rows[0]["title"] == question["expected_title"]

    distances = [row["distance"] for row in rows]
    assert distances == sorted(distances)


def test_category_filter_keeps_only_that_category(db):
    category = "Moons of Jupiter"
    members = {
        article["title"]
        for article in FIXTURE["articles"]
        if category in article["categories"]
    }
    assert members, "fixture must contain this category"

    rows = search(
        db, FIXTURE["questions"][1], limit=5, category=category
    )
    assert rows and {row["title"] for row in rows} <= members


def test_linked_from_filter(db):
    source = next(
        article for article in FIXTURE["articles"] if article["links"]
    )
    rows = search(
        db,
        FIXTURE["questions"][0],
        limit=20,
        linked_from=source["title"],
    )
    assert rows and {row["title"] for row in rows} <= set(source["links"])


def test_restrict_blocks_deleting_an_article_with_chunks(db):
    try:
        with db.cursor() as cursor:
            cursor.execute("SELECT id FROM articles WHERE title = 'Comet'")
            article_id = cursor.fetchone()[0]

            with pytest.raises(pymysql.err.IntegrityError) as error:
                cursor.execute(
                    "DELETE FROM articles WHERE id = %s",
                    (article_id,),
                )
            assert error.value.args[0] == 1451
            db.rollback()

            # Delete chunks directly so the vector index is updated.
            cursor.execute(
                "DELETE FROM chunks WHERE article_id = %s",
                (article_id,),
            )
            cursor.execute(
                "DELETE FROM articles WHERE id = %s",
                (article_id,),
            )
            db.commit()

        rows = search(db, FIXTURE["questions"][0], limit=10)
        assert len(rows) == 10
        assert "Comet" not in {row["title"] for row in rows}

    finally:
        db.rollback()
        restore_corpus(db)


@pytest.fixture
def refresh_db(db):
    """Restore the test corpus before and after each refresh test."""
    db.rollback()
    restore_corpus(db)

    try:
        yield db
    finally:
        db.rollback()
        restore_corpus(db)


def refresh_snapshot(connection):
    """Capture metadata, relationships, chunk text, and stored vectors."""
    snapshots = []

    with connection.cursor() as cursor:
        for query in (
            "SELECT * FROM articles ORDER BY id",
            "SELECT * FROM article_categories "
            "ORDER BY article_id, category",
            "SELECT * FROM article_links "
            "ORDER BY article_id, target_title",
            "SELECT * FROM chunks ORDER BY id",
        ):
            cursor.execute(query)
            snapshots.append(cursor.fetchall())

    return tuple(snapshots)


def test_unchanged_articles_keep_chunks(refresh_db):
    before = refresh_snapshot(refresh_db)

    store_articles(
        refresh_db,
        FIXTURE["articles"],
        log=lambda _: None,
    )

    assert refresh_snapshot(refresh_db) == before


@pytest.mark.parametrize("changed_field", ["revision_id", "content"])
def test_changed_article_removes_only_its_chunks(refresh_db, changed_field):
    articles = [dict(article) for article in FIXTURE["articles"]]
    target = articles[0]

    with refresh_db.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM articles WHERE page_id = %s",
            (target["page_id"],),
        )
        target_id = cursor.fetchone()[0]

        cursor.execute(
            "SELECT * FROM chunks WHERE article_id != %s ORDER BY id",
            (target_id,),
        )
        other_chunks = cursor.fetchall()
        assert other_chunks, "fixture must include other articles' chunks"

        cursor.execute(
            "SELECT COUNT(*) FROM chunks WHERE article_id = %s",
            (target_id,),
        )
        assert cursor.fetchone()[0] > 0

    if changed_field == "revision_id":
        target["revision_id"] += 1
    else:
        target["content"] += " Updated article text."

    store_articles(refresh_db, articles, log=lambda _: None)

    with refresh_db.cursor() as cursor:
        cursor.execute(
            "SELECT revision_id, content FROM articles WHERE id = %s",
            (target_id,),
        )
        assert cursor.fetchone() == (
            target["revision_id"],
            target["content"],
        )

        cursor.execute(
            "SELECT COUNT(*) FROM chunks WHERE article_id = %s",
            (target_id,),
        )
        assert cursor.fetchone()[0] == 0

        cursor.execute(
            "SELECT * FROM chunks WHERE article_id != %s ORDER BY id",
            (target_id,),
        )
        assert cursor.fetchall() == other_chunks


def test_failed_refresh_restores_article_and_chunks(refresh_db):
    before = refresh_snapshot(refresh_db)
    articles = [dict(article) for article in FIXTURE["articles"]]

    articles[0]["revision_id"] += 1
    articles[0]["content"] += " Updated article text."
    articles[0]["categories"] = ["Changed category"]
    articles[0]["links"] = ["Changed target"]

    def fail_after_update(_):
        raise RuntimeError("Simulated import failure")

    with pytest.raises(RuntimeError, match="Simulated import failure"):
        store_articles(refresh_db, articles, log=fail_after_update)

    assert refresh_snapshot(refresh_db) == before

@pytest.mark.parametrize("has_fingerprint", [True, False])
def test_rejects_old_chunks_after_article_refresh(refresh_db, has_fingerprint):
    articles = [dict(article) for article in FIXTURE["articles"]]
    target = articles[0]
    old_chunks = [
        chunk for chunk in fixture_chunks(refresh_db)
        if chunk["title"] == target["title"]
    ]
    assert old_chunks

    if not has_fingerprint:
        for chunk in old_chunks:
            del chunk["source_sha256"]

    target["content"] += " Updated article text."
    store_articles(refresh_db, articles, log=lambda _: None)
    before = refresh_snapshot(refresh_db)

    with pytest.raises(ValueError, match="chunk source is missing"):
        store_chunks(refresh_db, old_chunks)

    assert refresh_snapshot(refresh_db) == before
