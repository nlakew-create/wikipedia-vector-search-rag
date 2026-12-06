"""Web API tests for the app screens: page routes, the Index Lab
endpoints, the evaluation questions and result details. Fake DB and fake
embedding (tests/webfakes.py)."""

import pytest
from fastapi.testclient import TestClient

from webfakes import FakeDB, chunk_row, fake_embed, make_app

BASE = "http://localhost"


def client(**kwargs):
    app, db = make_app(**kwargs)
    return TestClient(app, base_url=BASE, raise_server_exceptions=False), db


@pytest.mark.parametrize("path", ["/", "/explore", "/compare", "/lab", "/expeditions"])
def test_every_screen_serves_the_app_shell(path):
    c, _ = client()
    r = c.get(path)
    assert r.status_code == 200
    assert 'id="app"' in r.text


def test_results_carry_the_article_edit_date():
    c, _ = client()
    for mode in ("vector", "keyword", "hybrid"):
        run = c.get("/api/search", params={"q": "x", "mode": mode}).json()["runs"][mode]
        assert run["results"][0]["last_edited"].startswith("2026-01-01")
        assert run["results"][0]["word_count"] == 1000


def test_the_same_question_is_embedded_once():
    calls = []

    def embed(q):
        calls.append(q)
        return fake_embed(q)
    c, _ = client(embed=embed)
    for _ in range(3):
        c.get("/api/search", params={"q": "ocean moons"})
    assert calls == ["ocean moons"]


# ---------- Index Lab: ef_search ----------

def lab_db():
    """Fast (HNSW) search finds chunks 1, 2, 7; exact search finds 1, 2, 3."""
    exact = [chunk_row(1, 10, "A"), chunk_row(2, 10, "A"), chunk_row(3, 11, "B")]
    fast = [chunk_row(1, 10, "A"), chunk_row(2, 10, "A"), chunk_row(7, 12, "C")]
    return (FakeDB()
            .on(lambda s: "VEC_DISTANCE" in s and "IGNORE INDEX" in s and not s.startswith(("EXPLAIN", "ANALYZE")), exact)
            .on(lambda s: "VEC_DISTANCE" in s and "IGNORE INDEX" not in s and not s.startswith(("EXPLAIN", "ANALYZE")), fast))


def test_lab_ef_measures_recall_against_exact_search():
    db = lab_db()
    c, _ = client(db=db)
    r = c.get("/api/lab/ef", params={"q": "x", "ef": 20, "k": 3})
    assert r.status_code == 200
    d = r.json()
    assert d["recall"] == pytest.approx(2 / 3, abs=1e-4)
    assert d["ef_search"] == 20 and d["k"] == 3
    assert d["hnsw_ms"] >= 0 and d["exact_ms"] >= 0 and d["repeats"] == 3
    assert [x["chunk_id"] for x in d["missed"]] == [3]
    sets = [p for s, p in db.calls if s.startswith("SET SESSION mhnsw_ef_search")]
    assert sets == [(20,)]


@pytest.mark.parametrize("params", [{"q": "x", "ef": 5}, {"q": "x", "ef": 401}, {"q": "x", "k": 0}, {"q": ""}])
def test_lab_ef_validates_input(params):
    c, _ = client()
    assert c.get("/api/lab/ef", params=params).status_code == 422


# ---------- Index Lab: plan switch ----------

def test_lab_plan_reports_index_or_exact_from_the_real_plan():
    exact_plan = [{"id": 1, "select_type": "SIMPLE", "table": "a", "type": "range",
                   "key": "idx_word_count", "rows": "3", "Extra": "Using filesort"},
                  {"id": 1, "select_type": "SIMPLE", "table": "c", "type": "ref",
                   "key": "uq_article_chunk", "rows": "30", "Extra": ""}]
    db = (FakeDB()
          .on(lambda s: s.startswith("EXPLAIN"), exact_plan)
          .on(lambda s: "COUNT(DISTINCT a.id)" in s, [{"articles": 3, "chunks": 90}]))
    c, _ = client(db=db)
    d = c.get("/api/lab/plan", params={"q": "x", "k": 10, "min_words": 12000}).json()
    assert d["uses_index"] is False and d["path"] == "filtered_exact"
    assert d["articles"] == 3 and d["chunks"] == 90
    assert d["explain"][0]["key"] == "idx_word_count"


