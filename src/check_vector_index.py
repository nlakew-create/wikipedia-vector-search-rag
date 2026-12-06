"""Health check for the vector index: does HNSW still return full,
correct results?

For every evaluation question it runs the plain vector search (chunks
only, ORDER BY VEC_DISTANCE_COSINE ... LIMIT k) with the index and with
IGNORE INDEX, and compares. A healthy index returns k rows every time and
almost the same rows as the exact scan. Stale index entries (for example
after rows were removed by ON DELETE CASCADE, which MariaDB's vector index
does not see) show up as searches with fewer than k rows.

    python src/check_vector_index.py          # exit code 1 if any search is short

Repair a damaged index by rebuilding it:
    ALTER TABLE chunks DROP INDEX idx_embedding;
    ALTER TABLE chunks ADD VECTOR INDEX idx_embedding (embedding) M=16 DISTANCE=cosine;
"""

import json
import sys

from db import PROJECT_ROOT
from search import connect_for_search, embed

K = 10
INDEXED = ("SELECT id FROM chunks "
           "ORDER BY VEC_DISTANCE_COSINE(embedding, %s) LIMIT %s")
EXACT = ("SELECT id FROM chunks IGNORE INDEX (idx_embedding) "
         "ORDER BY VEC_DISTANCE_COSINE(embedding, %s) LIMIT %s")


def main():
    questions = json.loads((PROJECT_ROOT / "data" /
                            "evaluation_questions.json").read_text())
    connection = connect_for_search()
    short, overlap = [], []
    try:
        with connection.cursor() as cursor:
            for q in questions:
                vector = embed(q["question"])
                cursor.execute(INDEXED, (vector, K))
                hnsw = {row[0] for row in cursor.fetchall()}
                cursor.execute(EXACT, (vector, K))
                exact = {row[0] for row in cursor.fetchall()}
                if len(hnsw) < len(exact):
                    short.append((q["id"], len(hnsw)))
                overlap.append(len(hnsw & exact) / len(exact))
    finally:
        connection.close()

    print(f"{len(questions)} searches, k={K}: {len(short)} returned fewer "
          f"than {K} rows; mean overlap with exact search "
          f"{sum(overlap) / len(overlap):.3f}")
    for qid, rows in short:
        print(f"  short: {qid} ({rows} rows)")
    if short:
        print("The vector index looks damaged. Rebuild it (see the top of "
              "this file).")
        sys.exit(1)


if __name__ == "__main__":
    main()
