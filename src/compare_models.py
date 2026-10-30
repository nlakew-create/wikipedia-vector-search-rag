"""Compare two 384-dimension embedding models on the same chunks.

  bge     BAAI/bge-small-en-v1.5, the project's model (vectors in
          chunks.embedding, written by the normal pipeline). It expects
          this prefix on search queries (not on passages):
          "Represent this sentence for searching relevant passages: "
  minilm  sentence-transformers/all-MiniLM-L6-v2, the project's first
          model; its vectors go into a table this script creates and
          drops itself (exp_minilm), so chunks.embedding is never touched
          and the script runs on any database made by scripts/setup.sh.

We switched the project from MiniLM to bge because of this comparison
(until 2026-10-30 the roles were the other way round: MiniLM in chunks,
bge in an experiment table).

Both use the same VECTOR(384) column type, the same HNSW settings
(M and DISTANCE copied from chunks.idx_embedding, ef_search from search.py)
and the same queries: search.build_query with table="exp_minilm" for
MiniLM (fast path without filters, joined query with the evaluation's
SQL filters). Quality uses the evaluation's 102 labelled
questions and metrics (see evaluate_search.py).

Timing: embedding all chunks once per model (CPU, batch size 16 as in
embed_chunks.py), and per question 1 untimed warm-up plus --repeats
timed runs of query embedding and of the database search.

    python src/compare_models.py
    python src/plot_evaluation.py   # draws docs/model_comparison.png

Writes results/model_comparison.csv, results/model_comparison_timing.csv
and results/model_comparison_per_question.csv.
"""

import argparse
import csv
from statistics import median
from time import perf_counter

import numpy as np
import pymysql
from sentence_transformers import SentenceTransformer

from db import PROJECT_ROOT
from evaluate_search import (K, QUESTION_TYPES, label_relevant_chunks,
                             load_questions, score, summarise)
from embedding_model import MODEL_NAME, QUERY_PREFIX
from search import build_query, connect_for_search, to_vector_bytes

MINILM_NAME = "sentence-transformers/all-MiniLM-L6-v2"
BATCH_SIZE = 16
RESULTS_DIR = PROJECT_ROOT / "results"


