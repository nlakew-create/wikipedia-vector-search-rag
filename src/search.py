import json
import os
from functools import lru_cache
from pathlib import Path

import pymysql
from dotenv import load_dotenv
from sentence_transformers import SentenceTransformer

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
load_dotenv(PROJECT_ROOT / ".env")


@lru_cache(maxsize=1)
def get_model():
    return SentenceTransformer(MODEL_NAME, device="cpu")


def search_articles(question, article_title="", limit=5):
    question = question.strip()
    article_title = article_title.strip()

    if not question:
        raise ValueError("Enter a question before searching.")

    if not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ValueError("The result limit must be between 1 and 20.")

    model = get_model()
    tokens = model.tokenizer.encode(question, truncation=False)

    if len(tokens) > model.max_seq_length:
        raise ValueError("Your question is too long. Try a shorter question.")

    embedding = model.encode(
        question,
        normalize_embeddings=True,
    )
    vector_text = json.dumps(embedding.tolist(), allow_nan=False)

    connection = pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="wikiuser",
        password=os.environ["MARIADB_PASSWORD"],
        database="wikipedia",
        charset="utf8mb4",
        connect_timeout=10,
        cursorclass=pymysql.cursors.DictCursor,
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    c.id AS chunk_id,
                    c.article_id,
                    c.chunk_index,
                    a.title,
                    a.url,
                    c.content,
                    VEC_DISTANCE_COSINE(
                        c.embedding, VEC_FromText(%s)
                    ) AS distance
                FROM chunks AS c
                JOIN articles AS a ON a.id = c.article_id
                WHERE (%s = '' OR a.title = %s)
                ORDER BY distance ASC
                LIMIT %s
                """,
                (vector_text, article_title, article_title, limit),
            )
            return cursor.fetchall()
    finally:
        connection.close()


def main():
    question = input("Enter your search question: ")
    article_title = input(
        "Limit to an article title (Enter for all): "
    )

    try:
        results = search_articles(question, article_title)
    except ValueError as error:
        print(error)
        return

    if not results:
        print("No matching chunks found. Check the article title.")
        return

    for rank, result in enumerate(results, start=1):
        print(f"\n{rank}. {result['title']}")
        print(
            f"Cosine distance: {result['distance']:.4f} "
            "(lower is closer)"
        )
        print(f"Source: {result['url']}")
        print(result["content"])


if __name__ == "__main__":
    main()