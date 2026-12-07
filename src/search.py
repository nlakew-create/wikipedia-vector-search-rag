"""Hybrid search: vector similarity and ordinary SQL filters in one statement.

The question is embedded in Python, then MariaDB does everything else in a
single SELECT: it ranks chunks with VEC_DISTANCE_COSINE (using the HNSW
VECTOR INDEX), applies relational filters on the article (category, length,
edit date, links from another article) and joins back to the article row.
A separate vector store would need a second query and a merge in the
application to do the same.

Examples:
    python src/search.py "What are Saturn's rings made of?"
    python src/search.py "Which moons have oceans?" --category "Moons of Jupiter"
    python src/search.py "volcanoes" --min-words 5000 --edited-after 2026-01-01
    python src/search.py "ice" --linked-from "Kuiper belt" --show-sql
"""

import argparse
from datetime import date
from functools import lru_cache
from time import perf_counter

import pymysql

from db import connect
from embedding_model import MODEL_NAME, query_text

# Each filter is a fixed SQL fragment with a %s placeholder. Values are
# always passed as query parameters, never pasted into the SQL text.
FILTERS = {
    "article_title": "a.title = %s",
    "category": (
        "EXISTS (SELECT 1 FROM article_categories AS ac "
        "WHERE ac.article_id = a.id AND ac.category = %s)"
    ),
    "min_words": "a.word_count >= %s",
    "edited_after": "a.last_edited >= %s",
    "linked_from": (
        "a.title IN (SELECT l.target_title FROM article_links AS l "
        "JOIN articles AS src ON src.id = l.article_id "
        "WHERE src.title = %s)"
    ),
}


# Candidates the HNSW search keeps (MariaDB's default is 20). With an
# M=16 index, 40 gives recall@10 0.987 against exact search at 0.82 ms
# median (mean of 3 builds; README, "Index settings"). Set per session,
# on every search connection.
EF_SEARCH = 40


def connect_for_search(statement_timeout=None, **options):
    """A connection with this project's mhnsw_ef_search for the session.

    statement_timeout (seconds) sets MariaDB's max_statement_time, so the
    server itself stops a statement that runs too long, and gives the
    client socket read/write timeouts a little longer than that, so a
    lost connection cannot hang a worker (the web app uses it; the
    scripts do not).
    """
    settings = f"SET SESSION mhnsw_ef_search = {int(EF_SEARCH)}"
    if statement_timeout:
        settings += f", max_statement_time = {float(statement_timeout):g}"
        socket_timeout = int(statement_timeout) + 2
        options.setdefault("read_timeout", socket_timeout)
        options.setdefault("write_timeout", socket_timeout)
    return connect(init_command=settings, **options)


@lru_cache(maxsize=1)
def get_model():
    # Imported here: building SQL (and the tests) must not need torch.
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL_NAME, device="cpu")


def embed(question):
    """The question as a query vector (with the model's query prefix)."""
    model = get_model()
    text = query_text(question)
    tokens = model.tokenizer.encode(text, truncation=False)
    if len(tokens) > model.max_seq_length:
        raise ValueError("Your question is too long. Try a shorter question.")
    embedding = model.encode(text, normalize_embeddings=True)
    return to_vector_bytes(embedding)


def to_vector_bytes(embedding):
    """The query vector in MariaDB's own VECTOR format: 384 float32
    numbers, little-endian. Sent as a binary parameter, it needs no
    parsing. VEC_FromText('[...]') would also work, but when the vector
    index is not used MariaDB parses that text again for every row
    (73 ms instead of 5 ms for an exact scan of 2,203 chunks, in an early
    measurement).
    """
    return embedding.astype("<f4").tobytes()


def _where(filters):
    unknown = set(filters) - set(FILTERS)
    if unknown:
        raise ValueError(f"Unknown filters: {', '.join(sorted(unknown))}")
    where, params = [], []
    for name, value in filters.items():
        if value not in (None, ""):
            where.append(FILTERS[name])
            params.append(value)
    return where, params


# Only the production table and the isolated model comparison table are
# valid query sources. User-provided search values are bound separately.
_SEARCH_TABLES = {"chunks": "chunks", "exp_minilm": "exp_minilm"}


def _search_table(table):
    try:
        return _SEARCH_TABLES[table]
    except KeyError:
        raise ValueError(f"Invalid table name: {table!r}") from None


