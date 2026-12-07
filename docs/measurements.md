# Measurements in detail

The full tables and protocols behind the summaries in the [README](../README.md). Every
number comes from a file in [`results/`](../results/).

## Chunk recall@10 correction (6 December 2026)

The archived
`eval_per_question.csv` and `eval_summary.csv` use a denominator capped at 10
for their `chunk_recall@10` column. The evaluator now divides by the total
number of labeled relevant chunks. Of the 102 benchmark questions, 22 had
more than 10 labeled relevant chunks.

The following corrected values use the **same archived search results**. We
recovered each original top-10 hit count from the archived ratio, then divided
by all labeled chunks for that question. The per-question calculations are in
[`results/eval_archived_standard_recall.csv`](../results/eval_archived_standard_recall.csv),
with all 96 answerable questions for each method:

| Search method | Archived chunk Recall@10, corrected |
| --- | ---: |
| HNSW vector search | 0.4159 |
| Exact vector search | 0.4159 |
| Full-text search | 0.2996 |
| Hybrid search (RRF) | 0.4424 |

After Quick start, regenerate this derived CSV with
`python src/reconstruct_archived_recall.py --output /tmp/archived-recall.csv`.
This uses the generated chunk text and the committed archive. It does not rerun
searches. The archived timings and CSVs remain unchanged.

A separate rerun on Apple M2 reported 0.4159, 0.4159, 0.3048, and 0.4488,
respectively. Those are from a different run, whose raw output is not included.
Chunk hit rates and HNSW overlap with exact search use separate formulas.

To save a fresh evaluation alongside the archived results, choose a new
output directory after completing Quick start:

```bash
python src/evaluate_search.py --output-dir results/local-evaluation
```

This writes the per-question results, summaries, latency samples and run
metadata to that directory. The default still writes to `results/`, which
the plotting scripts read.

## The fast path: HNSW vs exact

[`src/measure_fast_path.py`](../src/measure_fast_path.py) runs all 102 questions without
their filters, 1 warm-up + 5 timed runs. Results are in
[`results/fast_path.csv`](../results/fast_path.csv), plans in
[`results/fast_path_explain.txt`](../results/fast_path_explain.txt):

| Form (LIMIT 5 / 10) | Median ms | p95 ms | Overlap with exact | Short results |
| --- | --- | --- | --- | --- |
| fast path: derived table with `LIMIT` (production, no filter) | 1.81 / 2.06 | 2.28 / 2.51 | 0.996 / 0.996 | 0 |
| joined: `chunks STRAIGHT_JOIN articles ... LIMIT` | 6.06 / 6.19 | 7.26 / 6.74 | 1.000 / 1.000 | 0 |
| exact: `IGNORE INDEX` | 6.54 / 6.74 | 7.07 / 7.25 | 1.000 / 1.000 | 0 |
| the 12 filtered questions, production path | 2.38 / 2.45 | 6.41 / 6.70 | 1.000 / 1.000 | 0 |

In the joined form, `EXPLAIN` lists `idx_embedding`. But the results are always the
exact top rows, and the time is close to the exact scan. The index gives the order,
not a shortcut. In a derived table, MariaDB runs the real approximate search and joins
only the few rows it returns. That is 3.3x faster and costs 0.4% of recall.

## Filters and the vector index

HNSW finds the nearest vectors first, and a `WHERE` filter is applied to what it
finds. With a selective filter, few of the nearest chunks pass, so in theory the
search can stop before `LIMIT` rows pass. We tested this.
[`src/experiment_filter_selectivity.py`](../src/experiment_filter_selectivity.py) uses
every category and every article title as a filter (1,193 filters), with 20 questions
at `LIMIT` 10 and 50. That is 47,720 searches. Each one runs three ways: the normal
query, the same query with the index forced, and an exact scan as ground truth.
Results: [`results/filter_selectivity_summary.csv`](../results/filter_selectivity_summary.csv).

| Chunks matching the filter | Searches | Normal query uses the index | Normal query short of rows | Index forced: short (LIMIT 10 / 50) | Index forced: recall (LIMIT 50) |
| --- | --- | --- | --- | --- | --- |
| 0–49 | 27,880 | 0% | 0% | 0.3% / 9.4% | 0.996 |
| 50–99 | 11,520 | 0% | 0% | 0% / 0% | 0.998 |
| 100–199 | 4,760 | 0% | 0% | 0% / 0% | 0.999 |
| 200–399 | 2,320 | 0% | 0% | 0% / 0% | 0.998 |
| 400–999 | 1,080 | 0% | 0% | 0% / 0% | 1.000 |
| 1000+ | 160 | 0% | 0% | 0% / 0% | 0.999 |

The optimizer protected us. With a category or title filter, it always started from
the filter side and computed the distance for every matching chunk. That is an exact
search, so the normal query never came back short and always matched the exact
result.

Forced onto the index, small filters do break. 938 of 41,900 forced searches came back
short, almost all of them at `LIMIT 50` with fewer than 50 matching chunks. Forcing
the index took `FORCE INDEX` plus `optimizer_switch='semijoin=off'` and
`join_cache_level=0`. Even then the optimizer avoided the index in 5,820 searches; we
left those out of the forced columns.

As a safety net, when a filtered search returns fewer rows than asked for, `search.py`
runs it once more as an exact scan and says so.

## Index settings: M, ef_search, cache

`M` (graph links per node) is fixed when the index is built. `mhnsw_ef_search`
(candidates kept during a search) can be set per session.
The archived run copied the 10,417 vectors into 12 tables (3 graphs per M),
then measured each index at each `ef_search`: 102 questions, 1 warm-up and 5
timed runs, using the fast path's inner query. The table shows the mean and
[min–max over the 3 builds], from [`results/index_builds.csv`](../results/index_builds.csv)
and [`results/index_params.csv`](../results/index_params.csv).

