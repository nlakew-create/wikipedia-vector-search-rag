"""Draw the README charts from the CSV files written by evaluate_search.py.

    python src/plot_evaluation.py

Writes docs/eval_quality.png, docs/eval_latency.png,
docs/eval_unanswerable.png and, if src/compare_models.py has been run,
docs/model_comparison.png, and if src/experiment_index_params.py has been
run, docs/index_params.png.
"""

import csv
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from db import PROJECT_ROOT  # noqa: E402

RESULTS = PROJECT_ROOT / "results"
DOCS = PROJECT_ROOT / "docs"

# Black and white (docs/ui-design.md: charts never use colour). Series are
# told apart by fill, hatching, dash and marker shape, and carry direct
# labels instead of a legend.
SURFACE = "#ffffff"
TEXT = "#000000"
TEXT_2 = "#595959"
GRID = "#d9d9d9"
VECTOR = "#000000"
KEYWORD = "#ffffff"   # white with a black edge
HYBRID = "#8c8c8c"
BGE = "#000000"
MINILM = "#ffffff"
EDGE = dict(edgecolor=TEXT, linewidth=0.8)
HATCH = {KEYWORD: "////"}

GROUPS = ["named", "unnamed", "reworded", "cross_article", "filtered"]
# Each M has its own grey and dash; M=16, our setting, is solid black.
M_COLORS = {4: "#b3b3b3", 8: "#808080", 16: "#000000", 32: "#404040"}
M_STYLES = {4: ":", 8: "--", 16: "-", 32: "-."}
M_MARKERS = {4: "v", 8: "s", 16: "o", 32: "^"}

matplotlib.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica Neue", "Helvetica", "Segoe UI", "Arial",
                        "Liberation Sans", "DejaVu Sans"],
    "font.weight": "regular",
    "axes.titleweight": "bold",
    "hatch.linewidth": 0.6,
})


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
                        hatch=HATCH.get(color), **EDGE)
                top = i == len(GROUPS) - 1
                ax.text(v + 0.015, i + offset,
                        f"{v:.2f}  {label}" if top else f"{v:.2f}",
                        va="center", fontsize=7.5,
                        color=TEXT if top else TEXT_2)
        ax.set_xlim(0, 1.12)
        ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0])
        ax.set_title(title, loc="left", color=TEXT, fontsize=11)
    axes[0].set_yticks(range(len(GROUPS)))
    axes[0].set_yticklabels([f"{g.replace('_', ' ')} (n={n_by_group[g]})"
                             for g in reversed(GROUPS)], color=TEXT)
    fig.tight_layout()
    DOCS.mkdir(exist_ok=True)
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
        ax.plot([median_ms, p95], [i, i], color=VECTOR, linewidth=2.5)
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
        edge = TEXT if color == KEYWORD else SURFACE
        values = sorted(points[key])
        # Small vertical spread so equal values do not hide each other.
        ys = [i + ((j % 5) - 2) * 0.06 for j in range(len(values))]
        ax.scatter(values, ys, s=40, color=color, edgecolors=edge,
                   linewidths=1.5, zorder=3)
    cut = env["unanswerable"]["cutoff_keeping_all_answerable"]
    ax.axvline(cut, color=TEXT_2, linewidth=1, linestyle="--")
    # Label on the side of the line with more room, so it is not cut off.
    left, right = ax.get_xlim()
    on_left = cut - left > right - cut
    label = f"cut-off keeping all unfiltered answerable: {cut:.3f}"
    ax.text(cut, 1.45, f"{label} " if on_left else f" {label}",
            color=TEXT_2, fontsize=8, va="bottom",
            ha="right" if on_left else "left")
    ax.set_yticks([0, 1])
    ax.set_yticklabels([f"unanswerable (n={len(points['unanswerable'])})",
                        f"unfiltered answerable (n={len(points['answerable'])})"],
                       color=TEXT)
    ax.set_ylim(-0.5, 1.7)
    ax.set_xlabel("Cosine distance of the best chunk (lower = closer)",
                  color=TEXT_2)
    ax.set_title("Can a distance cut-off say \"not in the collection\"?",
                 loc="left", color=TEXT, fontsize=11)
    save(fig, "eval_unanswerable.png")


