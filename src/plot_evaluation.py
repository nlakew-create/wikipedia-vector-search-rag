"""Draw the README charts from the CSV files written by evaluate_search.py.

    python src/plot_evaluation.py

Writes docs/eval_quality.png, docs/eval_latency.png and
docs/eval_unanswerable.png.
"""

import csv
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from db import PROJECT_ROOT  # noqa: E402

RESULTS = PROJECT_ROOT / "results"
DOCS = PROJECT_ROOT / "docs"

# Validated categorical slots 1-3 (blue, orange, aqua) on the light surface.
SURFACE = "#fcfcfb"
TEXT = "#0b0b0b"
TEXT_2 = "#52514e"
GRID = "#e4e3df"
VECTOR = "#2a78d6"
KEYWORD = "#eb6834"
HYBRID = "#1baf7a"

GROUPS = ["named", "unnamed", "reworded", "cross_article", "filtered"]


def read_csv(name):
    with open(RESULTS / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def style(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT_2, length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def new_figure(width, height):
    fig, ax = plt.subplots(figsize=(width, height), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    style(ax)
    return fig, ax


def save(fig, name):
    DOCS.mkdir(exist_ok=True)
    fig.tight_layout()
    fig.savefig(DOCS / name, facecolor=SURFACE)
    plt.close(fig)
    print(f"Wrote {DOCS / name}")


def quality_chart(summary, n_by_group):
    """Chunk hit@5 and chunk MRR per question type, side by side."""
    fig, axes = plt.subplots(1, 2, figsize=(10, 5.4), dpi=150, sharey=True)
    fig.patch.set_facecolor(SURFACE)
    height = 0.26
    step = height + 0.02  # small gap between adjacent bars
    systems = ((step, "vector_hnsw", VECTOR, "Vector (HNSW)"),
               (0, "fulltext", KEYWORD, "FULLTEXT"),
               (-step, "hybrid_rrf", HYBRID, "Hybrid (RRF)"))
    for ax, metric, title in (
            (axes[0], "chunk_hit@5", "Chunk hit@5"),
            (axes[1], "chunk_mrr@10", "Chunk MRR (1 / rank of first hit)")):
        style(ax)
        value = {(r["system"], r["questions_group"]): float(r[metric])
                 for r in summary}
        for i, group in enumerate(reversed(GROUPS)):
            for offset, system, color, label in systems:
                v = value[(system, group)]
                ax.barh(i + offset, v, height, color=color,
                        label=label if i == 0 else None)
                ax.text(v + 0.015, i + offset, f"{v:.2f}", va="center",
                        fontsize=7.5, color=TEXT_2)
        ax.set_xlim(0, 1.12)
        ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0])
        ax.set_title(title, loc="left", color=TEXT, fontsize=11)
    axes[0].set_yticks(range(len(GROUPS)))
    axes[0].set_yticklabels([f"{g.replace('_', ' ')} (n={n_by_group[g]})"
                             for g in reversed(GROUPS)], color=TEXT)
    fig.legend(*axes[0].get_legend_handles_labels(), frameon=False,
               loc="upper left", bbox_to_anchor=(0.01, 1.0), ncol=3,
               labelcolor=TEXT)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    DOCS.mkdir(exist_ok=True)
    # Not save(): its tight_layout() would drop the room kept for the legend.
    fig.savefig(DOCS / "eval_quality.png", facecolor=SURFACE)
    plt.close(fig)
    print(f"Wrote {DOCS / 'eval_quality.png'}")


def latency_chart(latency, env):
    """Median with p95 as a whisker, one row per stage."""
    rows = list(reversed(latency))
    fig, ax = new_figure(7.5, 2.8)
    xmax = max(float(r["p95_ms"]) for r in rows) * 1.45
    for i, row in enumerate(rows):
        median_ms, p95 = float(row["median_ms"]), float(row["p95_ms"])
        ax.plot([median_ms, p95], [i, i], color=VECTOR, linewidth=2)
        ax.plot(median_ms, i, "o", color=VECTOR, markersize=8,
                markeredgecolor=SURFACE, markeredgewidth=2)
        ax.text(p95 + xmax * 0.015, i, f"{median_ms:.1f} ms (p95 {p95:.1f})",
                va="center", fontsize=8, color=TEXT_2)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([r["stage"] for r in rows], color=TEXT)
    ax.set_xlim(0, xmax)
    ax.set_xlabel(f"Milliseconds per query, {rows[0]['samples']} samples "
                  "each (dot = median, line to p95)", color=TEXT_2)
    ax.set_title(f"Latency, {env['chunks']} chunks, MariaDB "
                 f"{env['mariadb_version'].split('-')[0]}, {env['cpu']}",
                 loc="left", color=TEXT, fontsize=11)
    save(fig, "eval_latency.png")


def unanswerable_chart(per_question, env):
    """Top-1 distance of answerable vs unanswerable questions."""
    points = {"answerable": [], "unanswerable": []}
    for r in per_question:
        if r["system"] == "vector_exact" and r["type"] != "filtered":
            key = ("unanswerable" if r["type"] == "unanswerable"
                   else "answerable")
            points[key].append(float(r["top1_value"]))
    fig, ax = new_figure(7.5, 2.4)
    for i, (key, color) in enumerate((("unanswerable", KEYWORD),
                                      ("answerable", VECTOR))):
        values = sorted(points[key])
        # Small vertical spread so equal values do not hide each other.
        ys = [i + ((j % 5) - 2) * 0.06 for j in range(len(values))]
        ax.scatter(values, ys, s=40, color=color, edgecolors=SURFACE,
                   linewidths=1.5, zorder=3)
    cut = env["unanswerable"]["cutoff_keeping_all_answerable"]
    ax.axvline(cut, color=TEXT_2, linewidth=1, linestyle="--")
    ax.text(cut, 1.45, f" loosest cut-off that keeps all answerable: "
            f"{cut:.2f}", color=TEXT_2, fontsize=8, va="bottom")
    ax.set_yticks([0, 1])
    ax.set_yticklabels([f"unanswerable (n={len(points['unanswerable'])})",
                        f"answerable (n={len(points['answerable'])})"],
                       color=TEXT)
    ax.set_ylim(-0.5, 1.7)
    ax.set_xlabel("Cosine distance of the best chunk (lower = closer)",
                  color=TEXT_2)
    ax.set_title("Can a distance cut-off say \"not in the collection\"?",
                 loc="left", color=TEXT, fontsize=11)
    save(fig, "eval_unanswerable.png")


def main():
    summary = read_csv("eval_summary.csv")
    per_question = read_csv("eval_per_question.csv")
    latency = read_csv("latency_summary.csv")
    env = json.loads((RESULTS / "environment.json").read_text())
    n_by_group = {r["questions_group"]: r["questions"] for r in summary
                  if r["system"] == "vector_hnsw"}
    quality_chart(summary, n_by_group)
    latency_chart(latency, env)
    unanswerable_chart(per_question, env)


if __name__ == "__main__":
    main()
