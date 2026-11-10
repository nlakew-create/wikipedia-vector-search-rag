"""95% confidence intervals for the evaluation's quality numbers.

Reads results/eval_per_question.csv (written by evaluate_search.py) and
resamples the answerable questions with replacement (10,000 times, fixed
seed). For each method it reports chunk hit@5 and chunk MRR@10 with a 95%
percentile interval, and for three pairs of methods the paired difference
(the same resampled questions for both), so "B is better than A" can be
checked: if the interval of the difference contains 0, the 96 questions
cannot tell the two methods apart.

    python src/bootstrap_ci.py
Writes results/eval_confidence.csv.
"""

import csv

import numpy as np

from db import PROJECT_ROOT
from evaluate_search import K

RESULTS = PROJECT_ROOT / "results"
SYSTEMS = ["vector_hnsw", "fulltext", "hybrid_rrf"]
PAIRS = [("hybrid_rrf", "vector_hnsw"), ("vector_hnsw", "fulltext"),
         ("hybrid_rrf", "fulltext")]
RESAMPLES = 10_000


def metrics(row):
    rank = int(row["chunk_rank"]) if row["chunk_rank"] else None
    return (float(rank is not None and rank <= 5),
            1.0 / rank if rank is not None and rank <= K else 0.0)


def main():
    with open(RESULTS / "eval_per_question.csv", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["type"] != "unanswerable"]
    ids = sorted({r["id"] for r in rows})
    values = {s: np.array([metrics(next(r for r in rows if r["id"] == i
                                        and r["system"] == s)) for i in ids])
              for s in SYSTEMS}

    rng = np.random.default_rng(2026)
    samples = rng.integers(0, len(ids), size=(RESAMPLES, len(ids)))

    out = []
    for name, data in ([(s, values[s]) for s in SYSTEMS]
                       + [(f"{a} - {b}", values[a] - values[b])
                          for a, b in PAIRS]):
        means = data[samples].mean(axis=1)  # (RESAMPLES, 2)
        for column, metric in enumerate(("chunk_hit@5", f"chunk_mrr@{K}")):
            low, high = np.percentile(means[:, column], [2.5, 97.5])
            out.append({"method": name, "metric": metric,
                        "questions": len(ids),
                        "value": round(float(data[:, column].mean()), 3),
                        "ci95_low": round(float(low), 3),
                        "ci95_high": round(float(high), 3)})

    with open(RESULTS / "eval_confidence.csv", "w", newline="",
              encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(out[0]))
        writer.writeheader()
        writer.writerows(out)
    for r in out:
        print(f"{r['method']:26}{r['metric']:14}{r['value']:>7.3f}  "
              f"[{r['ci95_low']:.3f}, {r['ci95_high']:.3f}]")
    print(f"Wrote {RESULTS / 'eval_confidence.csv'}")


if __name__ == "__main__":
    main()
