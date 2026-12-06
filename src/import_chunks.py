"""Store data/embedded_chunks.json in the chunks table: text and vector
in the same row, all in one transaction. Stops if the file was made with
another embedding model or for articles that do not match the database.

    python src/import_chunks.py
"""

import json

from hashlib import sha256
from db import PROJECT_ROOT, connect
from embedding_model import DIMENSIONS, MODEL_NAME


def store_chunks(connection, chunks):
    """Insert or update chunks with their vectors in one transaction,
    remove chunks left over from a longer version of an article, then
    refresh the optimizer statistics. Rolls back on any error."""
    if not chunks:
        raise ValueError("The file contains no chunks.")

    for chunk in chunks:
        if len(chunk["embedding"]) != DIMENSIONS:
            raise ValueError(f"Each embedding must have {DIMENSIONS} numbers.")

    try:
        with connection.cursor() as cursor:
            sources = {}
            for chunk in chunks:
                article_id = chunk["article_id"]
                if article_id not in sources:
                    cursor.execute(
                        "SELECT title, content FROM articles "
                        "WHERE id = %s FOR UPDATE",
                        (article_id,),
                    )
                    article = cursor.fetchone()
                    if article is None:
                        raise ValueError(f"Article {article_id} does not exist.")

                    title, content = article
                    sources[article_id] = (
                        title,
                        sha256(content.encode("utf-8")).hexdigest(),
                    )

                if sources[article_id] != (
                    chunk["title"],
                    chunk.get("source_sha256"),
                ):
                    raise ValueError(
                        f"Article {article_id}: chunk source is missing or "
                        "no longer matches. Run chunk_articles.py and "
                        "embed_chunks.py again before importing."
                    )


                cursor.execute(
                    """
                    INSERT INTO chunks
                        (article_id, chunk_index, content, embedding)
                    VALUES (%s, %s, %s, VEC_FromText(%s))
                    ON DUPLICATE KEY UPDATE
                        content = VALUES(content),
                        embedding = VALUES(embedding)
                    """,
                    (
                        chunk["article_id"],
                        chunk["chunk_index"],
                        chunk["content"],
                        json.dumps(chunk["embedding"], allow_nan=False),
                    ),
                )

            # If an article now has fewer chunks than before (for example
            # after changing the chunk size), remove the leftover ones.
            chunk_counts = {}
            for chunk in chunks:
                chunk_counts[chunk["article_id"]] = max(
                    chunk_counts.get(chunk["article_id"], 0),
                    chunk["chunk_index"] + 1,
                )
            for article_id, count in chunk_counts.items():
                cursor.execute(
                    "DELETE FROM chunks "
                    "WHERE article_id = %s AND chunk_index >= %s",
                    (article_id, count),
                )

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    # Refresh the optimizer statistics. After bulk changes or an ALTER
    # TABLE they can be badly wrong (we saw an estimate of 1 row for
    # 10,417 chunks), and the optimizer then scans every chunk instead of
    # using the vector index.
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE TABLE chunks, articles")
        cursor.fetchall()


def main():
    input_file = PROJECT_ROOT / "data" / "embedded_chunks.json"
    data = json.loads(input_file.read_text(encoding="utf-8"))

    if data["model"] != MODEL_NAME:
        raise ValueError(f"data/embedded_chunks.json was made with "
                         f"{data['model']}, not {MODEL_NAME}. Run "
                         "embed_chunks.py again.")

    connection = connect()
    try:
        store_chunks(connection, data["chunks"])
        print(f"Saved {len(data['chunks'])} chunks with their "
              "embeddings.")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
