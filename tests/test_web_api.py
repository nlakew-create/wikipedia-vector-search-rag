"""Web API tests with a fake database and a fake embedding (tests/webfakes.py).
No MariaDB and no model needed; CI runs them (requirements-test.txt)."""

import pymysql
import pytest
# Not importorskip: if CI lacks a package, these tests must fail, not
# silently skip (requirements-test.txt installs them).
from fastapi.testclient import TestClient

from webfakes import FIXTURES, FakeDB, fake_embed, make_app
from web import instrument

BASE = "http://localhost"


def client(**kwargs):
    app, db = make_app(**kwargs)
    return TestClient(app, base_url=BASE, raise_server_exceptions=False), db


# ---------- basics: validation, modes ----------

def test_vector_search_returns_results_and_evidence():
    c, _ = client()
    r = c.get("/api/search", params={"q": "ocean moons"})
    assert r.status_code == 200
    run = r.json()["runs"]["vector"]
    assert [x["title"] for x in run["results"]][0] == "Europa (moon)"
    assert run["path"]["key"] == "fast"
    assert run["statements"][0]["explain"][0]["vector_index"] is True


@pytest.mark.parametrize("params, field", [
    ({"q": ""}, "q"),
    ({"q": "x", "limit": 0}, "limit"),
    ({"q": "x", "limit": 51}, "limit"),
    ({"q": "x", "mode": "magic"}, "mode"),
    ({"q": "x", "min_words": -1}, "min_words"),
    ({"q": "x", "edited_after": "yesterday"}, "edited_after"),
])
def test_invalid_input_is_422(params, field):
    c, _ = client()
    r = c.get("/api/search", params=params)
    assert r.status_code == 422
    body = r.json()["error"]
    assert body["code"] == "invalid_input"
    assert field in body["message"] or body["message"] == "Enter a question."


def test_question_too_long_is_422():
    c, _ = client(APP_MAX_QUESTION_CHARS=10)
    r = c.get("/api/search", params={"q": "x" * 11})
    assert r.status_code == 422


@pytest.mark.parametrize("mode", ["keyword", "hybrid", "compare"])
def test_every_mode_answers(mode):
    c, _ = client()
    r = c.get("/api/search", params={"q": "ocean moons", "mode": mode})
    assert r.status_code == 200
    runs = r.json()["runs"]
    assert set(runs) == ({"vector", "keyword", "hybrid"} if mode == "compare" else {mode})


