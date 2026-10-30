"""Measure the fast path for unfiltered vector search.

For every evaluation question (all 102, WITHOUT their filters) three
forms of the same top-k search are run:
  joined  the old production query: chunks STRAIGHT_JOIN articles,
          ORDER BY VEC_DISTANCE_COSINE ... LIMIT k
  fast    the vector search alone on chunks in a derived table with
          LIMIT k, then joined to articles (search.build_fast_query)
  exact   the joined query with IGNORE INDEX: the ground truth
For the questions that have filters, the production filtered path (the
joined query, see search.build_query) is also compared with exact.

Overlap = share of the exact top-k chunk ids that the form also
returned. Latency: 1 untimed warm-up, then --repeats timed runs of each
form (forms take turns); only execute + fetch is timed.

    python src/measure_fast_path.py
Writes results/fast_path.csv and results/fast_path_explain.txt.
"""

import argparse
import csv
import json
from time import perf_counter

import numpy as np
import pymysql

from db import PROJECT_ROOT
from search import build_query, connect_for_search, embed

LIMITS = (5, 10)
RESULTS_DIR = PROJECT_ROOT / "results"


def forms(vector, limit, filters):
    if filters:
        return {"filtered_joined": build_query(vector, limit, **filters),
                "filtered_exact": build_query(vector, limit, exact=True,
                                              **filters)}
    return {"joined": build_query(vector, limit, fast=False),
            "fast": build_query(vector, limit),
            "exact": build_query(vector, limit, exact=True)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()

    questions = json.loads((PROJECT_ROOT / "data" /
                            "evaluation_questions.json").read_text())
    vectors = {q["id"]: embed(q["question"]) for q in questions}
    # Every question unfiltered; filtered questions once more with filters.
    cases = [(q["id"], {}) for q in questions]
    cases += [(q["id"], q["filters"]) for q in questions if q.get("filters")]

    ids, ms = {}, {}
    connection = connect_for_search(cursorclass=pymysql.cursors.DictCursor)
    try:
        with connection.cursor() as cursor:
            explain = []
            for limit in LIMITS:
                explained = set()
                for qid, filters in cases:
                    queries = forms(vectors[qid], limit, filters)
                    for name, (sql, params) in queries.items():
                        cursor.execute(sql, params)  # warm-up, not timed
                        ids[limit, qid, name] = [
                            r["chunk_id"] for r in cursor.fetchall()]
                    if bool(filters) not in explained:
                        # EXPLAIN of the first unfiltered and the first
                        # filtered question.
                        explained.add(bool(filters))
                        for name, (sql, params) in queries.items():
                            cursor.execute("EXPLAIN " + sql, params)
                            explain.append((limit, name, cursor.fetchall()))
                for _ in range(args.repeats):
                    for qid, filters in cases:
                        for name, (sql, params) in forms(
                                vectors[qid], limit, filters).items():
                            start = perf_counter()
                            cursor.execute(sql, params)
                            cursor.fetchall()
                            ms.setdefault((limit, name), []).append(
                                (perf_counter() - start) * 1000)
    finally:
        connection.close()

    summary = []
    for limit in LIMITS:
        for name, truth in (("joined", "exact"), ("fast", "exact"),
                            ("exact", "exact"),
                            ("filtered_joined", "filtered_exact"),
                            ("filtered_exact", "filtered_exact")):
            keys = [(limit, qid, name) for qid, f in cases
                    if bool(f) == name.startswith("filtered")]
            overlap = [len(set(ids[k]) & set(ids[k[:2] + (truth,)]))
                       / len(ids[k[:2] + (truth,)]) for k in keys]
            short = sum(len(ids[k]) < len(ids[k[:2] + (truth,)])
                        for k in keys)
            samples = ms[limit, name]
            summary.append({
                "limit": limit, "form": name, "questions": len(keys),
                "mean_overlap_with_exact": round(float(np.mean(overlap)), 3),
                "min_overlap": round(min(overlap), 3),
                "short_results": short, "timed_runs": len(samples),
                "median_ms": round(float(np.median(samples)), 2),
                "p95_ms": round(float(np.percentile(samples, 95)), 2)})

    RESULTS_DIR.mkdir(exist_ok=True)
    with open(RESULTS_DIR / "fast_path.csv", "w", newline="",
              encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    with open(RESULTS_DIR / "fast_path_explain.txt", "w",
              encoding="utf-8") as f:
        for limit, name, rows in explain:
            f.write(f"-- {name}, LIMIT {limit}\n")
            for r in rows:
                f.write(f"{r['id']} {r['select_type']:8} {r['table']:12} "
                        f"type={r['type']} key={r['key']} rows={r['rows']} "
                        f"extra={r['Extra'] or '-'}\n")

    print(f"{'k':>3} {'form':16}{'n':>4}{'overlap':>9}{'min':>6}"
          f"{'short':>6}{'median ms':>11}{'p95 ms':>8}")
    for s in summary:
        print(f"{s['limit']:>3} {s['form']:16}{s['questions']:>4}"
              f"{s['mean_overlap_with_exact']:>9.3f}{s['min_overlap']:>6.2f}"
              f"{s['short_results']:>6}{s['median_ms']:>11.2f}"
              f"{s['p95_ms']:>8.2f}")


if __name__ == "__main__":
    main()
