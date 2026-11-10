"""Does a selective SQL filter make vector search return too few or wrong rows?

An HNSW index finds the nearest vectors first; the WHERE filter is applied
to what it finds. With a selective filter, few of the nearest chunks pass,
so the search could stop before LIMIT rows are found or skip matching
chunks. This script measures that on the live database.

For every category and every article title used as a filter, and for a
sample of evaluation questions, it runs the search three ways:
  default  the query from search.py; the optimizer picks the plan
  forced   the same query with FORCE INDEX (idx_embedding), and with
           semi-join flattening and join buffering switched off for the
           session; without those two the optimizer still avoids the
           index for selective filters, and even with them it sometimes
           does. EXPLAIN checks each plan; searches that did not use the
           index are left out of the forced columns
  exact    IGNORE INDEX (idx_embedding): ground truth
It records the rows returned, the overlap with exact and which plan was
used.

    python src/experiment_filter_selectivity.py

Writes results/filter_selectivity.csv (every search) and
results/filter_selectivity_summary.csv (the README table).
"""

import csv
import json
from statistics import mean

import pymysql

from db import PROJECT_ROOT
from search import FILTERS, build_query, connect_for_search, embed

LIMITS = (10, 50)
QUESTION_SAMPLE = 20
FORCE_SESSION = ("SET SESSION optimizer_switch = 'semijoin=off', "
                 "join_cache_level = 0")
RESET_SESSION = ("SET SESSION optimizer_switch = 'default', "
                 "join_cache_level = DEFAULT")
BUCKETS = [(0, 50), (50, 100), (100, 200), (200, 400), (400, 1000),
           (1000, 10**9)]


def matching_chunks(cursor, name, value):
    cursor.execute("SELECT COUNT(*) AS n FROM chunks AS c "
                   "JOIN articles AS a ON a.id = c.article_id "
                   f"WHERE {FILTERS[name]}", (value,))
    return cursor.fetchone()["n"]


def run(cursor, sql, params):
    cursor.execute("EXPLAIN " + sql, params)
    plan = cursor.fetchall()
    first = plan[0]
    uses_index = any(row["key"] == "idx_embedding" for row in plan)
    cursor.execute(sql, params)
    ids = [row["chunk_id"] for row in cursor.fetchall()]
    return ids, uses_index, f"{first['table']}:{first['key']}"


def main():
    questions = json.loads((PROJECT_ROOT / "data" /
                            "evaluation_questions.json").read_text())
    step = max(1, len(questions) // QUESTION_SAMPLE)
    sample = questions[::step][:QUESTION_SAMPLE]
    vectors = [(q["id"], embed(q["question"])) for q in sample]

    connection = connect_for_search(cursorclass=pymysql.cursors.DictCursor,
                         autocommit=True)
    rows = []
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT DISTINCT category AS v "
                           "FROM article_categories")
            filters = [("category", r["v"]) for r in cursor.fetchall()]
            cursor.execute("SELECT title AS v FROM articles")
            filters += [("article_title", r["v"]) for r in cursor.fetchall()]

            for name, value in filters:
                matches = matching_chunks(cursor, name, value)
                for qid, vector in vectors:
                    for limit in LIMITS:
                        sql, params = build_query(vector, limit,
                                                  **{name: value})
                        default, used_index, first = run(cursor, sql,
                                                         params)
                        forced_sql = sql.replace(
                            "FROM chunks AS c",
                            "FROM chunks AS c FORCE INDEX (idx_embedding)")
                        cursor.execute(FORCE_SESSION)
                        forced, forced_index, _ = run(cursor, forced_sql,
                                                      params)
                        cursor.execute(RESET_SESSION)
                        exact, _, _ = run(cursor, *build_query(
                            vector, limit, exact=True, **{name: value}))
                        expected = min(limit, matches)
                        rows.append({
                            "filter": name, "value": value,
                            "matching_chunks": matches, "question": qid,
                            "limit": limit, "expected_rows": expected,
                            "default_plan_uses_index": used_index,
                            "default_first_table": first,
                            "default_rows": len(default),
                            "default_overlap": len(set(default) & set(exact))
                            / len(exact) if exact else 1.0,
                            "forced_plan_uses_index": forced_index,
                            "forced_rows": len(forced),
                            "forced_overlap": len(set(forced) & set(exact))
                            / len(exact) if exact else 1.0,
                            "exact_rows": len(exact),
                        })
    finally:
        connection.close()

    out = PROJECT_ROOT / "results" / "filter_selectivity.csv"
    out.parent.mkdir(exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    summary = []
    for low, high in BUCKETS:
        for limit in LIMITS:
            group = [r for r in rows if low <= r["matching_chunks"] < high
                     and r["limit"] == limit]
            if not group:
                continue
            # Forced columns: only searches where the index was really used.
            forced = [r for r in group if r["forced_plan_uses_index"]]
            summary.append({
                "matching_chunks": (f"{low}-{high - 1}" if high < 10**9
                                    else f"{low}+"),
                "limit": limit, "searches": len(group),
                "default_uses_index": round(mean(
                    r["default_plan_uses_index"] for r in group), 3),
                "default_short": round(mean(
                    r["default_rows"] < r["expected_rows"] for r in group), 3),
                "default_recall": round(mean(
                    r["default_overlap"] for r in group), 4),
                "forced_searches": len(forced),
                "forced_short": round(mean(
                    r["forced_rows"] < r["expected_rows"] for r in forced), 3)
                if forced else None,
                "forced_short_count": sum(
                    r["forced_rows"] < r["expected_rows"] for r in forced),
                "forced_recall": round(mean(
                    r["forced_overlap"] for r in forced), 4)
                if forced else None,
            })
    summary_out = out.with_name("filter_selectivity_summary.csv")
    with open(summary_out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)

    print(f"{len(filters)} filters x {len(vectors)} questions x "
          f"{len(LIMITS)} limits = {len(rows)} searches\n")
    print(f"{'matching chunks':>16}{'limit':>6}{'n':>6}"
          f"{'index used':>11}{'default short':>14}{'default recall':>15}"
          f"{'forced short':>13}{'forced recall':>14}")
    for s in summary:
        forced_cols = (f"{s['forced_short']:>13.0%}{s['forced_recall']:>14.3f}"
                       if s["forced_searches"] else f"{'-':>13}{'-':>14}")
        print(f"{s['matching_chunks']:>16}{s['limit']:>6}{s['searches']:>6}"
              f"{s['default_uses_index']:>11.0%}{s['default_short']:>14.0%}"
              f"{s['default_recall']:>15.3f}" + forced_cols)
    skipped = sum(not r["forced_plan_uses_index"] for r in rows)
    print(f"\nForced plan did not use the index in {skipped} of {len(rows)} "
          "searches (left out of the forced columns).")
    print("\n'short' = fewer rows than min(limit, matching chunks); "
          "'recall' = share of the exact top rows also returned.")
    print(f"Wrote {summary_out}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
