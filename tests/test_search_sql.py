"""The SQL builders in search.py: filters, parameters, query shapes.

No database and no model: the vector is a fixed 384 x float32 byte string.
"""

import re

import pytest

from search import (FILTERS, build_fast_query, build_hybrid_query,
                    build_keyword_query, build_query)

VECTOR = b"\x00" * (384 * 4)
FILTER_VALUES = {
    "article_title": "Saturn",
    "category": "Moons of Jupiter",
    "min_words": 5000,
    "edited_after": "2026-01-01",
    "linked_from": "Kuiper belt",
}


def placeholders(sql):
    return sql.count("%s")


def assert_params_match(sql, params):
    assert placeholders(sql) == len(params)
    # Values are never pasted into the SQL text.
    for value in FILTER_VALUES.values():
        assert str(value) not in sql


def test_every_filter_has_a_test_value():
    assert set(FILTER_VALUES) == set(FILTERS)


@pytest.mark.parametrize("name", sorted(FILTER_VALUES))
def test_each_filter_adds_its_fragment_and_one_parameter(name):
    sql, params = build_query(VECTOR, 5, **{name: FILTER_VALUES[name]})
    assert FILTERS[name] in sql
    assert_params_match(sql, params)
    assert params == [VECTOR, FILTER_VALUES[name], VECTOR, 5]
    assert "STRAIGHT_JOIN articles" in sql


def test_combined_filters_are_joined_with_and():
    sql, params = build_query(VECTOR, 7, **FILTER_VALUES)
    for name in FILTER_VALUES:
        assert FILTERS[name] in sql
    assert sql.count("\n  AND ") == len(FILTER_VALUES) - 1
    assert_params_match(sql, params)
    assert params[-1] == 7


def test_unknown_filter_is_rejected():
    with pytest.raises(ValueError, match="Unknown filters: colour"):
        build_query(VECTOR, 5, colour="red")


@pytest.mark.parametrize("empty", [None, ""])
def test_empty_filter_values_are_ignored(empty):
    assert build_query(VECTOR, 5, category=empty) == build_query(VECTOR, 5)


def test_no_filter_uses_the_fast_path():
    sql, params = build_query(VECTOR, 5)
    assert (sql, params) == build_fast_query(VECTOR, 5)
    # The vector search runs alone on chunks, inside a derived table with
    # its own LIMIT; articles are joined afterwards.
    inner = re.search(r"FROM \((.*)\) AS v", sql, re.S).group(1)
    assert "articles" not in inner
    assert "LIMIT %s" in inner
    assert "ORDER BY VEC_DISTANCE_COSINE(embedding, %s)" in inner
    assert "JOIN articles AS a ON a.id = v.article_id" in sql
    assert_params_match(sql, params)


def test_exact_search_ignores_the_vector_index():
    sql, params = build_query(VECTOR, 5, exact=True)
    assert "IGNORE INDEX (idx_embedding)" in sql
    assert_params_match(sql, params)
    filtered, _ = build_query(VECTOR, 5, exact=True, category="X")
    assert "IGNORE INDEX (idx_embedding)" in filtered


def test_fast_false_keeps_the_joined_form():
    sql, _ = build_query(VECTOR, 5, fast=False)
    assert "STRAIGHT_JOIN articles" in sql
    assert "AS v" not in sql


def test_other_table_name_and_invalid_name():
    sql, _ = build_query(VECTOR, 5, table="exp_minilm")
    assert "FROM exp_minilm" in sql and "FROM chunks" not in sql
    with pytest.raises(ValueError, match="Invalid table name"):
        build_query(VECTOR, 5, table="chunks; DROP TABLE articles")


def test_keyword_query():
    sql, params = build_keyword_query("rings of Saturn", 5, min_words=100)
    assert "MATCH(c.content) AGAINST(%s IN NATURAL LANGUAGE MODE)" in sql
    assert params == ["rings of Saturn", "rings of Saturn", 100, 5]
    assert_params_match(sql, params)


def test_hybrid_query_without_filters():
    sql, params = build_hybrid_query("rings", VECTOR, 5, depth=50, rrf_k=60)
    assert_params_match(sql, params)
    vector_cte = sql[sql.index("vector_hits AS"):sql.index("keyword_hits AS")]
    assert "articles" not in vector_cte  # fast path: no join without filters
    assert "UNION ALL" in sql and "GROUP BY chunk_id" in sql
    assert params == [VECTOR, VECTOR, 50, "rings", "rings", 50, 60, 5]


def test_hybrid_query_applies_filters_to_both_lists():
    sql, params = build_hybrid_query("rings", VECTOR, 5,
                                     category="Moons of Saturn")
    assert sql.count(FILTERS["category"]) == 2
    assert params.count("Moons of Saturn") == 2
    assert_params_match(sql, params)