def build_query(vector, limit=5, exact=False, fast=True, table="chunks",
                **filters):
    """Return (sql, params) for a vector search, with optional filters.

    Without filters: the fast path (build_fast_query).
    With filters, or with exact=True: one joined statement, below.
    fast=False forces the joined statement also without filters (only
    src/measure_fast_path.py uses it, to compare the two forms). table
    names another table with the chunks columns and an idx_embedding
    index (only src/compare_models.py uses it).

    Only filters with a value are added. ORDER BY uses the distance
    function itself (not the alias) so the optimizer can use the vector
    index for ORDER BY ... LIMIT.

    STRAIGHT_JOIN keeps chunks as the first table. The vector index can
    only give ORDER BY ... LIMIT for the first table in the join. With a
    plain JOIN the optimizer starts from the small articles table and
    sorts every chunk (EXPLAIN: "Using filesort"). With a selective
    filter the optimizer can still choose an exact scan of the matching
    rows instead of the index; EXPLAIN shows which plan it took.

    exact=True adds IGNORE INDEX, so MariaDB computes the distance for
    every chunk. The evaluation uses it as the ground truth for the
    approximate (HNSW) index.
    """
    source = _search_table(table)
    where, filter_params = _where(filters)
    if fast and not where and not exact:
        return build_fast_query(vector, limit, table)
    params = [vector] + filter_params

    sql = """
SELECT
    c.id AS chunk_id,
    c.article_id,
    c.chunk_index,
    a.title,
    a.url,
    a.word_count,
    a.last_edited,
    c.content,
    VEC_DISTANCE_COSINE(c.embedding, %s) AS distance
FROM """ + source + " AS c"
    if exact:
        sql += " IGNORE INDEX (idx_embedding)"
    sql += "\nSTRAIGHT_JOIN articles AS a ON a.id = c.article_id"
    if where:
        sql += "\nWHERE " + "\n  AND ".join(where)
    sql += "\nORDER BY VEC_DISTANCE_COSINE(c.embedding, %s)"
    sql += "\nLIMIT %s"
    params += [vector, limit]
    return sql, params


def build_fast_query(vector, limit=5, table="chunks"):
    """Return (sql, params) for an unfiltered vector search.

    The vector search runs alone on chunks, in a derived table with its
    own ORDER BY ... LIMIT, and only its `limit` rows are joined to
    articles afterwards. In the joined form (build_query with filters)
    EXPLAIN also names idx_embedding, but MariaDB costs and runs it like
    an exact scan: we measured 6.2 ms against 2.1 ms for this form at
    k=10 on 10,417 chunks (see README, "The fast path").
    """
    sql = """
SELECT
    v.chunk_id,
    v.article_id,
    v.chunk_index,
    a.title,
    a.url,
    a.word_count,
    a.last_edited,
    v.content,
    v.distance
FROM (
    SELECT id AS chunk_id, article_id, chunk_index, content,
           VEC_DISTANCE_COSINE(embedding, %s) AS distance
    FROM """ + _search_table(table) + """
    ORDER BY VEC_DISTANCE_COSINE(embedding, %s)
    LIMIT %s
) AS v
JOIN articles AS a ON a.id = v.article_id
ORDER BY v.distance, v.chunk_id"""
    return sql, [vector, vector, limit]


def build_keyword_query(question, limit=5, **filters):
    """Return (sql, params) for a keyword-only baseline: InnoDB FULLTEXT
    (MATCH ... AGAINST in natural language mode) with the same filters.
    Used by the evaluation to compare against vector search.

    Ties in the FULLTEXT score are common, so c.id breaks them: without
    it, two runs returned tied chunks in a different order (FULLTEXT
    chunk hit@5 0.573 on one machine, 0.583 on another)."""
    where, filter_params = _where(filters)
    where.insert(0, "MATCH(c.content) AGAINST(%s IN NATURAL LANGUAGE MODE)")
    sql = """
SELECT
    c.id AS chunk_id,
    c.article_id,
    c.chunk_index,
    a.title,
    a.url,
    a.word_count,
    a.last_edited,
    c.content,
    MATCH(c.content) AGAINST(%s IN NATURAL LANGUAGE MODE) AS score
FROM chunks AS c
JOIN articles AS a ON a.id = c.article_id
WHERE """ + "\n  AND ".join(where) + """
ORDER BY score DESC, c.id
LIMIT %s"""
    return sql, [question, question] + filter_params + [limit]


# Reciprocal Rank Fusion: score = sum over both lists of 1 / (RRF_K + rank).
# RRF_K = 60 is the value from the original RRF paper (Cormack et al.,
# 2009); it is not tuned on our evaluation questions. Each list
# contributes its top HYBRID_DEPTH chunks.
RRF_K = 60
HYBRID_DEPTH = 50


