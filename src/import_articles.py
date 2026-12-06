"""Load data/articles.json into MariaDB: articles, their categories and
their outgoing links. Safe to run again: an article already stored is
updated in place, and its categories and links are replaced. Old chunks
are removed when an article's revision or content changes, so search
cannot serve stale passages while new embeddings are being generated.
Articles that are no longer in the file are deleted in the same transaction.

    python src/import_articles.py
"""

import json
from datetime import datetime

from db import PROJECT_ROOT, connect


def parse_timestamp(value):
    # Wikipedia gives UTC timestamps like 2026-10-01T12:34:56Z.
    return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(
        tzinfo=None
    )


def store_articles(connection, articles, log=print):
    """Store articles with their categories and links in one transaction.
    Remove old chunks for changed articles. Articles in the database but
    not in `articles` are deleted, chunks first (see below).
    Rolls back everything on any error."""
    missing = [a["title"] for a in articles
               if "categories" not in a or "links" not in a]
    if missing:
        raise ValueError(
            "These articles have no categories or links: "
            f"{', '.join(missing[:5])}... "
            "Run python src/fetch_articles.py again."
        )

    try:
        with connection.cursor() as cursor:
            for article in articles:
                # Lock the existing article while checking whether its
                # stored chunks still match the incoming revision.
                cursor.execute(
                    "SELECT id, revision_id, content FROM articles "
                    "WHERE page_id = %s FOR UPDATE",
                    (article["page_id"],),
                )
                previous = cursor.fetchone()

                if previous is not None and (
                    previous[1] != article["revision_id"]
                    or previous[2] != article["content"]
                ):
                    # Delete directly so MariaDB updates the vector index.
                    # This deletion and the article update commit together.
                    cursor.execute(
                        "DELETE FROM chunks WHERE article_id = %s",
                        (previous[0],),
                    )

                cursor.execute(
                    """
                    INSERT INTO articles
                        (page_id, revision_id, title, url, content,
                         word_count, last_edited)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        -- LAST_INSERT_ID(id) makes lastrowid return the
                        -- existing row's id when this is an update.
                        id = LAST_INSERT_ID(id),
                        revision_id = VALUES(revision_id),
                        title = VALUES(title),
                        url = VALUES(url),
                        content = VALUES(content),
                        word_count = VALUES(word_count),
                        last_edited = VALUES(last_edited)
                    """,
                    (
                        article["page_id"],
                        article["revision_id"],
                        article["title"],
                        article["url"],
                        article["content"],
                        article["word_count"],
                        parse_timestamp(article["last_edited"]),
                    ),
                )
                article_id = cursor.lastrowid

                cursor.execute(
                    "DELETE FROM article_categories WHERE article_id = %s",
                    (article_id,),
                )
                cursor.executemany(
                    "INSERT IGNORE INTO article_categories "
                    "(article_id, category) VALUES (%s, %s)",
                    [(article_id, c) for c in article["categories"]],
                )

                cursor.execute(
                    "DELETE FROM article_links WHERE article_id = %s",
                    (article_id,),
                )
                cursor.executemany(
                    "INSERT IGNORE INTO article_links "
                    "(article_id, target_title) VALUES (%s, %s)",
                    [(article_id, t) for t in article["links"]],
                )

                log(f"Stored: {article['title']} "
                    f"({len(article['categories'])} categories, "
                    f"{len(article['links'])} links)")

            page_ids = [a["page_id"] for a in articles]
            # Only "%s" placeholders are joined into the SQL text; the
            # page ids themselves are passed as parameters.
            not_in_file = ("SELECT id FROM articles WHERE page_id NOT IN ("
                           + ", ".join(["%s"] * len(page_ids)) + ")")
            # Delete the chunks explicitly first. A row removed by
            # ON DELETE CASCADE is removed inside InnoDB, and MariaDB's
            # vector index is not updated: it keeps entries for rows that
            # no longer exist, and searches then return fewer than LIMIT
            # rows (measured: 77 of 102 questions after a cascade delete
            # of 20 articles; 0 after a direct delete of the same chunks).
            # The chunks foreign key is ON DELETE RESTRICT, so forgetting
            # this step fails loudly instead.
            cursor.execute(
                f"DELETE FROM chunks WHERE article_id IN ({not_in_file})",
                page_ids,
            )
            cursor.execute(
                f"DELETE FROM articles WHERE id IN ({not_in_file})",
                page_ids,
            )
            if cursor.rowcount:
                log(f"Removed {cursor.rowcount} articles that are no "
                    "longer in articles.json.")

        connection.commit()

    except Exception:
        connection.rollback()
        raise


def main():
    articles_file = PROJECT_ROOT / "data" / "articles.json"
    articles = json.loads(articles_file.read_text(encoding="utf-8"))

    connection = connect()
    try:
        store_articles(connection, articles)
        print(f"Imported {len(articles)} articles.")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
