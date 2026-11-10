"""HNSW index settings: M (graph links per node) and mhnsw_ef_search.

Works on copies of the chunk vectors, so the main table is untouched.
For each M in --m (default 4, 8, 16, 32) and each of --builds builds
(default 3), it creates its own table exp_hnsw_m{M}_b{build}, copies
chunks.id and chunks.embedding into it, and then adds the vector index
with ALTER TABLE (timed: the index build time). The on-disk size of the
index is read from information_schema.INNODB_SYS_TABLESPACES (the hidden
table <name>#i#NN), as root inside the container like scripts/db_size.sh.

Each build is measured twice, to see whether recall depends on when it is
measured (on 2026-10-30 the same chunks index gave overlap 0.883 right
after a rebuild and 0.963 an hour later, with no writes in between):
  fresh  right after its own build, at mhnsw_ef_search = 20
  later  after all builds are done, for every --ef value
The query is the fast path's inner search (chunks only):
  SELECT id FROM t ORDER BY VEC_DISTANCE_COSINE(embedding, ?) LIMIT 10
Recall@10 = share of the exact top 10 (chunks, IGNORE INDEX) that the
index returned; mean over the 102 evaluation questions. Latency: 1
untimed warm-up and --repeats timed runs per question (execute + fetch).

    python src/experiment_index_params.py
    python src/plot_evaluation.py   # draws docs/index_params.png

Writes results/index_builds.csv (one row per build) and
results/index_params.csv (one row per build and ef_search value). The
exp_hnsw_* tables are dropped at the end (and at the start, if a run
was interrupted).
"""

import argparse
import csv
import json
import re
import subprocess
from time import perf_counter

import numpy as np

from db import PROJECT_ROOT, connect
from search import embed

K = 10
PREFIX = "exp_hnsw_"
RESULTS_DIR = PROJECT_ROOT / "results"
SEARCH = "SELECT id FROM {table} ORDER BY VEC_DISTANCE_COSINE(embedding, %s) LIMIT %s"


def main_counts(cursor):
    cursor.execute("SELECT (SELECT COUNT(*) FROM articles), "
                   "(SELECT COUNT(*) FROM chunks)")
    return dict(zip(("articles", "chunks"), cursor.fetchone()))


def own_tables(cursor):
    cursor.execute("SELECT TABLE_NAME FROM information_schema.TABLES "
                   "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE %s",
                   (PREFIX.replace("_", "\\_") + "%",))
    return [row[0] for row in cursor.fetchall()]


def drop_own_tables(cursor):
    for table in own_tables(cursor):
        assert table.startswith(PREFIX)
        cursor.execute(f"DROP TABLE {table}")


