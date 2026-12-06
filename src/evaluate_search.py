"""Measure retrieval quality and latency against a labelled question set.

Four ways to search the same chunks are compared:
  vector_hnsw   the production query from search.py (HNSW vector index)
  vector_exact  the same query with IGNORE INDEX: every distance computed,
                so it is the ground truth for the approximate index
  fulltext      InnoDB FULLTEXT (MATCH ... AGAINST), a keyword baseline
  hybrid_rrf    vector + FULLTEXT fused with Reciprocal Rank Fusion in
                one statement (search.build_hybrid_query)

Each question in data/evaluation_questions.json names the articles that
answer it and a few answer phrases. A chunk is "relevant" when it comes
from an expected article and contains at least one answer phrase
(case-insensitive). "also_relevant" lists other articles that also
answer the question, each with its own phrases: they count for hit@k
and MRR, but article recall only counts the expected articles.

Question types: named (article named in the question), unnamed (not
named, but often the article's own words), reworded (not named, key
words replaced), cross_article, filtered (a SQL filter is applied) and
unanswerable. Quality is measured at two levels:
  article level: is a chunk from an expected article in the top k?
  chunk level:   is a relevant chunk in the top k?

Latency: the first run of every query is a warm-up and is not timed
(model loading is also excluded). Then each query runs --repeats more
times. Only the database call (execute + fetch) is timed; embedding the
question is timed separately.

Writes results/eval_per_question.csv, results/eval_summary.csv,
results/latency_samples.csv, results/latency_summary.csv and
results/environment.json. Run src/plot_evaluation.py for the charts.

    python src/evaluate_search.py            # 5 timed repeats
    python src/evaluate_search.py --repeats 10
    python src/evaluate_search.py --output-dir /tmp/wiki-benchmark
"""

import argparse
import csv
import json
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median
from time import perf_counter

import numpy as np
import pymysql

from db import PROJECT_ROOT
from embedding_model import MODEL_NAME, query_text
from web import version as fingerprint
from search import (EF_SEARCH, build_hybrid_query, build_keyword_query,
                    build_query,
                    connect_for_search,
                    get_model, to_vector_bytes)

K = 10
SYSTEMS = ["vector_hnsw", "vector_exact", "fulltext", "hybrid_rrf"]
QUESTION_TYPES = ["named", "unnamed", "reworded", "cross_article", "filtered",
                  "unanswerable"]
RESULTS_DIR = PROJECT_ROOT / "results"


def timed_system_order(question_index, repeat_index):
    """Rotate which method runs first across questions and timed repeats."""
    start = (question_index + repeat_index) % len(SYSTEMS)
    return SYSTEMS[start:] + SYSTEMS[:start]


