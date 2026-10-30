"""Demo: vectors are ordinary rows, so transactions and foreign keys apply.

1. A chunk and its vector are inserted in a transaction. Before COMMIT,
   the same session already finds it with vector search; a second
   session does not (isolation). After ROLLBACK, it is gone for both.
2. ON DELETE RESTRICT: deleting an article that still has chunks fails
   with error 1451. The correct order (chunks first, then the article,
   in one transaction) works.

It uses one temporary article (page_id TEMP_PAGE_ID) and removes it at
the end. Row counts are printed before and after and must be equal.

    python src/demo_transactions.py
"""

import pymysql

from search import (build_query, connect_for_search, embed, get_model,
                    to_vector_bytes)

TEMP_PAGE_ID = 999_000_001
TEMP_TITLE = "Demo article (temporary, demo_transactions.py)"
DEMO_TEXT = ("Zorblax is a made-up purple comet that sings in radio waves "
             "every 41 days. It was invented for a database demo.")
QUESTION = "Which comet sings in radio waves?"


def counts(cursor):
    cursor.execute("SELECT (SELECT COUNT(*) FROM articles), "
                   "(SELECT COUNT(*) FROM chunks), "
                   "(SELECT COUNT(*) FROM article_categories)")
    return dict(zip(("articles", "chunks", "categories"), cursor.fetchone()))


def top(cursor, vector, n=3):
    """Unfiltered vector search (the fast path), top n titles."""
    cursor.execute(*build_query(vector, n))
    return [(row[3], round(row[8], 3)) for row in cursor.fetchall()]


def show(label, rows):
    print(f"  {label}:")
    for rank, (title, distance) in enumerate(rows, start=1):
        print(f"    {rank}. {title}  (distance {distance})")


def insert_article(cursor):
    cursor.execute(
        "INSERT INTO articles (page_id, revision_id, title, url, content, "
        "word_count, last_edited) VALUES (%s, 1, %s, 'https://example.org/', "
        "%s, %s, NOW())",
        (TEMP_PAGE_ID, TEMP_TITLE, DEMO_TEXT, len(DEMO_TEXT.split())))
    return cursor.lastrowid


def insert_chunk(cursor, article_id):
    # A stored passage, so it is embedded without the query prefix.
    vector = to_vector_bytes(get_model().encode(DEMO_TEXT,
                                                normalize_embeddings=True))
    cursor.execute("INSERT INTO chunks (article_id, chunk_index, content, "
                   "embedding) VALUES (%s, 0, %s, %s)",
                   (article_id, DEMO_TEXT, vector))


def leftover_cleanup(connection):
    """Remove a temporary article left by an interrupted run."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM articles WHERE page_id = %s",
                       (TEMP_PAGE_ID,))
        row = cursor.fetchone()
        if row:
            print(f"Removing a temporary article left by an earlier run "
                  f"(id {row[0]}).")
            cursor.execute("DELETE FROM chunks WHERE article_id = %s", row)
            cursor.execute("DELETE FROM articles WHERE id = %s", row)
    connection.commit()


def main():
    question_vector = embed(QUESTION)
    main_session = connect_for_search(autocommit=False)
    other_session = connect_for_search(autocommit=True)
    try:
        leftover_cleanup(main_session)
        with main_session.cursor() as cur, other_session.cursor() as other:
            start = counts(cur)
            print(f"Start: {start}")
            print(f"Question: {QUESTION!r}\n")

            print("1. INSERT a chunk with its vector, then ROLLBACK")
            show("before the transaction", top(cur, question_vector))
            main_session.begin()
            article_id = insert_article(cur)
            insert_chunk(cur, article_id)
            print(f"  inserted temporary article id {article_id} and one "
                  "chunk (not committed)")
            show("same session, before COMMIT", top(cur, question_vector))
            show("second session, same moment", top(other, question_vector))
            print(f"  counts in the transaction: {counts(cur)}")
            main_session.rollback()
            print("  ROLLBACK")
            show("after ROLLBACK", top(cur, question_vector))
            after_rollback = counts(cur)
            print(f"  counts after ROLLBACK: {after_rollback}")
            assert after_rollback == start
            full = len(top(cur, question_vector, 10))
            print(f"  a top-10 search after ROLLBACK returns {full} rows "
                  "(no stale index entry)\n")
            assert full == 10

            print("2. ON DELETE RESTRICT and the correct delete order")
            article_id = insert_article(cur)
            insert_chunk(cur, article_id)
            cur.execute("INSERT INTO article_categories VALUES (%s, %s)",
                        (article_id, "Demo category"))
            main_session.commit()
            print(f"  committed temporary article id {article_id} with 1 "
                  f"chunk and 1 category: {counts(cur)}")
            show("vector search now", top(cur, question_vector))

            print(f"  DELETE FROM articles WHERE id = {article_id}  "
                  "(chunks still exist)")
            try:
                cur.execute("DELETE FROM articles WHERE id = %s",
                            (article_id,))
                raise RuntimeError("the delete was not blocked")
            except pymysql.err.IntegrityError as error:
                code, message = error.args
                print(f"  -> blocked, error {code}: {message[:110]}...")
            main_session.rollback()
            print(f"  counts after the blocked delete: {counts(cur)}")

            print("  correct order, in one transaction:")
            main_session.begin()
            cur.execute("DELETE FROM chunks WHERE article_id = %s",
                        (article_id,))
            print(f"    DELETE FROM chunks WHERE article_id = {article_id}"
                  f"  -> {cur.rowcount} row(s)")
            cur.execute("DELETE FROM articles WHERE id = %s", (article_id,))
            print(f"    DELETE FROM articles WHERE id = {article_id}"
                  f"  -> {cur.rowcount} row(s) (its category goes by "
                  "CASCADE; that table has no vector index)")
            main_session.commit()
            print("    COMMIT")
            show("vector search now", top(cur, question_vector))
            end = counts(cur)
            print(f"\nEnd: {end}")
            assert end == start
            full = len(top(cur, question_vector, 10))
            assert full == 10
            print(f"Counts equal the start; a top-10 search returns {full} "
                  "rows.")
    finally:
        main_session.close()
        other_session.close()


if __name__ == "__main__":
    main()
