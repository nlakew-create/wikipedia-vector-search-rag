"""HNSW index settings: M (graph links per node) and mhnsw_ef_search.

Works on copies of the chunk vectors, so the main table is untouched.
For each M in --m and each of --builds builds, load a scratch table
with the same chunk IDs and vectors and time the cosine index build.
Measure it immediately at ef_search=20, then sweep --ef on that build.
The older archived runs held all indexes open and measured them after
all builds; this runner isolates one graph at a time to avoid mixing
cache pressure from multiple experimental indexes.
The on-disk size comes from information_schema.INNODB_SYS_TABLESPACES,
as root inside the container like scripts/db_size.sh.
The query is the fast path's inner search (chunks only):
  SELECT id FROM t ORDER BY VEC_DISTANCE_COSINE(embedding, ?) LIMIT 10
Recall@10 = share of the exact top 10 (chunks, IGNORE INDEX) that the
index returned; mean over the 102 evaluation questions. Latency: 1
untimed warm-up and --repeats timed runs per question (execute + fetch).

    python src/experiment_index_params.py
    python src/plot_evaluation.py   # draws docs/index_params.png

Writes results/index_builds.csv (one row per build) and
results/index_params.csv (one row per build and ef_search value). The
scratch table is dropped after each build. If the process is killed,
first check that no experiment is running before removing that table.
"""

import argparse
import csv
import json
import re
import subprocess
from pathlib import Path
from time import perf_counter

import numpy as np

from db import PROJECT_ROOT, connect
from search import embed

K = 10
RESULTS_DIR = PROJECT_ROOT / "results"
SCRATCH = "SELECT id FROM exp_hnsw_scratch ORDER BY VEC_DISTANCE_COSINE(embedding, %s) LIMIT %s"
MAIN = "SELECT id FROM chunks ORDER BY VEC_DISTANCE_COSINE(embedding, %s) LIMIT %s"
EXACT = ("SELECT id FROM chunks IGNORE INDEX (idx_embedding) "
         "ORDER BY VEC_DISTANCE_COSINE(embedding, %s) LIMIT %s")
# M is an index definition option, not a bindable query value. Keep the
# documented experiment configurations as complete, fixed statements.
BUILD = {
    4: "ALTER TABLE exp_hnsw_scratch ADD VECTOR INDEX idx (embedding) M=4 DISTANCE=cosine",
    8: "ALTER TABLE exp_hnsw_scratch ADD VECTOR INDEX idx (embedding) M=8 DISTANCE=cosine",
    16: "ALTER TABLE exp_hnsw_scratch ADD VECTOR INDEX idx (embedding) M=16 DISTANCE=cosine",
    32: "ALTER TABLE exp_hnsw_scratch ADD VECTOR INDEX idx (embedding) M=32 DISTANCE=cosine",
}



def main_counts(cursor):
    cursor.execute("SELECT (SELECT COUNT(*) FROM articles), "
                   "(SELECT COUNT(*) FROM chunks)")
    return dict(zip(("articles", "chunks"), cursor.fetchone()))