def build_hybrid_query(question, vector, limit=5, depth=HYBRID_DEPTH,
                       rrf_k=RRF_K, **filters):
    """Return (sql, params): vector search and FULLTEXT search fused with
    Reciprocal Rank Fusion, in one statement.

    Each CTE takes its top `depth` chunks with a plain ORDER BY ... LIMIT
    (so the vector CTE can use the HNSW index), and only then numbers
    them with ROW_NUMBER(). Each CTE is read once: the two lists are
    stacked with UNION ALL and fused with GROUP BY.
    """
    where, filter_params = _where(filters)
    filter_sql = "".join("\n      AND " + w for w in where)
    # Without filters the vector list needs no join (the fast path, see
    # build_fast_query); with filters it joins articles for the WHERE.
    vector_from = ("FROM chunks AS c\n    STRAIGHT_JOIN articles AS a "
                   "ON a.id = c.article_id\n    WHERE TRUE" + filter_sql
                   if where else "FROM chunks AS c")
    sql = """
WITH vector_hits AS (
    SELECT c.id AS chunk_id,
           VEC_DISTANCE_COSINE(c.embedding, %s) AS distance
    """ + vector_from + """
    ORDER BY VEC_DISTANCE_COSINE(c.embedding, %s)
    LIMIT %s
),
keyword_hits AS (
    SELECT c.id AS chunk_id,
           MATCH(c.content) AGAINST(%s IN NATURAL LANGUAGE MODE) AS score
    FROM chunks AS c
    JOIN articles AS a ON a.id = c.article_id
    WHERE MATCH(c.content) AGAINST(%s IN NATURAL LANGUAGE MODE)""" + filter_sql + """
    ORDER BY score DESC, c.id
    LIMIT %s
),
ranked AS (
    SELECT chunk_id,
           ROW_NUMBER() OVER (ORDER BY distance, chunk_id) AS vector_rank,
           NULL AS keyword_rank
    FROM vector_hits
    UNION ALL
    SELECT chunk_id,
           NULL,
           ROW_NUMBER() OVER (ORDER BY score DESC, chunk_id)
    FROM keyword_hits
),
fused AS (
    SELECT chunk_id,
           SUM(1.0 / (%s + COALESCE(vector_rank, keyword_rank))) AS rrf_score,
           MAX(vector_rank) AS vector_rank,
           MAX(keyword_rank) AS keyword_rank
    FROM ranked
    GROUP BY chunk_id
)
SELECT
    c.id AS chunk_id,
    c.article_id,
    c.chunk_index,
    a.title,
    a.url,
    a.word_count,
    a.last_edited,
    c.content,
    f.rrf_score,
    f.vector_rank,
    f.keyword_rank
FROM fused AS f
JOIN chunks AS c ON c.id = f.chunk_id
JOIN articles AS a ON a.id = c.article_id
ORDER BY f.rrf_score DESC, c.id
LIMIT %s"""
    params = ([vector] + filter_params + [vector, depth]
              + [question, question] + filter_params + [depth]
              + [rrf_k, limit])
    return sql, params


def build_filter_query(**filters):
    """Return (sql, params): the ids of the articles that pass the
    filters, with the same SQL fragments as the search. The web app's
    star map uses it to dim the articles a filter excludes."""
    where, params = _where(filters)
    sql = "SELECT a.id FROM articles AS a"
    if where:
        sql += "\nWHERE " + "\n  AND ".join(where)
    return sql + "\nORDER BY a.id", params


MODES = ("vector", "keyword", "hybrid")


def build_statement(mode, question, vector, limit, **filters):
    """Return (sql, params) for one search mode: "vector" (build_query,
    which picks the fast path when there is no filter), "keyword"
    (FULLTEXT only; vector may be None) or "hybrid" (RRF of both)."""
    if mode == "vector":
        return build_query(vector, limit, **filters)
    if mode == "keyword":
        return build_keyword_query(question, limit, **filters)
    if mode == "hybrid":
        return build_hybrid_query(question, vector, limit, **filters)
    raise ValueError(f"Unknown search mode: {mode!r}")


def has_filters(filters):
    return any(v not in (None, "") for v in filters.values())


def run_search(cursor, mode, question, vector, limit, before=None,
               **filters):
    """Run one search on an open DictCursor.

    Returns (rows, steps). steps lists every statement that ran, in
    order, as dicts with role ("search" or "fallback"), sql, params, ms
    and rows. The CLI and the web app both call this, so they always
    run the same SQL. before(cursor, role), if given, runs before each
    statement (the web app checks its deadline there).
    """
    before = before or (lambda cursor, role: None)
    sql, params = build_statement(mode, question, vector, limit, **filters)
    before(cursor, "search")
    start = perf_counter()
    cursor.execute(sql, params)
    rows = cursor.fetchall()
    steps = [dict(role="search", sql=sql, params=params,
                  ms=(perf_counter() - start) * 1000, rows=len(rows))]

    # With a filter, the HNSW index can stop before LIMIT rows pass the
    # WHERE clause (with the index forced, we measured searches up to 3
    # rows short; see README). An exact scan of the matching rows
    # cannot, so re-run once without the index.
    if mode == "vector" and has_filters(filters) and len(rows) < limit:
        sql, params = build_query(vector, limit, exact=True, **filters)
        before(cursor, "fallback")
        start = perf_counter()
        cursor.execute(sql, params)
        exact_rows = cursor.fetchall()
        steps.append(dict(role="fallback", sql=sql, params=params,
                          ms=(perf_counter() - start) * 1000,
                          rows=len(exact_rows)))
        rows = exact_rows
    return rows, steps