def load_questions():
    path = PROJECT_ROOT / "data" / "evaluation_questions.json"
    questions = json.loads(path.read_text(encoding="utf-8"))
    ids = [q["id"] for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("Question ids must be unique.")
    for q in questions:
        if q["type"] not in QUESTION_TYPES:
            raise ValueError(f"{q['id']}: unknown type {q['type']}")
        answerable = q["type"] != "unanswerable"
        if answerable != bool(q["expected_articles"]):
            raise ValueError(f"{q['id']}: only unanswerable questions "
                             "may have no expected articles")
    return questions


def label_relevant_chunks(cursor, questions):
    """Find the relevant chunk ids for each question from the live data,
    so the labels stay valid after the chunks are rebuilt."""
    cursor.execute("SELECT COUNT(*) FROM information_schema.STATISTICS "
                   "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = "
                   "'chunks' AND INDEX_NAME = 'ft_content'")
    if not cursor.fetchone()[0]:
        raise ValueError(
            "The FULLTEXT baseline needs an index that databases created "
            "before it was added to sql/schema.sql do not have. Run once: "
            "ALTER TABLE chunks ADD FULLTEXT INDEX ft_content (content);")
    cursor.execute("SELECT c.id, a.title, c.content FROM chunks AS c "
                   "JOIN articles AS a ON a.id = c.article_id")
    chunks = cursor.fetchall()
    titles = {title for _, title, _ in chunks}

    for q in questions:
        # Phrases per article: the expected articles share answer_phrases;
        # each also_relevant article has its own.
        phrases_by_article = {t: q["answer_phrases"]
                              for t in q["expected_articles"]}
        phrases_by_article.update(q.get("also_relevant", {}))
        missing = set(phrases_by_article) - titles
        if missing:
            raise ValueError(f"{q['id']}: articles not in the database: "
                             f"{', '.join(sorted(missing))}")
        q["relevant_chunks"] = set()
        for article, phrases in phrases_by_article.items():
            found = {
                chunk_id for chunk_id, title, content in chunks
                if title == article
                and any(p.lower() in content.lower() for p in phrases)
            }
            if not found:
                raise ValueError(f"{q['id']}: no chunk of {article} "
                                 "contains an answer phrase; fix the label")
            q["relevant_chunks"] |= found
        q["accepted_articles"] = set(phrases_by_article)
    return len(chunks)


def query_for(system, q, vector, limit=K, use_filters=True):
    filters = q.get("filters", {}) if use_filters else {}
    if system == "fulltext":
        return build_keyword_query(q["question"], limit, **filters)
    if system == "hybrid_rrf":
        return build_hybrid_query(q["question"], vector, limit, **filters)
    return build_query(vector, limit, exact=(system == "vector_exact"),
                       **filters)


def run_query(cursor, sql, params):
    start = perf_counter()
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    return rows, (perf_counter() - start) * 1000


def first_rank(rows, is_match):
    for rank, row in enumerate(rows, start=1):
        if is_match(row):
            return rank
    return None


def score(q, rows, exact_ids=None):
    """Per-question metrics for one system's top-K rows."""
    ids = [row["chunk_id"] for row in rows]
    titles = [row["title"] for row in rows]
    expected = set(q["expected_articles"])
    accepted = q["accepted_articles"]
    relevant = q["relevant_chunks"]
    top = rows[0] if rows else None

    result = {
        "returned": len(rows),
        "top1_title": titles[0] if rows else "",
        # distance for vector search (lower is closer), score for
        # fulltext, RRF score for hybrid
        "top1_value": (top.get("distance", top.get("score",
                                                   top.get("rrf_score")))
                       if top else None),
        "top_titles": " | ".join(titles[:5]),
    }
    if expected:
        # A hit may come from an also_relevant article; recall below
        # still asks for every expected article.
        result["article_rank"] = first_rank(
            rows, lambda r: r["title"] in accepted)
        result["chunk_rank"] = first_rank(
            rows, lambda r: r["chunk_id"] in relevant)
        for k in (5, K):
            result[f"article_recall@{k}"] = (
                len(expected & set(titles[:k])) / len(expected))
        result[f"chunk_recall@{K}"] = (
            len(relevant & set(ids)) / len(relevant))
    if exact_ids is not None:
        # Share of the exact top-K that the index also returned.
        result[f"ann_recall@{K}"] = (
            len(set(ids) & exact_ids) / len(exact_ids) if exact_ids else 1.0)
    return result


def summarise(rows):
    """Average the per-question metrics of one group of questions."""
    def hit(rank, k):
        return rank is not None and rank <= k

    def rr(rank):
        return 1 / rank if rank else 0.0

    out = {"questions": len(rows)}
    if rows and "article_rank" in rows[0]:
        for level in ("article", "chunk"):
            ranks = [r[f"{level}_rank"] for r in rows]
            for k in (1, 5, K):
                out[f"{level}_hit@{k}"] = mean(hit(x, k) for x in ranks)
            out[f"{level}_mrr@{K}"] = mean(rr(x) for x in ranks)
        out[f"article_recall@{K}"] = mean(r[f"article_recall@{K}"]
                                          for r in rows)
        out[f"chunk_recall@{K}"] = mean(r[f"chunk_recall@{K}"]
                                        for r in rows)
    if rows and f"ann_recall@{K}" in rows[0]:
        out[f"ann_recall@{K}"] = mean(r[f"ann_recall@{K}"] for r in rows)
    return out




def shell(command):
    try:
        return subprocess.run(command, capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def environment(cursor, chunk_count, repeats):
    cursor.execute("SELECT VERSION()")
    version = cursor.fetchone()["VERSION()"]
    cursor.execute("SHOW VARIABLES LIKE 'mhnsw%'")
    mhnsw = {r["Variable_name"]: r["Value"] for r in cursor.fetchall()}
    memory = shell(["sysctl", "-n", "hw.memsize"])
    docker = shell(["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}"])
    return {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mariadb_version": version,
        "mhnsw_variables": mhnsw,
        "chunks": chunk_count,
        "embedding_model": MODEL_NAME,
        # The web app's findings page compares this with the live data.
        "data_version": fingerprint.compute(cursor, MODEL_NAME,
                                            EF_SEARCH)["data_version"],
        "k": K,
        "timed_repeats_per_query": repeats,
        "timed_method_order": "rotated_by_question_and_repeat",
        "machine": platform.machine(),
        "cpu": (shell(["sysctl", "-n", "machdep.cpu.brand_string"])
                or platform.processor()),
        "ram_gb": round(int(memory) / 2**30, 1) if memory else None,
        "docker_vm": ({"cpus": int(docker.split()[0]),
                       "memory_gb": round(int(docker.split()[1]) / 2**30, 1)}
                      if docker else None),
        "os": platform.platform(),
        "python": platform.python_version(),
    }


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_results(output_dir, per_question, summary, samples, latency, env):
    output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(output_dir / "eval_per_question.csv", per_question)
    write_csv(output_dir / "eval_summary.csv", summary)
    write_csv(output_dir / "latency_samples.csv", samples)
    write_csv(output_dir / "latency_summary.csv", latency)
    (output_dir / "environment.json").write_text(
        json.dumps(env, indent=2) + "\n", encoding="utf-8")


def percentile(values, p):
    return float(np.percentile(values, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repeats", type=int, default=5,
                        help="timed runs per query after the warm-up run")
    parser.add_argument("--output-dir", type=Path, default=RESULTS_DIR,
                        help="directory for CSV and JSON output (default: results/)")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least 1")

    questions = load_questions()
    model = get_model()
    model.encode("Warm-up sentence.", normalize_embeddings=True)

    connection = connect_for_search(autocommit=True)
    try:
        with connection.cursor() as cursor:
            chunk_count = label_relevant_chunks(cursor, questions)
        with connection.cursor(pymysql.cursors.DictCursor) as cursor:
            env = environment(cursor, chunk_count, args.repeats)

            # Embed each question once; time embedding separately.
            vectors, embed_ms = {}, []
            for q in questions:
                for repeat in range(args.repeats + 1):
                    start = perf_counter()
                    embedding = model.encode(query_text(q["question"]),
                                             normalize_embeddings=True)
                    if repeat:
                        embed_ms.append((perf_counter() - start) * 1000)
                vectors[q["id"]] = to_vector_bytes(embedding)

            # Quality run (also the untimed warm-up run of each query).
            per_question = []
            for q in questions:
                vector = vectors[q["id"]]
                exact_rows, _ = run_query(
                    cursor, *query_for("vector_exact", q, vector))
                exact_ids = {r["chunk_id"] for r in exact_rows}
                for system in SYSTEMS:
                    rows = (exact_rows if system == "vector_exact" else
                            run_query(cursor,
                                      *query_for(system, q, vector))[0])
                    per_question.append({
                        "id": q["id"], "type": q["type"], "system": system,
                        **score(q, rows, exact_ids
                                if system == "vector_hnsw" else None),
                    })
                if "filters" in q:
                    # Same question without its filter: shows what the
                    # SQL predicate adds.
                    rows, _ = run_query(cursor, *query_for(
                        "vector_hnsw", q, vector, use_filters=False))
                    per_question.append({
                        "id": q["id"], "type": q["type"],
                        "system": "vector_hnsw_no_filter", **score(q, rows),
                    })

            # Timed runs. Systems take turns so no system always runs
            # first on a warm cache.
            samples = []
            for repeat in range(1, args.repeats + 1):
                for question_index, q in enumerate(questions):
                    for system in timed_system_order(question_index, repeat - 1):
                        sql, params = query_for(system, q, vectors[q["id"]])
                        _, ms = run_query(cursor, sql, params)
                        samples.append({"system": system, "id": q["id"],
                                        "type": q["type"],
                                        "repeat": repeat, "ms": ms})
    finally:
        connection.close()

    # Summaries per system and question group.
    systems = SYSTEMS + ["vector_hnsw_no_filter"]
    groups = [("answerable", lambda r: r["type"] != "unanswerable")]
    groups += [(t, lambda r, t=t: r["type"] == t)
               for t in QUESTION_TYPES if t != "unanswerable"]
    summary = []
    for system in systems:
        for group, keep in groups:
            rows = [r for r in per_question
                    if r["system"] == system and keep(r)]
            if system == "vector_hnsw_no_filter" and group != "filtered":
                continue
            if rows:
                summary.append({"system": system, "questions_group": group,
                                **summarise(rows)})

    latency = []
    for system in SYSTEMS:
        values = [s["ms"] for s in samples if s["system"] == system]
        latency.append({"stage": f"database: {system}",
                        "samples": len(values),
                        "median_ms": median(values),
                        "p95_ms": percentile(values, 95),
                        "mean_ms": mean(values)})
    latency.append({"stage": "embed question (CPU)",
                    "samples": len(embed_ms), "median_ms": median(embed_ms),
                    "p95_ms": percentile(embed_ms, 95),
                    "mean_ms": mean(embed_ms)})

    # Can a distance cut-off reject unanswerable questions?
    top1 = {"answerable": [], "unanswerable": []}
    for r in per_question:
        if r["system"] == "vector_exact" and r["type"] != "filtered":
            key = ("unanswerable" if r["type"] == "unanswerable"
                   else "answerable")
            top1[key].append(r["top1_value"])
    # Smallest cut-off that retains all unfiltered answerable questions:
    # how many unanswerable questions does it reject? (Accuracy would
    # hide the answer: there are far more answerable questions.)
    cut = max(top1["answerable"])
    passed = [r["id"] for r in per_question
              if r["system"] == "vector_exact"
              and r["type"] == "unanswerable" and r["top1_value"] <= cut]
    fulltext_empty = [r["returned"] == 0 for r in per_question
                      if r["system"] == "fulltext"
                      and r["type"] == "unanswerable"]
    env["unanswerable"] = {
        "top1_distance_median_answerable": median(top1["answerable"]),
        "top1_distance_median_unanswerable": median(top1["unanswerable"]),
        "min_unanswerable_top1_distance": min(top1["unanswerable"]),
        "cutoff_keeping_all_answerable": cut,
        "unanswerable_rejected": len(top1["unanswerable"]) - len(passed),
        "unanswerable_not_rejected": passed,
        "fulltext_returned_nothing": f"{sum(fulltext_empty)}"
                                     f"/{len(fulltext_empty)}",
    }

    ann = [r[f"ann_recall@{K}"] for r in per_question
           if r["system"] == "vector_hnsw"]
    env[f"ann_recall@{K}_all_questions"] = mean(ann)

    env["chunk_recall_denominator"] = "all_labelled_relevant_chunks"
    write_results(args.output_dir, per_question, summary, samples, latency, env)
    print_report(env, summary, latency, per_question)
    print(f"\nWrote CSV files and environment.json to {args.output_dir}")


def print_report(env, summary, latency, per_question):
    print(f"\nMariaDB {env['mariadb_version']}, {env['chunks']} chunks, "
          f"{env['cpu']}, {env['ram_gb']} GB RAM, k={K}")
    print(f"\n{'system':24}{'group':15}{'n':>4}"
          f"{'art@1':>7}{'art@5':>7}{'art@10':>7}{'artMRR':>7}"
          f"{'chk@1':>7}{'chk@5':>7}{'chk@10':>7}{'chkMRR':>7}{'ANN':>6}")
    for s in summary:
        ann = s.get(f"ann_recall@{K}")
        print(f"{s['system']:24}{s['questions_group']:15}{s['questions']:>4}"
              f"{s['article_hit@1']:>7.2f}{s['article_hit@5']:>7.2f}"
              f"{s[f'article_hit@{K}']:>7.2f}{s[f'article_mrr@{K}']:>7.2f}"
              f"{s['chunk_hit@1']:>7.2f}{s['chunk_hit@5']:>7.2f}"
              f"{s[f'chunk_hit@{K}']:>7.2f}{s[f'chunk_mrr@{K}']:>7.2f}"
              + (f"{ann:>6.2f}" if ann is not None else ""))

    print(f"\n{'stage':30}{'n':>6}{'median ms':>11}{'p95 ms':>9}")
    for row in latency:
        print(f"{row['stage']:30}{row['samples']:>6}"
              f"{row['median_ms']:>11.2f}{row['p95_ms']:>9.2f}")

    print(f"\nHNSW index vs exact search, recall@{K} over all "
          f"questions: {env[f'ann_recall@{K}_all_questions']:.3f}")
    u = env["unanswerable"]
    print(f"\nTop-1 cosine distance, median: unfiltered answerable "
          f"{u['top1_distance_median_answerable']:.3f}, unanswerable "
          f"{u['top1_distance_median_unanswerable']:.3f}. A cut-off at "
          f"{u['cutoff_keeping_all_answerable']:.3f} keeps all unfiltered answerable "
          f"question and rejects {u['unanswerable_rejected']}"
          f"/{len(u['unanswerable_not_rejected']) + u['unanswerable_rejected']}"
          f" unanswerable ones (not rejected: "
          f"{', '.join(u['unanswerable_not_rejected']) or 'none'}). FULLTEXT "
          f"returned no rows for {u['fulltext_returned_nothing']} "
          "unanswerable questions.")

    misses = [r for r in per_question if r["system"] == "vector_hnsw"
              and r["type"] != "unanswerable" and r["chunk_rank"] is None]
    if misses:
        print("\nvector_hnsw: no relevant chunk in the top 10 for:")
        for r in misses:
            print(f"  {r['id']:28} top: {r['top_titles']}")


if __name__ == "__main__":
    main()
