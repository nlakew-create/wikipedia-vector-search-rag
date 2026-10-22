import json
import os
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import pymysql
from dotenv import load_dotenv
from sentence_transformers import SentenceTransformer

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
load_dotenv(PROJECT_ROOT / ".env")


def main():
    questions_file = PROJECT_ROOT / "data" / "evaluation_questions.json"
    questions = json.loads(
        questions_file.read_text(encoding="utf-8")
    )

    if not questions:
        raise ValueError("No evaluation questions found.")

    model = SentenceTransformer(MODEL_NAME, device="cpu")

    # Warm up the model before measuring search times.
    model.encode("Warm-up sentence.", normalize_embeddings=True)

    connection = pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user="wikiuser",
        password=os.environ["MARIADB_PASSWORD"],
        database="wikipedia",
        charset="utf8mb4",
        connect_timeout=10,
        autocommit=True,
    )

    hits = []
    recalls = []
    database_times = []
    search_times = []

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM chunks")
            if cursor.fetchone()[0] == 0:
                raise ValueError("Import chunks before evaluating.")

            for item in questions:
                question = item["question"]
                expected = set(item["expected_articles"])

                if not expected:
                    raise ValueError("Expected articles cannot be empty.")

                search_start = perf_counter()

                embedding = model.encode(
                    question,
                    normalize_embeddings=True,
                )
                vector = json.dumps(
                    embedding.tolist(), allow_nan=False
                )

                database_start = perf_counter()
                cursor.execute(
                    """
                    SELECT a.title
                    FROM chunks AS c
                    JOIN articles AS a ON a.id = c.article_id
                    WHERE (%s = '' OR a.title = %s)
                    ORDER BY VEC_DISTANCE_COSINE(
                        c.embedding, VEC_FromText(%s)
                    ) ASC
                    LIMIT 5
                    """,
                    ("", "", vector),
                )
                rows = cursor.fetchall()

                database_ms = (
                    perf_counter() - database_start
                ) * 1000
                search_ms = (
                    perf_counter() - search_start
                ) * 1000

                retrieved = {row[0] for row in rows}
                matched = expected & retrieved
                hit = bool(matched)
                recall = len(matched) / len(expected)

                hits.append(hit)
                recalls.append(recall)
                database_times.append(database_ms)
                search_times.append(search_ms)

                print(f"\nQuestion: {question}")
                print("Expected:", ", ".join(sorted(expected)))
                print("Top passage sources:", [row[0] for row in rows])
                print(f"Expected articles found: {len(matched)}/{len(expected)}")
                print(f"Database time: {database_ms:.1f} ms")
                print(f"Search time: {search_ms:.1f} ms")

    finally:
        connection.close()

    print("\n--- Initial evaluation ---")
    print(f"Questions: {len(questions)}")
    print(f"Hit rate: {mean(hits):.1%}")
    print(f"Mean article recall: {mean(recalls):.1%}")
    print(f"Mean database time: {mean(database_times):.1f} ms")
    print(f"Median search time: {median(search_times):.1f} ms")
    print("Results use the top 5 passages per question.")
    print("Article matches do not prove the passages answer the question.")


if __name__ == "__main__":
    main()