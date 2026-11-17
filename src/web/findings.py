"""The /findings page data, read from results/ (nothing is typed in by hand).

Every number the page shows comes from a CSV or JSON file that the
experiment scripts write (scripts/run_experiments.sh). If a file is
missing, its part of the page is left out instead of showing old numbers.
"""

import csv
import json
import re
from pathlib import Path

GROUPS = ["named", "unnamed", "reworded", "cross_article", "filtered"]
SYSTEMS = ["vector_hnsw", "hybrid_rrf", "fulltext"]


def _csv(results, name):
    path = Path(results) / name
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(value, digits=4):
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _quality(summary):
    by = {(r["system"], r["questions_group"]): r for r in summary}
    out = {"groups": [], "systems": SYSTEMS}
    for group in ["answerable"] + GROUPS:
        row = {"group": group,
               "questions": int(by[("vector_hnsw", group)]["questions"])}
        for system in SYSTEMS:
            r = by.get((system, group))
            if r:
                row[system] = {"chunk_hit@5": _f(r["chunk_hit@5"]),
                               "chunk_mrr@10": _f(r["chunk_mrr@10"]),
                               "article_hit@5": _f(r["article_hit@5"])}
        out["groups"].append(row)
    no_filter = by.get(("vector_hnsw_no_filter", "filtered"))
    if no_filter:
        out["filter_lift"] = {
            "questions": int(no_filter["questions"]),
            "without": _f(no_filter["chunk_hit@5"]),
            "with": _f(by[("vector_hnsw", "filtered")]["chunk_hit@5"]),
        }
    return out


def _unanswerable(per_question, env):
    points = {"answerable": [], "unanswerable": []}
    for r in per_question:
        if r["system"] == "vector_exact" and r["type"] != "filtered":
            key = "unanswerable" if r["type"] == "unanswerable" else "answerable"
            points[key].append({"id": r["id"], "distance": _f(r["top1_value"])})
    info = env.get("unanswerable", {})
    return {
        "points": points,
        "cutoff": _f(info.get("cutoff_keeping_all_answerable")),
        "rejected": info.get("unanswerable_rejected"),
        "not_rejected": info.get("unanswerable_not_rejected", []),
    }


def _index_params(rows):
    curves = {}
    for r in rows:
        if r["build"] == "main":
            continue
        key = (int(r["M"]), int(r["ef_search"]))
        curves.setdefault(key, []).append(r)
    out = []
    for (m, ef), rs in sorted(curves.items()):
        recalls = [float(r["recall_at_10"]) for r in rs]
        ms = [float(r["median_ms"]) for r in rs]
        out.append({"M": m, "ef_search": ef, "builds": len(rs),
                    "recall": round(sum(recalls) / len(rs), 4),
                    "recall_min": min(recalls), "recall_max": max(recalls),
                    "median_ms": round(sum(ms) / len(ms), 3)})
    return out


def _fast_path(rows):
    return [{"limit": int(r["limit"]), "form": r["form"],
             "questions": int(r["questions"]),
             "overlap": _f(r["mean_overlap_with_exact"]),
             "short": int(r["short_results"]),
             "median_ms": _f(r["median_ms"], 2), "p95_ms": _f(r["p95_ms"], 2)}
            for r in rows]


def _db_size(results):
    path = Path(results) / "db_size.txt"
    if not path.exists():
        return None
    parts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*(.+?)\s*\|\s*([\d.]+)\s*\|", line)
        if m:
            parts.append({"part": m.group(1) if m.group(1) != "NULL"
                          else "total", "mb": float(m.group(2))})
    return parts


def _repro(results):
    """Versions each bug reproduced on, and the telling output line."""
    folder = Path(results) / "repro"
    if not folder.exists():
        return None
    bugs = {"cascade": {"versions": []}, "alter_fk": {"versions": []}}
    for path in sorted(folder.glob("*.txt")):
        version, _, name = path.stem.partition("-")
        text = path.read_text(encoding="utf-8")
        if "cascade" in name:
            m = re.search(r"1\. after cascade delete\s*\|\s*(\d+)\s*\|"
                          r"\s*(\d+)\s*\|\s*(\d+)", text)
            if m:
                bugs["cascade"]["versions"].append(version)
                bugs["cascade"]["evidence"] = {
                    "rows_left": int(m.group(1)),
                    "index_search": int(m.group(2)),
                    "exact_search": int(m.group(3))}
        elif "alter_fk" in name:
            m = re.search(r"1\. with vector index\s*\|\s*(.+?)\s*\|", text)
            e = re.search(r"\(errno: (\d+)", text)
            if m:
                bugs["alter_fk"]["versions"].append(version)
                bugs["alter_fk"]["evidence"] = {
                    "foreign_keys_after_alter": m.group(1),
                    "errno": int(e.group(1)) if e else None}
    return bugs