The [current runner](../src/experiment_index_params.py) uses one scratch graph at a
time to avoid pressure from the other graphs on the shared index cache. It
measures recall immediately at ef 20 and again during that graph's sweep.
Use `python src/experiment_index_params.py --output-dir results/local-index`
to keep a new run separate. To reproduce the archived multi-graph timing
protocol, use the [runner at cbb6e81](https://github.com/nlakew-create/wikipedia-vector-search-rag/blob/cbb6e81e1d8314dab8b5b501936b81766c7c8cc0/src/experiment_index_params.py).

| M | Build time | Index on disk | Recall@10, ef 20 | ef 40 | ef 80 | Median ms at ef 40 |
| --- | --- | --- | --- | --- | --- | --- |
| 4 | 0.40 s | 18 MB | 0.727 [0.705–0.742] | 0.816 [0.812–0.823] | 0.873 | 0.63 |
| 8 | 0.97 s | 18–19 MB | 0.928 [0.922–0.935] | 0.964 [0.960–0.968] | 0.978 | 0.70 |
| 16 (ours) | 3.26 s | 19 MB | 0.973 [0.969–0.978] | 0.987 [0.986–0.987] | 0.993 | 0.82 |
| 32 | 11.88 s | 22 MB | 0.991 [0.987–0.996] | 0.996 [0.994–0.999] | 1.000 | 0.90 |

![Recall@10 and latency vs mhnsw_ef_search, one line per M, band = min to max over 3 builds](index_params.png)

We use M=16 with `ef_search` 40: recall 0.987 at 0.82 ms. At this size, a larger M or
`ef_search` buys recall for little search time, but M=32 takes 3.6x longer to build.

Builds differ. The same vectors and settings give a different graph each time; at
M=4 and ef 20, recall ranged from 0.705 to 0.742. One build is not enough to compare
settings.

The index is mostly the vectors: 18 MB at M=4 and 22 MB at M=32.

In the archived experiment, recall rose after the build, with no writes in between. We measured each build
right after building it and again after all 12 builds. All 12 were higher the second
time (M=8: 0.887 → 0.928 mean). It happens with the larger cache too. We have not
found the cause.

The cache size changes recall, not only speed. MariaDB keeps the index graph in a
cache of `mhnsw_max_cache_size` bytes, 16 MB by default, and our M=16 index is 19 MB.
We ran the same procedure with a 16 MB and a 64 MB cache, 1 build each
([`results/index_params_cache16.csv`](../results/index_params_cache16.csv),
[`results/index_params_cache64.csv`](../results/index_params_cache64.csv)):

| Setting and timing | 16 MB cache | 64 MB cache |
| --- | --- | --- |
| M=32, ef 160: median / p95 | 1.66 / 11.37 ms | 1.15 / 1.43 ms |
| M=32, ef 320: median / p95 | 3.40 / 18.07 ms | 1.30 / 1.65 ms |
| M=16, ef 320: p95 | 5.51 ms | 1.35 ms |

On the main index (M=16, ef 40), with the 16 MB cache and other queries running
between the searches, the fast path's overlap with exact search was 0.876 at 3.0 ms
([`results/fast_path_cache16.csv`](../results/fast_path_cache16.csv), kept from before
the change). With the cache at 64 MB it is 0.996 at 2.1 ms
([`results/fast_path.csv`](../results/fast_path.csv)). That is why `compose.yaml` starts
MariaDB with `--mhnsw-max-cache-size=67108864`. Our advice: make this cache larger
than the index.

## Embedding model: bge-small vs MiniLM

We started with sentence-transformers/all-MiniLM-L6-v2 and switched to
BAAI/bge-small-en-v1.5 after this comparison. Both give 384 numbers and use the same
tokenizer, so we compared them on the same 10,417 chunks, with the same index options
and the same queries. [`src/compare_models.py`](../src/compare_models.py) keeps MiniLM's
vectors in its own temporary table. Chunk-level results,
[`results/model_comparison.csv`](../results/model_comparison.csv):

| Question group (n) | MiniLM hit@5 | bge hit@5 | MiniLM MRR | bge MRR |
| --- | --- | --- | --- | --- |
| all answerable (96) | 0.67 | **0.77** | 0.46 | **0.61** |
| named (17) | 0.82 | **0.94** | 0.65 | **0.82** |
| unnamed (37) | 0.68 | **0.73** | 0.40 | **0.60** |
| reworded (17) | 0.24 | **0.59** | 0.16 | **0.40** |
| cross_article (13) | **1.00** | 0.92 | **0.68** | 0.67 |
| filtered (12) | 0.67 | **0.75** | 0.54 | **0.62** |

| Cost (CPU, Apple M4), [`results/model_comparison_timing.csv`](../results/model_comparison_timing.csv) | MiniLM | bge |
| --- | --- | --- |
| Embed all 10,417 chunks | 82.7 s (126 chunks/s) | 165.9 s (63 chunks/s) |
| Embed one question, median / p95 | 6.10 / 6.84 ms | 11.53 / 12.73 ms |
| Database search, median / p95 | 1.97 / 5.64 ms | 2.85 / 5.82 ms |

![Chunk hit@5 and MRR per question group, MiniLM vs bge-small](model_comparison.png)

bge is much better when the question uses different words from the article (reworded:
0.24 → 0.59). It costs about 5 ms more per question. There are only 13 cross-article
questions, too few to call the small drop there a real difference.