def timed(fn, repeats):
    fn()  # warm-up, not timed
    samples = []
    for _ in range(repeats):
        start = perf_counter()
        result = fn()
        samples.append((perf_counter() - start) * 1000)
    return result, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()

    questions = load_questions()
    models = {"minilm": SentenceTransformer(MINILM_NAME, device="cpu"),
              "bge": SentenceTransformer(MODEL_NAME, device="cpu")}
    prefixes = {"minilm": "", "bge": QUERY_PREFIX}
    tables = {"minilm": "exp_minilm", "bge": "chunks"}

    connection = connect_for_search(autocommit=True)
    try:
        with connection.cursor() as cursor:
            label_relevant_chunks(cursor, questions)
            # Same index options as the main index, for a fair comparison.
            cursor.execute("SHOW CREATE TABLE chunks")
            create = cursor.fetchone()[1]
            index_line = next(line for line in create.splitlines()
                              if "VECTOR KEY `idx_embedding`" in line)
            options = index_line.split("(`embedding`)")[1].strip(" ,")
            cursor.execute("SELECT id, article_id, chunk_index, content "
                           "FROM chunks ORDER BY id")
            chunk_rows = cursor.fetchall()
            texts = [row[3] for row in chunk_rows]

        # 1. Embed every chunk with both models (same batch size, CPU).
        timing = []
        minilm_vectors = None
        for name, model in models.items():
            model.encode("Warm-up sentence.", normalize_embeddings=True)
            start = perf_counter()
            vectors = model.encode(list(texts), batch_size=BATCH_SIZE,
                                   normalize_embeddings=True)
            seconds = perf_counter() - start
            timing.append({"model": name, "stage": "embed all chunks",
                           "samples": 1, "chunks": len(texts),
                           "seconds": round(seconds, 1),
                           "chunks_per_second": round(len(texts) / seconds)})
            print(f"{name}: embedded {len(texts)} chunks in {seconds:.1f} s")
            if name == "minilm":
                minilm_vectors = vectors

        # 2. Store the MiniLM vectors (the bge ones are already in
        # chunks.embedding) in this script's own table, built fresh.
        start = perf_counter()
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS exp_minilm")
            # The same columns as chunks (but no foreign key), so
            # search.build_query runs on it unchanged with table="exp_minilm".
            cursor.execute("CREATE TABLE exp_minilm (id BIGINT UNSIGNED "
                           "PRIMARY KEY, article_id BIGINT UNSIGNED NOT NULL, "
                           "chunk_index INT UNSIGNED NOT NULL, content TEXT "
                           "NOT NULL, embedding VECTOR(384) NOT NULL, VECTOR "
                           f"INDEX idx_embedding (embedding) {options}) "
                           "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
            rows = [(*row, to_vector_bytes(np.asarray(v)))
                    for row, v in zip(chunk_rows, minilm_vectors)]
            for begin in range(0, len(rows), 500):
                cursor.executemany("INSERT INTO exp_minilm VALUES "
                                   "(%s, %s, %s, %s, %s)",
                                   rows[begin:begin + 500])
            cursor.execute("ANALYZE TABLE exp_minilm")
            cursor.fetchall()
        print(f"minilm: stored {len(rows)} vectors ({options}) in "
              f"{perf_counter() - start:.1f} s")

        # 3. Per question: embed the query and search, both timed.
        per_question, embed_ms, search_ms = [], {}, {}
        with connection.cursor(pymysql.cursors.DictCursor) as cursor:
            for q in questions:
                for name, model in models.items():
                    text = prefixes[name] + q["question"]
                    embedding, ms = timed(lambda: model.encode(
                        text, normalize_embeddings=True), args.repeats)
                    embed_ms.setdefault(name, []).extend(ms)
                    sql, params = build_query(
                        to_vector_bytes(embedding), K, table=tables[name],
                        **q.get("filters", {}))

                    def search():
                        cursor.execute(sql, params)
                        return cursor.fetchall()

                    rows, ms = timed(search, args.repeats)
                    search_ms.setdefault(name, []).extend(ms)
                    per_question.append({"id": q["id"], "type": q["type"],
                                         "model": name, **score(q, rows)})
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE exp_minilm")
    finally:
        connection.close()

    for name in models:
        for stage, samples in (("embed one question", embed_ms[name]),
                               ("database search", search_ms[name])):
            timing.append({"model": name, "stage": stage,
                           "samples": len(samples),
                           "median_ms": round(median(samples), 2),
                           "p95_ms": round(float(np.percentile(samples, 95)),
                                           2)})

    summary = []
    groups = ["answerable"] + [t for t in QUESTION_TYPES
                               if t != "unanswerable"]
    for name in models:
        for group in groups:
            rows = [r for r in per_question if r["model"] == name
                    and r["type"] != "unanswerable"
                    and group in ("answerable", r["type"])]
            summary.append({"model": name, "questions_group": group,
                            **summarise(rows)})

    RESULTS_DIR.mkdir(exist_ok=True)
    for file_name, rows in (("model_comparison.csv", summary),
                            ("model_comparison_timing.csv", timing),
                            ("model_comparison_per_question.csv",
                             per_question)):
        fields = list(dict.fromkeys(k for row in rows for k in row))
        with open(RESULTS_DIR / file_name, "w", newline="",
                  encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    print(f"\n{'model':8}{'group':15}{'n':>4}{'art@5':>7}{'artMRR':>7}"
          f"{'chk@5':>7}{'chkMRR':>7}")
    for s in summary:
        print(f"{s['model']:8}{s['questions_group']:15}{s['questions']:>4}"
              f"{s['article_hit@5']:>7.2f}{s[f'article_mrr@{K}']:>7.2f}"
              f"{s['chunk_hit@5']:>7.2f}{s[f'chunk_mrr@{K}']:>7.2f}")
    print()
    for t in timing:
        if "median_ms" in t:
            print(f"{t['model']:8}{t['stage']:22} median {t['median_ms']:7.2f}"
                  f" ms  p95 {t['p95_ms']:7.2f} ms  (n={t['samples']})")
        else:
            print(f"{t['model']:8}{t['stage']:22} {t['seconds']:7.1f} s"
                  f"  ({t['chunks_per_second']} chunks/s)")
    print(f"\nWrote results to {RESULTS_DIR}")


if __name__ == "__main__":
    main()
