"""Web API tests with a fake database and a fake embedding (tests/webfakes.py).
No MariaDB and no model needed; CI runs them (requirements-test.txt)."""

import pymysql
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from webfakes import FIXTURES, FakeDB, make_app  # noqa: E402
from web import instrument  # noqa: E402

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
        codes = [httpx.get(f"{url}/api/search", params={"q": "x", "mode": "keyword"},
                           headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code
                 for i in range(5)]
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
