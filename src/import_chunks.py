import json
import os
from pathlib import Path

import pymysql
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
load_dotenv(PROJECT_ROOT / ".env")


def main():
    input_file = PROJECT_ROOT / "data" / "embedded_chunks.json"
    data = json.loads(input_file.read_text(encoding="utf-8"))

    if data["model"] != MODEL_NAME:
        raise ValueError("Unexpected embedding model.")

    chunks = data["chunks"]
    if not chunks:
        raise ValueError("The file contains no chunks.")

    for chunk in chunks:
        if len(chunk["embedding"]) != 384:
            raise ValueError("Each embedding must have 384 numbers.")

    connection = pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="wikiuser",
        password=os.environ["MARIADB_PASSWORD"],
        database="wikipedia",
        charset="utf8mb4",
        connect_timeout=10,
    )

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

        connection.commit()
        print(f"Successfully saved {len(chunks)} chunks and embeddings.")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    main()