def test_database_down_is_503():
    db = FakeDB().on(lambda s: "VEC_DISTANCE" in s,
                     pymysql.err.OperationalError(2003, "Can't connect"))
    c, _ = client(db=db)
    r = c.get("/api/search", params={"q": "x"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "database_unavailable"


# ---------- F01: zero-row results and failing diagnostics ----------

def test_f01_analyze_with_null_r_rows_does_not_crash():
    # Real MariaDB 11.8.9 output: hybrid search, category that matches no
    # article. Tables that were never read report "r_rows": null.
    text = (FIXTURES / "analyze" / "hybrid_empty.txt").read_text(encoding="utf-8")
    split = instrument.server_split(text)
    assert split is not None
    # FULLTEXT read 1,496 chunks; the category filter then dropped them all.
    assert split["chunk_rows_read"] == 1496
    assert split["separate_run"] is True


def test_f01_zero_rows_search_is_200():
    text = (FIXTURES / "analyze" / "hybrid_empty.txt").read_text(encoding="utf-8")
    db = (FakeDB()
          .on(lambda s: "WITH vector_hits" in s and not s.startswith(("EXPLAIN", "ANALYZE")), [])
          .on(lambda s: s.startswith("ANALYZE"), [{"ANALYZE": text}]))
    c, _ = client(db=db)
    r = c.get("/api/search", params={"q": "ice", "mode": "hybrid", "category": "None such"})
    assert r.status_code == 200
    run = r.json()["runs"]["hybrid"]
    assert run["results"] == []
    assert run["rows_returned"] == 0
    assert run["chunk_rows_read"] == 1496


@pytest.mark.parametrize("failing", ["EXPLAIN", "ANALYZE"])
def test_f01_failing_diagnostics_still_return_results(failing):
    db = FakeDB().on(lambda s: s.startswith(failing),
                     pymysql.err.OperationalError(1064, "diagnostics broke"))
    c, _ = client(db=db)
    r = c.get("/api/search", params={"q": "ocean moons"})
    assert r.status_code == 200
    run = r.json()["runs"]["vector"]
    assert len(run["results"]) == 3
    statement = run["statements"][0]
    assert statement["diagnostics"] == "unavailable"
    assert run["chunk_rows_read"] is None


# ---------- F02: refuse to start with an account that can write ----------

WRITER_GRANTS = [{"Grants for wikiuser@%": "GRANT USAGE ON *.* TO `wikiuser`@`%`"},
                 {"Grants for wikiuser@%": "GRANT ALL PRIVILEGES ON `wikipedia`.* TO `wikiuser`@`%`"}]


def test_f02_startup_refuses_an_account_that_can_write():
    app, _ = make_app(db=FakeDB().on(lambda s: s.startswith("SHOW GRANTS"), WRITER_GRANTS))
    with pytest.raises(RuntimeError, match="write privileges"):
        with TestClient(app, base_url=BASE):
            pass


def test_f02_startup_accepts_select_only():
    app, _ = make_app()
    with TestClient(app, base_url=BASE) as c:
        assert c.get("/").status_code == 200


def test_f02_write_account_allowed_only_when_asked():
    app, _ = make_app(db=FakeDB().on(lambda s: s.startswith("SHOW GRANTS"), WRITER_GRANTS),
                      APP_ALLOW_WRITE_ACCOUNT=1)
    with TestClient(app, base_url=BASE) as c:
        assert c.get("/").status_code == 200


@pytest.mark.parametrize("grant, unsafe", [
    ("GRANT USAGE ON *.* TO `r`@`%`", []),
    ("GRANT SELECT ON `wikipedia`.* TO `r`@`%`", []),
    ("GRANT SELECT (title) ON `wikipedia`.`articles` TO `r`@`%`", []),
    ("GRANT SELECT, INSERT ON `wikipedia`.* TO `r`@`%`", ["INSERT"]),
    ("GRANT SELECT ON `wikipedia`.* TO `r`@`%` WITH GRANT OPTION", ["GRANT OPTION"]),
    ("GRANT `some_role` TO `r`@`%`", ["unrecognised grant"]),
])
def test_f02_grant_parser(grant, unsafe):
    from web.safety import unsafe_privileges
    found = unsafe_privileges([grant])
    assert [f.split(":")[0] for f in found] == unsafe


# ---------- F03: X-Forwarded-For must not fool the rate limiter ----------

def _serve(app):
    """Run the app on a real uvicorn server, configured like production."""
    import socket
    import threading
    import time
    import uvicorn
    from web import serve
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(serve.uvicorn_config(app, host="127.0.0.1", port=port))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, f"http://127.0.0.1:{port}"


def test_f03_forwarded_header_cannot_reset_the_limit():
    import httpx
    app, _ = make_app(APP_RATE_LIMIT=3)
    server, thread, url = _serve(app)
    try:
        # Talk directly to the loopback server, even on machines with a proxy.
        with httpx.Client(trust_env=False) as client:
            codes = [
                client.get(f"{url}/api/search", params={"q": "x", "mode": "keyword"},
                           headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code
                for i in range(5)
            ]
    finally:
        server.should_exit = True
        thread.join(5)
    assert codes == [200, 200, 200, 429, 429]


def test_f03_forwarded_header_used_only_from_a_trusted_proxy():
    from starlette.requests import Request
    app, _ = make_app(APP_TRUSTED_PROXIES="10.1.1.1")

    def ip(peer, forwarded):
        scope = {"type": "http", "client": (peer, 1234), "headers":
                 [(b"x-forwarded-for", forwarded.encode())] if forwarded else []}
        return app.state.client_ip(Request(scope))
    assert ip("192.168.0.5", "1.2.3.4") == "192.168.0.5"   # not a trusted proxy
    assert ip("10.1.1.1", "1.2.3.4") == "1.2.3.4"           # trusted proxy
    assert ip("10.1.1.1", "6.6.6.6, 1.2.3.4") == "1.2.3.4"  # client-made first hop ignored
    assert ip("10.1.1.1", "") == "10.1.1.1"


# ---------- F04: the time limit stops the work, and searches are bounded ----------

def slow_embed(seconds):
    import time

    def embed(question):
        time.sleep(seconds)
        return fake_embed(question)
    return embed


def test_f04_no_sql_after_the_deadline():
    import time
    db = FakeDB()
    c, _ = client(db=db, embed=slow_embed(0.4), APP_REQUEST_TIMEOUT_S=0.2)
    r = c.get("/api/search", params={"q": "x"})
    assert r.status_code == 504
    time.sleep(0.6)  # let the worker thread finish its embedding
    assert not [s for s in db.log if "VEC_DISTANCE" in s]


def test_f04_each_statement_gets_the_remaining_time_as_max_statement_time():
    db = FakeDB()
    c, _ = client(db=db, APP_REQUEST_TIMEOUT_S=5)
    assert c.get("/api/search", params={"q": "x"}).status_code == 200
    first_search = next(i for i, s in enumerate(db.log) if "VEC_DISTANCE" in s)
    setting = db.log[first_search - 1]
    assert setting.startswith("SET SESSION max_statement_time")


def test_f04_busy_when_all_slots_and_the_queue_are_taken():
    from concurrent.futures import ThreadPoolExecutor
    c, _ = client(embed=slow_embed(0.5), APP_MAX_CONCURRENT=1, APP_MAX_QUEUE=0,
                  APP_REQUEST_TIMEOUT_S=5)
    with ThreadPoolExecutor(3) as pool:
        codes = sorted(f.result().status_code for f in
                       [pool.submit(c.get, "/api/search", params={"q": f"x{i}"}) for i in range(3)])
    assert codes == [200, 503, 503]


def test_f04_connections_get_read_and_write_timeouts(monkeypatch):
    import search
    seen = {}
    monkeypatch.setattr(search, "connect", lambda **kw: seen.update(kw) or "conn")
    search.connect_for_search(statement_timeout=7)
    assert seen["read_timeout"] >= 7 and seen["write_timeout"] >= 7
    assert "max_statement_time = 7" in seen["init_command"]


# ---------- F17: honest timings ----------

def counting_embed():
    calls = []

    def embed(question):
        calls.append(question)
        return fake_embed(question)
    return embed, calls


def test_f17_compare_has_one_embedding_and_a_real_sequential_total():
    embed, calls = counting_embed()
    c, _ = client(embed=embed)
    d = c.get("/api/search", params={"q": "x", "mode": "compare"}).json()
    assert len(calls) == 1
    t = d["timings"]
    statements = [s["ms"] for run in d["runs"].values() for s in run["statements"]]
    assert t["search_ms"] == pytest.approx(t["embed_ms"] + sum(statements), abs=0.01)
    assert t["request_ms"] >= t["search_ms"]
    assert t["diagnostics_ms"] >= 0
    for run in d["runs"].values():
        assert run["embed_shared"] is (run["mode"] != "keyword")


def test_f17_analyze_is_labelled_a_separate_run_and_nothing_is_subtracted():
    c, _ = client()
    d = c.get("/api/search", params={"q": "x"}).json()
    statement = d["runs"]["vector"]["statements"][0]
    assert statement["analyze"]["separate_run"] is True
    text = str(d).lower()
    assert "network" not in text


# ---------- F18/F19: weak-match flag and a non-English hint ----------

def far_rows():
    from webfakes import chunk_row
    return [chunk_row(9, 20, "Eros", 0.45)]


def test_f18_weak_match_when_the_best_distance_is_past_the_cutoff():
    db = FakeDB().on(lambda s: "VEC_DISTANCE_COSINE" in s and not s.startswith(("EXPLAIN", "ANALYZE")),
                     lambda s, p: far_rows())
    c, _ = client(db=db)
    rel = c.get("/api/search", params={"q": "Who walked on Mars?"}).json()["relevance"]
    assert rel["weak_match"] is True
    assert rel["best_distance"] == pytest.approx(0.45)
    assert 0.3 < rel["cutoff"] < 0.4          # results/environment.json
    assert "not a reliable" in rel["note"]
    assert "unfiltered answerable questions" in rel["note"]


def test_f18_close_match_is_not_weak():
    c, _ = client()
    rel = c.get("/api/search", params={"q": "ocean moons"}).json()["relevance"]
    assert rel["weak_match"] is False


def test_f18_no_flag_without_a_distance():
    c, _ = client()
    rel = c.get("/api/search", params={"q": "ocean moons", "mode": "keyword"}).json()["relevance"]
    assert rel["weak_match"] is None


@pytest.mark.parametrize("question, flagged", [
    ("Which moon has an ocean under its ice?", False),
    ("black hole merger gravitational waves", False),
    ("jupiter saturn uranus neptune", False),
    ("Welcher Mond hat einen Ozean unter dem Eis?", True),
    ("Quelle est la plus grande lune de Jupiter ?", True),
    ("¿Qué luna tiene un océano bajo el hielo?", True),
    ("Какая луна самая большая?", True),
    ("木星最大的卫星是哪个", True),
])
def test_f19_language_hint(question, flagged):
    c, _ = client()
    hint = c.get("/api/search", params={"q": question, "mode": "keyword"}).json()["language_hint"]
    assert hint["likely_non_english"] is flagged


# ---------- F20: one result per article ----------

def test_f20_group_by_article_keeps_the_best_passage_and_counts_the_rest():
    db = FakeDB()
    c, _ = client(db=db)
    d = c.get("/api/search", params={"q": "x", "limit": 10, "group_by_article": "true"}).json()
    run = d["runs"]["vector"]
    assert [(r["title"], r["more_passages"]) for r in run["results"]] == [
        ("Europa (moon)", 1), ("Enceladus", 0)]
    assert [r["rank"] for r in run["results"]] == [1, 2]
    assert run["grouped"] == {"passages_considered": 3, "articles": 2}
    sql, params = next((s, p) for s, p in db.calls
                       if "VEC_DISTANCE" in s and not s.startswith(("EXPLAIN", "ANALYZE")))
    assert params[-1] == 50  # 5 passages per article asked, at most 50


def test_f20_without_grouping_every_passage_is_listed():
    c, _ = client()
    run = c.get("/api/search", params={"q": "x"}).json()["runs"]["vector"]
    assert len(run["results"]) == 3 and "grouped" not in run


# ---------- F22-F24: limiter memory, compare weight, caches, health ----------

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_f22_stale_limiter_keys_are_dropped_on_a_timer():
    from web.app import RateLimiter
    clock = Clock()
    limiter = RateLimiter(5, 1.0, clock=clock)
    for i in range(20_000):
        limiter.check(f"10.{i // 65536}.{i // 256 % 256}.{i % 256}")
    clock.now += 2
    limiter.check("1.1.1.1")
    assert len(limiter.hits) == 1


def test_f22_limiter_has_a_hard_key_cap():
    from web.app import RateLimiter
    limiter = RateLimiter(5, 60.0, clock=Clock(), max_keys=100)
    for i in range(1000):
        limiter.check(f"key-{i}")
    assert len(limiter.hits) <= 100


def test_f22_compare_counts_three_searches():
    c, _ = client(APP_RATE_LIMIT=3)
    assert c.get("/api/search", params={"q": "x", "mode": "compare"}).status_code == 200
    assert c.get("/api/search", params={"q": "x"}).status_code == 429


def slow_handler(seconds, rows, counter):
    import time

    def handler(sql, params):
        counter.append(sql)
        time.sleep(seconds)
        return rows
    return handler


def test_f23_cold_cache_loads_once_for_concurrent_requests():
    from concurrent.futures import ThreadPoolExecutor
    calls = []
    db = FakeDB().on(lambda s: "FROM article_categories GROUP BY" in s,
                     slow_handler(0.3, [{"name": "Moons", "articles": 3}], calls))
    c, _ = client(db=db)
    with ThreadPoolExecutor(5) as pool:
        codes = [f.result().status_code for f in [pool.submit(c.get, "/api/categories") for _ in range(5)]]
    assert codes == [200] * 5
    assert len(calls) == 1


def test_f23_slow_catalogue_times_out():
    db = FakeDB().on(lambda s: "FROM article_categories GROUP BY" in s,
                     slow_handler(0.6, [], []))
    c, _ = client(db=db, APP_REQUEST_TIMEOUT_S=0.2)
    assert c.get("/api/categories").status_code == 504


def test_f24_live_does_not_touch_the_database():
    db = FakeDB()
    c, _ = client(db=db)
    r = c.get("/api/live")
    assert r.status_code == 200 and r.json()["status"] == "live"
    assert db.connections == 0


def test_f24_ready_checks_the_database_and_is_rate_limited():
    down = FakeDB().on(lambda s: s.startswith("SELECT VERSION()"),
                       pymysql.err.OperationalError(2003, "down"))
    c, _ = client(db=down)
    assert c.get("/api/ready").status_code == 503
    c, _ = client(APP_READY_LIMIT=2)
    assert [c.get("/api/ready").status_code for _ in range(3)] == [200, 200, 429]


# ---------- F26: unexpected errors ----------

def test_f26_unexpected_error_is_json_with_a_correlation_id(monkeypatch, caplog):
    from web import findings

    def broken(results):
        raise RuntimeError("secret detail that must not reach the client")
    monkeypatch.setattr(findings, "load", broken)
    c, _ = client()
    with caplog.at_level("ERROR"):
        r = c.get("/api/findings")
    assert r.status_code == 500
    body = r.json()["error"]
    assert body["code"] == "internal_error"
    assert "secret" not in r.text
    assert body["correlation_id"] and r.headers["X-Correlation-ID"] == body["correlation_id"]
    assert body["correlation_id"] in caplog.text
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"


# ---------- F27: data_version ----------

def test_f27_data_version_is_stable_and_follows_the_data():
    from web import version
    from webfakes import FakeConnection
    db = FakeDB()
    with FakeConnection(db).cursor() as cur:
        a = version.compute(cur, "model-x", 40)
        b = version.compute(cur, "model-x", 40)
    db.on(lambda s: s.startswith("SELECT id, revision_id FROM articles"),
          [{"id": 1, "revision_id": 100}, {"id": 2, "revision_id": 201}])
    with FakeConnection(db).cursor() as cur:
        changed = version.compute(cur, "model-x", 40)
        other_model = version.compute(cur, "model-y", 40)
    assert a["data_version"] == b["data_version"]
    assert len({a["data_version"], changed["data_version"], other_model["data_version"]}) == 3
    assert a["index"] == "`M`=16 `DISTANCE`=cosine"


def test_f27_search_map_and_findings_carry_the_version():
    app, _ = make_app()
    c = TestClient(app, base_url=BASE)
    live = c.get("/api/search", params={"q": "x"}).json()["data_version"]
    assert live and len(live) == 12
    m = c.get("/api/map").json()
    assert m["live_data_version"] == live
    assert m["stale"] is True            # the committed map was built from the real DB
    app.state.star_map.data_version = live
    app.state.clear_cache()
    assert c.get("/api/map").json()["stale"] is False
    f = c.get("/api/findings").json()["data_version"]
    assert f["live"] == live
    assert f["stale"] is False and f["checked"] == ["chunks", "model"]


def test_f27_findings_stale_when_the_live_corpus_differs():
    db = FakeDB().on(lambda s: s.startswith("SELECT COUNT(*) AS chunks FROM chunks"), [{"chunks": 999}])
    c, _ = client(db=db)
    assert c.get("/api/findings").json()["data_version"]["stale"] is True


# ---------- F28: only expected Host headers ----------

@pytest.mark.parametrize("host, allowed", [
    ("localhost", True), ("localhost:8000", True), ("127.0.0.1:8011", True),
    ("evil.example", False), ("localhost.evil.example", False),
])
def test_f28_unknown_hosts_are_refused(host, allowed):
    c, _ = client()
    r = c.get("/api/live", headers={"Host": host})
    assert (r.status_code == 200) is allowed
    if not allowed:
        assert r.status_code == 400
        assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_f28_extra_hosts_can_be_configured():
    c, _ = client(APP_ALLOWED_HOSTS="search.example.org")
    assert c.get("/api/live", headers={"Host": "search.example.org"}).status_code == 200