def test_lab_plan_with_a_wide_filter_keeps_the_index():
    db = FakeDB().on(lambda s: "COUNT(DISTINCT a.id)" in s, [{"articles": 291, "chunks": 10417}])
    c, _ = client(db=db)
    d = c.get("/api/lab/plan", params={"q": "x", "k": 10, "min_words": 0}).json()
    assert d["uses_index"] is True and d["path"] == "filtered_index"


# ---------- Index Lab: recorded transaction demo ----------

def test_lab_transactions_replays_the_recorded_output():
    c, _ = client()
    d = c.get("/api/lab/transactions").json()
    titles = [s["title"] for s in d["steps"]]
    assert d["source"] == "results/demo_transactions.txt"
    assert any(t.startswith("ROLLBACK") for t in titles)
    assert any("blocked, error 1451" in line for s in d["steps"] for line in s["lines"] + [s["title"]])
    assert d["steps"][0]["part"].startswith("1.")


# ---------- evaluation questions for the expeditions ----------

def test_questions_come_from_the_evaluation_file():
    c, _ = client()
    d = c.get("/api/questions").json()
    assert len(d["questions"]) == 102
    q = next(x for x in d["questions"] if x["id"] == "sat-rings-named")
    assert q["question"] == "What are Saturn's rings made of?"
    assert q["expected_articles"] == ["Saturn"]
    assert "answer_phrases" not in q


def test_a_cached_embedding_is_reported_as_cached():
    c, _ = client()
    first = c.get("/api/search", params={"q": "ocean moons"}).json()["timings"]
    second = c.get("/api/search", params={"q": "ocean moons"}).json()["timings"]
    assert first["embed_cached"] is False and second["embed_cached"] is True
    keyword = c.get("/api/search", params={"q": "new words", "mode": "keyword"}).json()["timings"]
    assert keyword["embed_cached"] is None


@pytest.mark.parametrize("categories, group", [
    (["Planets of the Solar System", "Terrestrial planets"], "planets"),
    (["Dwarf planets", "Trans-Neptunian objects"], "small"),
    (["Moons of Jupiter"], "moons"),
    (["Missions to the Moon", "Space probes launched in 2011"], "missions"),
    (["Messier objects", "Spiral galaxies"], "deep"),
    (["Stars with proper names"], "stars"),
    (["Solar System"], "concepts"),
    ([], "concepts"),
])
def test_topic_group_from_categories(categories, group):
    from web.groups import topic
    assert topic(categories) == group


@pytest.mark.parametrize("changed", [False, True])
def test_map_resolves_coordinates_to_live_article_ids(changed):
    app, db = make_app()
    # Two databases can assign different row IDs to the same Wikipedia pages.
    saved = app.state.star_map.articles[0]
    app.state.star_map.articles = [saved]
    db.on(lambda s: "GROUP_CONCAT(ac.category" in s,
          [{"id": 42, "page_id": saved["page_id"],
            "revision_id": saved["revision_id"] + int(changed),
            "title": saved["title"], "word_count": 1000,
            "categories": "Moons of Jupiter|Galilean moons"}])
    m = TestClient(app, base_url=BASE).get("/api/map").json()
    assert len(m["articles"]) == 1
    first = m["articles"][0]
    assert (first["id"], first["x"], first["y"]) == (42, saved["x"], saved["y"])
    assert first["group"] == "moons"
    assert m["stale"] is changed
    assert [g["id"] for g in m["groups"]][:2] == ["planets", "moons"]
