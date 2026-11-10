"""Build tests/fixtures/mini_corpus.json from the project database.

5 articles (their categories and the links between them), the first 4
chunks of each with their stored bge vectors, and 3 questions with
precomputed query vectors. The integration test loads this file, so CI
needs neither Wikipedia nor the embedding model. Read-only on the
database.

    python tests/make_fixture.py
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from db import PROJECT_ROOT, connect  # noqa: E402
from embedding_model import MODEL_NAME  # noqa: E402
from search import embed  # noqa: E402

TITLES = ["Io (moon)", "Europa (moon)", "Callisto (moon)", "Saturn", "Comet"]
CHUNKS_PER_ARTICLE = 4
QUESTIONS = [
    ("Which moon has active volcanoes?", "Io (moon)"),
    ("What is Saturn mostly made of?", "Saturn"),
    ("What is the tail of a comet made of?", "Comet"),
]


def vector_from_bytes(raw):
    import numpy as np
    return [round(float(x), 6) for x in np.frombuffer(raw, dtype="<f4")]


def main():
    connection = connect()
    articles, chunks = [], []
    try:
        with connection.cursor() as cursor:
            for title in TITLES:
                cursor.execute(
                    "SELECT id, page_id, revision_id, title, url, word_count, "
                    "last_edited FROM articles WHERE title = %s", (title,))
                (article_id, page_id, revision_id, title, url, word_count,
                 last_edited) = cursor.fetchone()
                cursor.execute("SELECT category FROM article_categories "
                               "WHERE article_id = %s ORDER BY category",
                               (article_id,))
                categories = [r[0] for r in cursor.fetchall()]
                cursor.execute(
                    "SELECT target_title FROM article_links WHERE "
                    "article_id = %s AND target_title IN ("
                    + ", ".join(["%s"] * len(TITLES)) + ")",
                    (article_id, *TITLES))
                links = sorted(r[0] for r in cursor.fetchall())
                cursor.execute(
                    "SELECT chunk_index, content, embedding FROM chunks "
                    "WHERE article_id = %s ORDER BY chunk_index LIMIT %s",
                    (article_id, CHUNKS_PER_ARTICLE))
                rows = cursor.fetchall()
                articles.append({
                    "page_id": page_id, "revision_id": revision_id,
                    "title": title, "url": url,
                    "content": " ".join(r[1] for r in rows),
                    "word_count": word_count,
                    "last_edited": last_edited.isoformat() + "Z",
                    "categories": categories, "links": links})
                chunks += [{"title": title, "chunk_index": index,
                            "content": content,
                            "embedding": vector_from_bytes(raw)}
                           for index, content, raw in rows]
    finally:
        connection.close()

    questions = [{"question": q, "expected_title": t,
                  "vector": vector_from_bytes(embed(q))}
                 for q, t in QUESTIONS]
    out = PROJECT_ROOT / "tests" / "fixtures" / "mini_corpus.json"
    out.write_text(json.dumps({"model": MODEL_NAME, "articles": articles,
                               "chunks": chunks, "questions": questions}),
                   encoding="utf-8")
    print(f"Wrote {out}: {len(articles)} articles, {len(chunks)} chunks, "
          f"{len(questions)} questions")


if __name__ == "__main__":
    main()
