"""What the web page shows under "How MariaDB found this".

search.run_search() runs the search and times each statement. This module
adds the evidence around it: the EXPLAIN rows, a second run of the same
statement under ANALYZE FORMAT=JSON (MariaDB measures the time spent in
each table), and a name for the path the search took. These are the
same paths the README describes: the fast path (vector index in a
derived table), a filtered search (the optimizer picks the index or an
exact scan), and the exact fallback when a filtered search came back
short.
"""

import json
import re

VECTOR_INDEX = "idx_embedding"
FULLTEXT_INDEX = "ft_content"
CHUNK_TABLES = {"c", "chunks"}

PATHS = {
    "fast": ("Fast path",
             "Vector index search on chunks alone, inside a derived table; "
             "only the top rows are joined to articles."),
    "filtered_index": ("Filtered, vector index",
                       "The filter is wide, so the optimizer kept the vector "
                       "index and checked the filter on each row it found."),
    "filtered_exact": ("Filtered, exact scan",
                       "The filter is selective, so the optimizer started from "
                       "the filter and computed the distance for every "
                       "matching chunk."),
    "filtered": ("Filtered",
                 "The query plan was not available, so we cannot say whether "
                 "the optimizer used the vector index."),
    "fallback": ("Exact fallback",
                 "The filtered search returned fewer rows than asked for, so "
                 "it was run once more with IGNORE INDEX."),
    "fulltext": ("FULLTEXT",
                 "InnoDB FULLTEXT index, natural language mode. No vectors."),
    "hybrid": ("Hybrid, RRF",
               "Vector top 50 and FULLTEXT top 50 in one statement, fused "
               "with Reciprocal Rank Fusion."),
}


def explain_rows(rows):
    """EXPLAIN output as plain dicts, with the vector index rows marked."""
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"),
            "select_type": r.get("select_type"),
            "table": r.get("table"),
            "type": r.get("type"),
            "key": r.get("key"),
            "rows": _number(r.get("rows")),
            "extra": r.get("Extra") or "",
            "vector_index": r.get("key") == VECTOR_INDEX,
            "fulltext_index": r.get("key") == FULLTEXT_INDEX,
        })
    return out


def choose_path(mode, filtered, explain, steps):
    if mode == "keyword":
        key = "fulltext"
    elif mode == "hybrid":
        key = "hybrid"
    elif len(steps) > 1:
        key = "fallback"
    elif not filtered:
        key = "fast"
    elif explain is None:
        key = "filtered"
    elif any(r["vector_index"] for r in explain):
        key = "filtered_index"
    else:
        key = "filtered_exact"
    label, note = PATHS[key]
    return {"key": key, "label": label, "note": note}


def _number(value):
    try:
        return float(value) if "." in str(value) else int(value)
    except (TypeError, ValueError):
        return value


def _num(value):
    """A number from ANALYZE output. MariaDB writes null for a table it
    never read (for example when a filter matched no article): 0."""
    return 0.0 if value is None else float(value)


def _tables(node):
    """Every "table" object in an ANALYZE FORMAT=JSON tree."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "table" and isinstance(value, dict):
                yield value
            yield from _tables(value)
    elif isinstance(node, list):
        for item in node:
            yield from _tables(item)


def _is_lookup(table):
    """True for the chunk-table reads that do the ranking (vector index,
    FULLTEXT index or a distance scan). A chunk row fetched by primary
    key after the ranking (eq_ref) is part of the join."""
    return (table.get("table_name") in CHUNK_TABLES
            and table.get("access_type") != "eq_ref")


def repair_json(text):
    """Make MariaDB 11.8's ANALYZE FORMAT=JSON output parseable.

    When the statement has a binary parameter (our query vector), the
    JSON repeats it as an SQL literal, cut to about 140 bytes:
    _binary'\\xA8f"...'. That is not valid JSON: \\x escapes are not
    allowed, and raw " and ' bytes are not escaped, so the string ends
    early. A quote in a text parameter comes out as \\', which is not a
    JSON escape either.

    The output has one "key": "value" per line, so on each line with a
    _binary literal we keep the value up to the literal and drop the
    rest of that value. Then any backslash that does not start a valid
    JSON escape is doubled.
    """
    lines = []
    for line in text.splitlines():
        at = line.find("_binary'")
        if at >= 0:
            end = line.rstrip().endswith(",")
            line = line[:at] + "_binary'...'\"" + ("," if end else "")
        lines.append(line)
    return re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", "\n".join(lines))


def server_split(analyze_text):
    """Split MariaDB's own time for one statement into ranking and
    filters/join, from ANALYZE FORMAT=JSON.

    filters_join_ms = time MariaDB reports for the other tables (articles,
    categories, links, and chunk rows fetched by primary key).
    lookup_ms = the rest of the statement: the index search or distance
    scan, sorting and materialising. Per-table times do not include
    everything (the HNSW search itself is not inside a table's time), so
    the rest is the honest bucket for it.
    """
    try:
        tree = json.loads(repair_json(analyze_text))
        total = float(tree["query_block"]["r_total_time_ms"])
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    join_ms, chunk_rows = 0.0, 0.0
    for table in _tables(tree):
        name = table.get("table_name", "")
        if name.startswith("<"):  # derived table: its children are walked
            continue
        if _is_lookup(table):
            chunk_rows += (_num(table.get("r_loops", 1))
                           * _num(table.get("r_rows")))
        else:
            join_ms += (_num(table.get("r_table_time_ms"))
                        + _num(table.get("r_other_time_ms")))
    join_ms = min(join_ms, total)
    optimise = _num(tree.get("query_optimization", {})
                    .get("r_total_time_ms"))
    return {
        "separate_run": True,
        "total_ms": round(total, 3),
        "optimise_ms": round(optimise, 3),
        "lookup_ms": round(total - join_ms, 3),
        "filters_join_ms": round(join_ms, 3),
        "chunk_rows_read": round(chunk_rows),
    }


def lookup_label(mode, path_key):
    if mode == "keyword":
        return "FULLTEXT lookup"
    if mode == "hybrid":
        return "Vector + FULLTEXT + fusion"
    if path_key in ("fast", "filtered_index"):
        return "Vector index lookup"
    return "Exact distance scan"