def shown_params(params):
    """Parameters as printable values (the query vector is binary)."""
    return [p if not isinstance(p, bytes)
            else f"<{len(p) // 4}-number query vector, binary>"
            for p in params]


def search_articles(question, article_title="", limit=5, *,
                    category=None, min_words=None, edited_after=None,
                    linked_from=None, show_sql=False, explain=False,
                    hybrid=False):
    question = question.strip()
    if not question:
        raise ValueError("Enter a question before searching.")
    if not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("The result limit must be between 1 and 50.")

    filters = dict(
        article_title=article_title.strip() if article_title else None,
        category=category,
        min_words=min_words,
        edited_after=edited_after,
        linked_from=linked_from,
    )
    mode = "hybrid" if hybrid else "vector"
    vector = embed(question)
    sql, params = build_statement(mode, question, vector, limit, **filters)

    if show_sql:
        print("--- SQL sent to MariaDB ---")
        print(sql)
        print("Parameters:", shown_params(params), "\n")

    connection = connect_for_search(cursorclass=pymysql.cursors.DictCursor)
    try:
        with connection.cursor() as cursor:
            if explain:
                cursor.execute("EXPLAIN " + sql, params)
                print("--- Query plan (EXPLAIN) ---")
                for row in cursor.fetchall():
                    print(f"{row['table']:>4}: type={row['type']}, "
                          f"key={row['key']}, rows={row['rows']}, "
                          f"extra={row['Extra'] or '-'}")
                print()
            rows, steps = run_search(cursor, mode, question, vector, limit,
                                     **filters)
            if len(steps) > 1 and steps[1]["rows"] > steps[0]["rows"]:
                print(f"Note: the vector index returned {steps[0]['rows']} "
                      f"of {limit} rows with this filter; re-ran as exact "
                      f"search: {steps[1]['rows']} rows.")
            return rows
    finally:
        connection.close()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Semantic search over the Wikipedia chunks, "
                    "with optional SQL filters in the same statement.")
    parser.add_argument("question", nargs="?",
                        help="question to search for (asked if omitted)")
    parser.add_argument("--title", help="only this article")
    parser.add_argument("--category", help="only articles in this category")
    parser.add_argument("--min-words", type=int,
                        help="only articles with at least this many words")
    parser.add_argument("--edited-after", type=date.fromisoformat,
                        help="only articles edited on/after YYYY-MM-DD")
    parser.add_argument("--linked-from",
                        help="only articles that this article links to")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--show-sql", action="store_true",
                        help="print the SQL statement that is run")
    parser.add_argument("--hybrid", action="store_true",
                        help="combine vector and keyword (FULLTEXT) ranking "
                             "with Reciprocal Rank Fusion")
    parser.add_argument("--explain", action="store_true",
                        help="print the query plan, e.g. whether the "
                             "vector index idx_embedding is used")
    return parser.parse_args()


def main():
    args = parse_args()
    question = args.question or input("Enter your search question: ")

    try:
        results = search_articles(
            question, args.title or "", args.limit,
            category=args.category, min_words=args.min_words,
            edited_after=args.edited_after, linked_from=args.linked_from,
            show_sql=args.show_sql, explain=args.explain,
            hybrid=args.hybrid,
        )
    except ValueError as error:
        print(error)
        return

    if not results:
        print("No matching passages. Check the filter values.")
        return
    if len(results) < args.limit:
        print(f"Only {len(results)} passages match these filters.\n")

    for rank, result in enumerate(results, start=1):
        if "rrf_score" in result:
            def place(r):
                return f"#{r}" if r else "-"
            print(f"{rank}. {result['title']}  (RRF score "
                  f"{result['rrf_score']:.4f}; vector rank "
                  f"{place(result['vector_rank'])}, keyword rank "
                  f"{place(result['keyword_rank'])})")
        else:
            print(f"{rank}. {result['title']}  "
                  f"(distance {result['distance']:.4f}, lower is closer)")
        print(f"   {result['url']}")
        print(f"   {result['content'][:300]}...\n")


if __name__ == "__main__":
    main()
