import json

from db import PROJECT_ROOT, connect
from embedding_model import DIMENSIONS, MODEL_NAME


def main():
    input_file = PROJECT_ROOT / "data" / "embedded_chunks.json"
    data = json.loads(input_file.read_text(encoding="utf-8"))

    if data["model"] != MODEL_NAME:
        raise ValueError(f"data/embedded_chunks.json was made with "
                         f"{data['model']}, not {MODEL_NAME}. Run "
                         "embed_chunks.py again.")

    chunks = data["chunks"]
    if not chunks:
        raise ValueError("The file contains no chunks.")

    for chunk in chunks:
        if len(chunk["embedding"]) != DIMENSIONS:
            raise ValueError(f"Each embedding must have {DIMENSIONS} numbers.")

    connection = connect()

    try:
        with connection.cursor() as cursor:
            for chunk in chunks:
                # Check that this chunk belongs to the expected article.
                cursor.execute(
                    "SELECT title FROM articles WHERE id = %s",
                    (chunk["article_id"],),
                )
                article = cursor.fetchone()

                if article is None or article[0] != chunk["title"]:
                    raise ValueError(
                        "Article mismatch. Regenerate chunks and embeddings "
                        "from this database."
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
        print(f"Successfully saved {len(chunks)} chunks and embeddings.")

        # Refresh the optimizer statistics. After bulk changes or an ALTER
        # TABLE they can be badly wrong (we saw an estimate of 1 row for
        # 10,417 chunks), and the optimizer then scans every chunk
        # instead of using the vector index.
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE TABLE chunks, articles")
            cursor.fetchall()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    main()