def cutoff(results):
    """The distance cut-off from the evaluation, with how many
    unanswerable questions it let through: {value, passed, of}, or None."""
    path = Path(results) / "environment.json"
    try:
        u = json.loads(path.read_text(encoding="utf-8"))["unanswerable"]
        passed = len(u["unanswerable_not_rejected"])
        return {"value": float(u["cutoff_keeping_all_answerable"]),
                "passed": passed, "of": passed + int(u["unanswerable_rejected"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def transactions(results):
    """The recorded output of src/demo_transactions.py as replay steps.

    A line at column 0 starting with a number opens a part ("1. INSERT
    ..."); each line indented by two spaces is a step; deeper lines are
    that step's details. Nothing is run: the web app only replays what
    the script printed when it ran against the database."""
    path = Path(results) / "demo_transactions.txt"
    if not path.exists():
        return None
    intro, steps, part = [], [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        text = line.strip()
        if indent == 0 and re.match(r"\d+\.", text):
            part = text
        elif indent == 0:
            (steps[-1]["lines"] if part and steps else intro).append(text)
        elif indent == 2 and part:
            steps.append({"part": part, "title": text, "lines": []})
        elif steps:
            steps[-1]["lines"].append(text)
    return {"source": "results/demo_transactions.txt", "intro": intro,
            "steps": steps}


def questions(path):
    """The evaluation questions, without their answer labels."""
    path = Path(path)
    if not path.exists():
        return []
    keep = ("id", "type", "question", "filters", "expected_articles")
    return [{k: q[k] for k in keep if k in q}
            for q in json.loads(path.read_text(encoding="utf-8"))]


def staleness(env, live):
    """Do the results describe the live database? Exact when the results
    store a data_version (newer runs of evaluate_search.py); otherwise
    only the chunk count and the model can be compared."""
    if not live:
        return {"live": None, "results": env.get("data_version"),
                "stale": None, "checked": []}
    if env.get("data_version"):
        return {"live": live["data_version"], "results": env["data_version"],
                "stale": env["data_version"] != live["data_version"],
                "checked": ["data_version"]}
    stale = (env.get("chunks") != live["chunks"]
             or env.get("embedding_model") != live["model"])
    return {"live": live["data_version"], "results": None, "stale": stale,
            "checked": ["chunks", "model"]}


def load(results):
    """Everything the findings page needs, from the files in results/."""
    results = Path(results)
    env_path = results / "environment.json"
    env = (json.loads(env_path.read_text(encoding="utf-8"))
           if env_path.exists() else {})
    out = {"environment": env, "files": {}}

    summary = _csv(results, "eval_summary.csv")
    if summary:
        out["quality"] = _quality(summary)
        out["files"]["quality"] = "results/eval_summary.csv"
    confidence = _csv(results, "eval_confidence.csv")
    if confidence:
        out["confidence"] = [{"method": r["method"], "metric": r["metric"],
                              "value": _f(r["value"], 3),
                              "low": _f(r["ci95_low"], 3),
                              "high": _f(r["ci95_high"], 3)}
                             for r in confidence]
    latency = _csv(results, "latency_summary.csv")
    if latency:
        out["latency"] = [{"stage": r["stage"], "samples": int(r["samples"]),
                           "median_ms": _f(r["median_ms"], 2),
                           "p95_ms": _f(r["p95_ms"], 2)} for r in latency]
    per_question = _csv(results, "eval_per_question.csv")
    if per_question:
        out["unanswerable"] = _unanswerable(per_question, env)
    fast = _csv(results, "fast_path.csv")
    if fast:
        out["fast_path"] = _fast_path(fast)
    fast16 = _csv(results, "fast_path_cache16.csv")
    if fast16:
        out["fast_path_cache16"] = _fast_path(fast16)
    params = _csv(results, "index_params.csv")
    if params:
        out["index_params"] = _index_params(params)
        out["index_main"] = [{"M": int(r["M"]), "ef_search": int(r["ef_search"]),
                              "recall": _f(r["recall_at_10"]),
                              "median_ms": _f(r["median_ms"], 3)}
                             for r in params if r["build"] == "main"]
    models = _csv(results, "model_comparison.csv")
    if models:
        out["models"] = [{"model": r["model"], "group": r["questions_group"],
                          "questions": int(r["questions"]),
                          "chunk_hit@5": _f(r["chunk_hit@5"]),
                          "chunk_mrr@10": _f(r["chunk_mrr@10"])}
                         for r in models]
    selectivity = _csv(results, "filter_selectivity_summary.csv")
    if selectivity:
        out["selectivity"] = [{
            "matching_chunks": r["matching_chunks"], "limit": int(r["limit"]),
            "searches": int(r["searches"]),
            "default_uses_index": _f(r["default_uses_index"]),
            "default_short": _f(r["default_short"]),
            "forced_short": _f(r["forced_short"]),
            "forced_recall": _f(r["forced_recall"])} for r in selectivity]
    out["db_size"] = _db_size(results)
    out["bugs"] = _repro(results)
    return out
