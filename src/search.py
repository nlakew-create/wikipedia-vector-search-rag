import json
import os
from pathlib import Path

import pymysql
from dotenv import load_dotenv
from sentence_transformers import SentenceTransformer

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
load_dotenv(PROJECT_ROOT / ".env")


def main():
    question = input("Enter your search question: ").strip()

    if not question:
        print("Enter a question before searching.")
        return

    article_title = input(
        "Limit to an article title (Enter for all): "
    ).strip()

    model = SentenceTransformer(MODEL_NAME, device="cpu")

    tokens = model.tokenizer.encode(question, truncation=False)
    if len(tokens) > model.max_seq_length:
        print("Your question is too long. Try a shorter question.")
        return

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
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT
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
                LIMIT 5
                """,
                (vector_text, article_title, article_title),
            )
            results = cursor.fetchall()
    finally:
        connection.close()

    if not results:
        print("No matching chunks found. Check the article title.")
        return

    for rank, (title, url, content, distance) in enumerate(
        results, start=1
    ):
        print(f"\n{rank}. {title}")
        print(f"Cosine distance: {distance:.4f} (lower is closer)")
        print(f"Source: {url}")
        print(content)


if __name__ == "__main__":
    main()