def model_chart():
    """Chunk hit@5 and MRR per question type, MiniLM vs bge-small."""
    rows = read_csv("model_comparison.csv")
    timing = {(r["model"], r["stage"]): r
              for r in read_csv("model_comparison_timing.csv")}
    value = {(r["model"], r["questions_group"], m): float(r[m])
             for r in rows for m in ("chunk_hit@5", "chunk_mrr@10")}
    n = {r["questions_group"]: r["questions"] for r in rows
         if r["model"] == "minilm"}
    groups = ["answerable"] + GROUPS
    fig, axes = plt.subplots(1, 2, figsize=(10, 5.4), dpi=150, sharey=True)
    fig.patch.set_facecolor(SURFACE)
    height = 0.38
    step = height / 2 + 0.01
    models = ((step, "minilm", MINILM, "all-MiniLM-L6-v2"),
              (-step, "bge", BGE, "bge-small-en-v1.5"))
    for ax, metric, title in ((axes[0], "chunk_hit@5", "Chunk hit@5"),
                              (axes[1], "chunk_mrr@10", "Chunk MRR")):
        style(ax)
        for i, group in enumerate(reversed(groups)):
            for offset, model, color, label in models:
                v = value[(model, group, metric)]
                ax.barh(i + offset, v, height, color=color, **EDGE)
                top = i == len(groups) - 1
                ax.text(v + 0.015, i + offset,
                        f"{v:.2f}  {label}" if top else f"{v:.2f}",
                        va="center", fontsize=7.5,
                        color=TEXT if top else TEXT_2)
        ax.set_xlim(0, 1.12)
        ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0])
        ax.set_title(title, loc="left", color=TEXT, fontsize=11)
    axes[0].set_yticks(range(len(groups)))
    axes[0].set_yticklabels([f"{g.replace('_', ' ')} (n={n[g]})"
                             for g in reversed(groups)], color=TEXT)
    speed = ", ".join(
        f"{label}: {timing[(m, 'embed all chunks')]['chunks_per_second']} "
        f"chunks/s" for _, m, _, label in models)
    fig.text(0.99, 0.975, f"Embedding speed (CPU) - {speed}", ha="right",
             va="top", fontsize=8, color=TEXT_2)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(DOCS / "model_comparison.png", facecolor=SURFACE)
    plt.close(fig)
    print(f"Wrote {DOCS / 'model_comparison.png'}")


def index_chart():
    """Recall@10 and median latency vs mhnsw_ef_search, one line per M.
    Line = mean over builds; band = min to max over builds."""
    rows = [r for r in read_csv("index_params.csv") if r["build"] != "main"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.6), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    panels = ((axes[0], "recall_at_10", "Recall@10 vs exact search "
               "(band: min-max over 3 builds)"),
              (axes[1], "median_ms", "Median ms per search"))
    for ax, key, title in panels:
        style(ax)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ends = []
        for m, color in M_COLORS.items():
            efs = sorted({int(r["ef_search"]) for r in rows
                          if int(r["M"]) == m})
            if not efs:
                continue
            means, lows, highs = [], [], []
            for ef in efs:
                v = [float(r[key]) for r in rows
                     if int(r["M"]) == m and int(r["ef_search"]) == ef]
                means.append(sum(v) / len(v))
                lows.append(min(v))
                highs.append(max(v))
            ax.fill_between(efs, lows, highs, color=color, alpha=0.18,
                            linewidth=0)
            ax.plot(efs, means, color=color, linewidth=2.2 if m == 16 else 1.6,
                    linestyle=M_STYLES[m], marker=M_MARKERS[m],
                    markersize=5, markeredgecolor=SURFACE,
                    markeredgewidth=1.2)
            ends.append([means[-1], m, efs[-1]])
        # Direct labels at the line ends, pushed apart if they would overlap.
        if key == "median_ms":   # log axis: push upwards by a factor
            ends.sort()
            for a, b in zip(ends, ends[1:]):
                b[0] = max(b[0], a[0] * 1.12)
        else:                    # recall tops out at 1: push downwards
            ends.sort(reverse=True)
            low, high = ax.get_ylim()
            gap = 0.04 * (high - low)
            for a, b in zip(ends, ends[1:]):
                b[0] = min(b[0], a[0] - gap)
        for y_end, m, ef_end in ends:
            ax.annotate(f"M={m}", (ef_end, y_end), xytext=(6, 0),
                        textcoords="offset points", va="center",
                        fontsize=8, color=TEXT, annotation_clip=False,
                        fontweight="bold" if m == 16 else "normal")
        ax.set_xscale("log", base=2)
        ax.set_xticks(efs)
        ax.xaxis.set_major_formatter(matplotlib.ticker.ScalarFormatter())
        ax.xaxis.set_minor_locator(matplotlib.ticker.NullLocator())
        ax.set_xlabel("mhnsw_ef_search", color=TEXT_2)
        ax.set_title(title, loc="left", color=TEXT, fontsize=10)
    axes[0].axhline(0.95, color=TEXT_2, linewidth=0.8, linestyle=":")
    axes[1].set_yscale("log")
    axes[1].yaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    axes[1].set_yticks([0.25, 0.5, 1, 2, 4])
    axes[1].yaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g} ms"))
    fig.text(0.99, 0.975, "10,417 chunks, bge-small, 102 questions x 5 runs, "
             "chunks-only query", ha="right", va="top", fontsize=8,
             color=TEXT_2)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(DOCS / "index_params.png", facecolor=SURFACE)
    plt.close(fig)
    print(f"Wrote {DOCS / 'index_params.png'}")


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
    if (RESULTS / "model_comparison.csv").exists():
        model_chart()
    if (RESULTS / "index_params.csv").exists():
        index_chart()


if __name__ == "__main__":
    main()
