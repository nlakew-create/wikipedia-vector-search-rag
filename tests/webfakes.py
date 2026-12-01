"""A fake database and embedding for the web API tests (no MariaDB, no
model). Each SQL statement is answered by the first handler whose test
matches; a handler can return rows or raise."""

import struct
from datetime import datetime
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"
VECTOR = struct.pack("<384f", *([0.05] * 384))
FAST_ANALYZE = (FIXTURES / "analyze" / "fast.txt").read_text(encoding="utf-8")


def chunk_row(chunk_id, article_id, title, distance=0.3, **extra):
    return {"chunk_id": chunk_id, "article_id": article_id, "chunk_index": 0,
            "title": title, "url": f"https://en.wikipedia.org/wiki/{title}",
            "word_count": 1000, "last_edited": datetime(2026, 1, 1),
            "content": f"Passage about {title}.", "distance": distance,
            **extra}


def vector_rows():
    return [chunk_row(1, 10, "Europa (moon)", 0.31),
            chunk_row(2, 10, "Europa (moon)", 0.32),
            chunk_row(3, 11, "Enceladus", 0.33)]


def keyword_rows():
    return [{**chunk_row(3, 11, "Enceladus"), "score": 12.5},
            {**chunk_row(4, 12, "Titan (moon)"), "score": 8.0}]


def hybrid_rows():
    return [{**chunk_row(3, 11, "Enceladus"), "rrf_score": 0.032,
             "vector_rank": 3, "keyword_rank": 1}]


EXPLAIN_FAST = [{"id": 2, "select_type": "DERIVED", "table": "chunks",
                 "type": "index", "key": "idx_embedding", "rows": "8685",
                 "Extra": ""}]


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.db.log.append(sql)
        self.db.calls.append((sql, params))
        for test, handler in self.db.handlers:
            if test(sql):
                result = handler(sql, params) if callable(handler) else handler
                if isinstance(result, BaseException):
                    raise result
                self.rows = list(result)
                return len(self.rows)
        raise AssertionError(f"unexpected SQL: {sql[:120]}")

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakeConnection:
    def __init__(self, db):
        self.db = db
        self.closed = False

    def cursor(self, *args):
        return FakeCursor(self.db)

    def close(self):
        self.closed = True


class FakeDB:
    """Default answers for every statement the app sends. Tests put their
    own handlers in front with `on(...)`."""

    def __init__(self):
        self.log = []
        self.calls = []
        self.connections = 0
        self.handlers = []
        self.defaults()

    def on(self, test, handler):
        self.handlers.insert(0, (test, handler))
        return self

    def connect(self):
        self.connections += 1
        return FakeConnection(self.db_self())

    def db_self(self):
        return self

    def defaults(self):
        h = self.handlers
        h.append((lambda s: s.startswith("SET "), []))
        h.append((lambda s: s.startswith("SHOW GRANTS"),
                  [{"Grants for wikireader@%":
                    "GRANT USAGE ON *.* TO `wikireader`@`%`"},
                   {"Grants for wikireader@%":
                    "GRANT SELECT ON `wikipedia`.* TO `wikireader`@`%`"}]))
        h.append((lambda s: s.startswith("EXPLAIN "), EXPLAIN_FAST))
        h.append((lambda s: s.startswith("ANALYZE FORMAT=JSON"),
                  [{"ANALYZE": FAST_ANALYZE}]))
        h.append((lambda s: "WITH vector_hits" in s, lambda s, p: hybrid_rows()))
        h.append((lambda s: "AGAINST" in s and "VEC_DISTANCE" not in s,
                  lambda s, p: keyword_rows()))
        h.append((lambda s: "VEC_DISTANCE_COSINE" in s,
                  lambda s, p: vector_rows()))
        h.append((lambda s: s.startswith("SELECT a.id FROM articles"),
                  [{"id": 10}, {"id": 11}]))
        h.append((lambda s: "FROM article_categories GROUP BY" in s,
                  [{"name": "Moons of Jupiter", "articles": 15}]))
        h.append((lambda s: s.startswith("SELECT title FROM articles"),
                  [{"title": "Europa (moon)"}]))
        h.append((lambda s: "MIN(last_edited)" in s,
                  [{"articles": 291, "first_edit": datetime(2025, 1, 1),
                    "last_edit": datetime(2026, 1, 1), "min_words": 80,
                    "max_words": 17000, "chunks": 10417}]))
        h.append((lambda s: "GROUP_CONCAT(ac.category" in s,
                  [{"id": 1, "word_count": 1000, "categories": "Moons of Jupiter"}]))
        h.append((lambda s: s.startswith("SELECT id, revision_id FROM articles"),
                  [{"id": 1, "revision_id": 100}, {"id": 2, "revision_id": 200}]))
        h.append((lambda s: s.startswith("SHOW CREATE TABLE chunks"),
                  [{"Table": "chunks", "Create Table":
                    "CREATE TABLE `chunks` (\n  VECTOR KEY `idx_embedding` "
                    "(`embedding`) `M`=16 `DISTANCE`=cosine\n)"}]))
        h.append((lambda s: s.startswith("SELECT COUNT(*) AS chunks FROM chunks"),
                  [{"chunks": 10417}]))
        h.append((lambda s: s.startswith("SELECT VERSION()"),
                  [{"version": "11.8.9-MariaDB"}]))


def fake_embed(question):
    return VECTOR


def make_app(db=None, embed=fake_embed, **env):
    """The web app on a fake DB. env overrides the APP_* settings."""
    from web import app as webapp
    settings = {"APP_PRELOAD_MODEL": "0", **{k: str(v) for k, v in env.items()}}
    db = db or FakeDB()
    application = webapp.create_app(webapp.Config(settings), connect=db.connect,
                                    embed=embed)
    return application, db