def index_size_mb():
    """On-disk size of the scratch table's hidden vector index."""
    out = subprocess.run(
        ["docker", "compose", "exec", "-T", "mariadb", "sh", "-c",
         'MYSQL_PWD="$MARIADB_ROOT_PASSWORD" '
         'exec mariadb -uroot "$MARIADB_DATABASE" -N'],
        input="""SELECT COALESCE(SUM(FILE_SIZE), 0)
          FROM information_schema.INNODB_SYS_TABLESPACES
         WHERE LEFT(NAME, CHAR_LENGTH(CONCAT(DATABASE(), '/exp_hnsw_scratch#i#')))
               = CONCAT(DATABASE(), '/exp_hnsw_scratch#i#');
        """,
        cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    return round(int(out.stdout.strip()) / 2**20, 1)


def measure(cursor, query, vectors, exact, ef, repeats):
    cursor.execute("SET SESSION mhnsw_ef_search = %s", (ef,))
    recall, short, ms = [], 0, []
    for qid, vector in vectors.items():
        cursor.execute(query, (vector, K))  # warm-up
        found = {row[0] for row in cursor.fetchall()}
        recall.append(len(found & exact[qid]) / len(exact[qid]))
        short += len(found) < len(exact[qid])
        for _ in range(repeats):
            start = perf_counter()
            cursor.execute(query, (vector, K))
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


def write_csv(directory, name, rows):
    with open(directory / name, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--m", type=int, nargs="+", choices=BUILD, default=list(BUILD))
    parser.add_argument("--builds", type=int, default=3)
    parser.add_argument("--ef", type=int, nargs="+",
                        default=[10, 20, 40, 80, 160, 320])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--tag", default="",
                        help="suffix for the CSV names, e.g. cache64 writes "
                             "index_builds_cache64.csv")
    parser.add_argument("--output-dir", type=Path, default=RESULTS_DIR,
                        help="directory for generated CSVs")
    args = parser.parse_args()
    if args.builds < 1 or args.repeats < 1 or 20 not in args.ef:
        parser.error("--builds and --repeats must be positive and --ef must include 20")
    if len(set(args.m)) != len(args.m) or len(set(args.ef)) != len(args.ef):
        parser.error("--m and --ef must not contain duplicate values")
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
            exact = {}
            for qid, vector in vectors.items():
                cursor.execute(EXACT, (vector, K))
                exact[qid] = {row[0] for row in cursor.fetchall()}
                if not exact[qid]:
                    raise RuntimeError("Import the chunk vectors before running the benchmark.")

            for m in args.m:
                for build in range(1, args.builds + 1):
                    table = f"exp_hnsw_m{m}_b{build}"  # CSV label, not a SQL name
                    # CREATE fails if another run already owns the scratch table.
                    cursor.execute(
                        "CREATE TABLE exp_hnsw_scratch (id BIGINT UNSIGNED PRIMARY "
                        "KEY, embedding VECTOR(384) NOT NULL) ENGINE=InnoDB")
                    try:
                        cursor.execute("INSERT INTO exp_hnsw_scratch "
                                       "SELECT id, embedding FROM chunks")
                        start = perf_counter()
                        cursor.execute(BUILD[m])
                        seconds = perf_counter() - start
                        cursor.execute("SHOW CREATE TABLE exp_hnsw_scratch")
                        if f"`M`='{m}'" not in cursor.fetchone()[1]:
                            raise RuntimeError(f"MariaDB did not build the requested M={m} index")
                        cursor.execute("ANALYZE TABLE exp_hnsw_scratch")
                        cursor.fetchall()
                        fresh = measure(cursor, SCRATCH, vectors, exact, 20, 0)
                        build_row = {"table": table, "M": m, "build": build,
                                     "build_seconds": round(seconds, 2),
                                     "index_mb": index_size_mb(),
                                     "fresh_recall_ef20": fresh["recall_at_10"]}
                        for ef in args.ef:
                            row = {"table": table, "M": m, "build": build,
                                   **measure(cursor, SCRATCH, vectors, exact, ef,
                                             args.repeats)}
                            rows.append(row)
                            if ef == 20:
                                build_row["later_recall_ef20"] = row["recall_at_10"]
                            print(row)
                        builds.append(build_row)
                        print(build_row)
                    finally:
                        cursor.execute("DROP TABLE exp_hnsw_scratch")

            cursor.execute("SHOW CREATE TABLE chunks")
            main_m = int(re.search(r"`M`='(\d+)'",
                                   cursor.fetchone()[1]).group(1))
            for ef in args.ef:
                row = {"table": "chunks", "M": main_m, "build": "main",
                       **measure(cursor, MAIN, vectors, exact, ef, args.repeats)}
                rows.append(row)
                print(row)
            after = main_counts(cursor)
            print(f"Main tables after: {after}")
            if after != before:
                raise RuntimeError("Main table counts changed!")
    finally:
        connection.close()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.output_dir, f"index_builds{suffix}.csv", builds)
    write_csv(args.output_dir, f"index_params{suffix}.csv", rows)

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
