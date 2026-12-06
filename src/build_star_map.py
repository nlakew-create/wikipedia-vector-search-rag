"""Build the 2D star map of the articles for the web interface.

    python src/build_star_map.py

Each article becomes one point: the mean of its chunk vectors, normalised,
then projected to 2D with PCA (numpy only, no extra library). The file
also keeps the PCA transform (mean vector and the two components), so
the web app can project a search question onto the same map.

Only reads the database. Writes src/web/static/data/star_map.json, which
is committed: rebuild it after re-importing articles or changing the
embedding model.

PCA is linear, so the map keeps the main directions of the vector space
and a projected question lands among the articles it is close to. It
also squeezes 384 dimensions into 2, so two dots close on the map are
not always close in the index; the lines on the map show the real
cosine distances.
"""

import json

import numpy as np
import pymysql

from db import PROJECT_ROOT, connect
from embedding_model import DIMENSIONS, MODEL_NAME
from search import EF_SEARCH
from web import version

OUT = PROJECT_ROOT / "src" / "web" / "static" / "data" / "star_map.json"


def article_vectors():
    connection = connect()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, page_id, revision_id, title FROM articles ORDER BY id")
            articles = {i: (page, revision, title) for i, page, revision, title in cursor.fetchall()}
            cursor.execute("SELECT article_id, embedding FROM chunks")
            sums, counts = {}, {}
            for article_id, blob in cursor.fetchall():
                v = np.frombuffer(blob, dtype="<f4")
                sums[article_id] = sums.get(article_id, 0) + v
                counts[article_id] = counts.get(article_id, 0) + 1
    finally:
        connection.close()
    ids = sorted(sums)
    vectors = np.stack([sums[i] / counts[i] for i in ids])
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return [articles[i] for i in ids], vectors


def dataset():
    connection = connect(cursorclass=pymysql.cursors.DictCursor)
    try:
        with connection.cursor() as cursor:
            return version.compute(cursor, MODEL_NAME, EF_SEARCH)
    finally:
        connection.close()


def main():
    articles, vectors = article_vectors()
    assert vectors.shape[1] == DIMENSIONS
    mean = vectors.mean(axis=0)
    _, singular, components = np.linalg.svd(vectors - mean, full_matrices=False)
    components = components[:2]
    variance = singular ** 2 / np.sum(singular ** 2)
    points = (vectors - mean) @ components.T
    provenance = dataset()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "model": MODEL_NAME,
        # The web app marks the map stale when the live data differs.
        "data_version": provenance["data_version"],
        "chunks": provenance["chunks"],
        "method": "PCA of each article's mean chunk vector (normalised)",
        "explained_variance": [round(float(v), 4) for v in variance[:2]],
        "mean": [round(float(v), 6) for v in mean],
        "components": [[round(float(v), 6) for v in c] for c in components],
        "articles": [{"page_id": page, "revision_id": revision, "title": title,
                      "x": round(float(x), 5),
                      "y": round(float(y), 5)}
                     for (page, revision, title), (x, y) in zip(articles, points)],
    }, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {OUT}: {len(articles)} articles, PCA explains "
          f"{variance[0]:.1%} + {variance[1]:.1%} of the variance.")


if __name__ == "__main__":
    main()