def index_size_mb(table):
    """On-disk size of the table's hidden vector index table(s)."""
    sql = ("SELECT COALESCE(SUM(FILE_SIZE), 0) FROM "
           "information_schema.INNODB_SYS_TABLESPACES "
           f"WHERE NAME LIKE CONCAT(DATABASE(), '/{table}#i#%')")
    out = subprocess.run(
        ["docker", "compose", "exec", "-T", "mariadb", "sh", "-c",
         'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" "$MARIADB_DATABASE" '
         f'-N -e "{sql}"'],
        cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    return round(int(out.stdout.strip()) / 2**20, 1)


def measure(cursor, table, vectors, exact, ef, repeats):
    cursor.execute("SET SESSION mhnsw_ef_search = %s", (ef,))
    recall, short, ms = [], 0, []
    for qid, vector in vectors.items():
        cursor.execute(SEARCH.format(table=table), (vector, K))  # warm-up
        found = {row[0] for row in cursor.fetchall()}
        recall.append(len(found & exact[qid]) / len(exact[qid]))
        short += len(found) < len(exact[qid])
        for _ in range(repeats):
            start = perf_counter()
            cursor.execute(SEARCH.format(table=table), (vector, K))
            cursor.fetchall()
            ms.append((perf_counter() - start) * 1000)
    result = {"ef_search": ef,
              "recall_at_10": round(float(np.mean(recall)), 4),
              "min_recall": round(min(recall), 2), "short_results": short}
    if ms:
        result.update({"timed_runs": len(ms),
                       "median_ms": round(float(np.median(ms)), 2),
                       "p95_ms": round(float(np.percentile(ms, 95)), 2)})
    return result


def write_csv(name, rows):
    with open(RESULTS_DIR / name, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--m", type=int, nargs="+", default=[4, 8, 16, 32])
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--ef", type=int, nargs="+",
                        default=[10, 20, 40, 80, 160, 320])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--tag", default="",
                        help="suffix for the CSV names, e.g. cache64 writes "
                             "index_builds_cache64.csv")
    args = parser.parse_args()
    suffix = f"_{args.tag}" if args.tag else ""

    questions = json.loads((PROJECT_ROOT / "data" /
                            "evaluation_questions.json").read_text())
    vectors = {q["id"]: embed(q["question"]) for q in questions}

    connection = connect(autocommit=True)
    builds, rows = [], []
    try:
        with connection.cursor() as cursor:
            before = main_counts(cursor)
            print(f"Main tables before: {before}")
            cursor.execute("SELECT @@mhnsw_max_cache_size")
            print(f"mhnsw_max_cache_size: {cursor.fetchone()[0]:,} bytes")
            drop_own_tables(cursor)

            exact = {}
            for qid, vector in vectors.items():
                cursor.execute(SEARCH.format(
                    table="chunks IGNORE INDEX (idx_embedding)"), (vector, K))
                exact[qid] = {row[0] for row in cursor.fetchall()}

            # 1. Build every index; measure each one right away.
            for m in args.m:
                for build in range(1, args.builds + 1):
                    table = f"{PREFIX}m{m}_b{build}"
                    cursor.execute(
                        f"CREATE TABLE {table} (id BIGINT UNSIGNED PRIMARY "
                        "KEY, embedding VECTOR(384) NOT NULL) ENGINE=InnoDB")
                    cursor.execute(f"INSERT INTO {table} "
                                   "SELECT id, embedding FROM chunks")
                    start = perf_counter()
                    cursor.execute(f"ALTER TABLE {table} ADD VECTOR INDEX "
                                   f"idx (embedding) M={m} DISTANCE=cosine")
                    seconds = perf_counter() - start
                    cursor.execute(f"ANALYZE TABLE {table}")
                    cursor.fetchall()
                    fresh = measure(cursor, table, vectors, exact, 20, 0)
                    builds.append({"table": table, "M": m, "build": build,
                                   "build_seconds": round(seconds, 2),
                                   "index_mb": index_size_mb(table),
                                   "fresh_recall_ef20":
                                       fresh["recall_at_10"]})
                    print(builds[-1])

            # 2. After all builds: every index at every ef_search value.
            # The main index is measured too, as a reference.
            targets = [(b["table"], b["M"], b["build"]) for b in builds]
            cursor.execute("SHOW CREATE TABLE chunks")
            main_m = int(re.search(r"`M`='(\d+)'",
                                   cursor.fetchone()[1]).group(1))
            targets.append(("chunks", main_m, "main"))
            for table, m, build in targets:
                for ef in args.ef:
                    row = {"table": table, "M": m, "build": build,
                           **measure(cursor, table, vectors, exact, ef,
                                     args.repeats)}
                    rows.append(row)
                    print(row)
            for b in builds:
                b["later_recall_ef20"] = next(
                    r["recall_at_10"] for r in rows
                    if r["table"] == b["table"] and r["ef_search"] == 20)

            drop_own_tables(cursor)
            after = main_counts(cursor)
            print(f"Main tables after: {after}")
            if after != before:
                raise RuntimeError("Main table counts changed!")
    finally:
        connection.close()

    RESULTS_DIR.mkdir(exist_ok=True)
    write_csv(f"index_builds{suffix}.csv", builds)
    write_csv(f"index_params{suffix}.csv", rows)

    print(f"\n{'M':>3} {'build s':>16} {'index MB':>16} "
          f"{'fresh ef20':>18} {'later ef20':>18}")
    for m in args.m:
        bs = [b for b in builds if b["M"] == m]

        def spread(key):
            v = [b[key] for b in bs]
            return f"{np.mean(v):.3f} [{min(v):.3f}-{max(v):.3f}]"
        print(f"{m:>3} {spread('build_seconds'):>16} {spread('index_mb'):>16}"
              f" {spread('fresh_recall_ef20'):>18}"
              f" {spread('later_recall_ef20'):>18}")
    print(f"\n{'M':>3} {'ef':>4} {'recall@10 mean [min-max over builds]':>38}"
          f" {'median ms':>10} {'p95 ms':>8}")
    for m in args.m:
        for ef in args.ef:
            rs = [r for r in rows if r["M"] == m and r["build"] != "main"
                  and r["ef_search"] == ef]
            rec = [r["recall_at_10"] for r in rs]
            print(f"{m:>3} {ef:>4} {np.mean(rec):>20.3f} "
                  f"[{min(rec):.3f}-{max(rec):.3f}]"
                  f" {np.mean([r['median_ms'] for r in rs]):>10.2f}"
                  f" {np.mean([r['p95_ms'] for r in rs]):>8.2f}")


if __name__ == "__main__":
    main()
