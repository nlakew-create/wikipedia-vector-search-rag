"""The web interface: the same search as src/search.py, in a browser.

Run it with Docker (see README, "Web interface") or locally:

    uvicorn --app-dir src web.app:app --port 8000

Every SQL statement comes from search.py; this file only validates input,
runs the search through search.run_search(), and adds the evidence the
page shows (timings, EXPLAIN, ANALYZE). Settings come from environment
variables (database settings: the same ones as db.py):

    APP_RATE_LIMIT          searches per client IP per window (30)
    APP_RATE_WINDOW_S       the window in seconds (60)
    APP_REQUEST_TIMEOUT_S   time limit per search (10). Every stage checks
                            it; each statement gets the time left as
                            max_statement_time; sockets time out too.
    APP_MAX_CONCURRENT      searches that run at the same time (2)
    APP_MAX_QUEUE           searches that may wait for a slot (4); more
                            get 503 busy
    APP_MAX_QUESTION_CHARS  longest question accepted (300)
    APP_ANALYZE             1 = also run ANALYZE FORMAT=JSON for the
                            per-stage split inside MariaDB (1)
    APP_PRELOAD_MODEL       1 = load the embedding model at startup (1)
    APP_TRUSTED_PROXIES     comma-separated proxy addresses whose
                            X-Forwarded-For is believed (none). Run with
                            src/web/serve.py, which turns uvicorn's own
                            proxy-header handling off.
    APP_ALLOW_WRITE_ACCOUNT 1 = start even if the database account can
                            write (0: refuse; use the user wikireader)
    APP_RESULTS_DIR         where the findings page reads results (results/)
    APP_ALLOWED_HOSTS       extra Host names to answer (localhost,
                            127.0.0.1 and [::1] always)
"""

import asyncio
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections import OrderedDict, defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Literal, Optional

SRC = Path(__file__).resolve().parent.parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np  # noqa: E402
import pymysql  # noqa: E402
from fastapi import FastAPI, Query, Request  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from starlette.middleware.trustedhost import TrustedHostMiddleware  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402

import search  # noqa: E402
from web import findings, groups, hints, instrument, safety, version  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; font-src 'self'; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"),
}
STAR_MAP = STATIC / "data" / "star_map.json"
log = logging.getLogger("web")


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.rate_limit = int(env.get("APP_RATE_LIMIT", "30"))
        # Filter previews (the star map dims excluded articles while you
        # change the filters) are cheap: no embedding, one small query.
        self.preview_limit = int(env.get("APP_PREVIEW_LIMIT", "120"))
        self.rate_window = float(env.get("APP_RATE_WINDOW_S", "60"))
        self.timeout = float(env.get("APP_REQUEST_TIMEOUT_S", "10"))
        self.max_question = int(env.get("APP_MAX_QUESTION_CHARS", "300"))
        # Searches that run at the same time, and how many more may wait.
        self.max_concurrent = int(env.get("APP_MAX_CONCURRENT", "2"))
        self.max_queue = int(env.get("APP_MAX_QUEUE", "4"))
        self.analyze = env.get("APP_ANALYZE", "1") != "0"
        # /api/ready touches the database, so it has its own limit.
        self.ready_limit = int(env.get("APP_READY_LIMIT", "60"))
        self.preload_model = env.get("APP_PRELOAD_MODEL", "1") != "0"
        # Addresses of reverse proxies whose X-Forwarded-For we believe.
        # Empty (the default): the header is ignored.
        self.trusted_proxies = {p.strip() for p in env.get(
            "APP_TRUSTED_PROXIES", "").split(",") if p.strip()}
        self.allow_write_account = env.get("APP_ALLOW_WRITE_ACCOUNT",
                                           "0") == "1"
        # Host headers the app answers (others get 400): local names plus
        # APP_ALLOWED_HOSTS (comma-separated), e.g. a real server name.
        self.allowed_hosts = ["localhost", "127.0.0.1", "[::1]"] + [
            h.strip() for h in env.get("APP_ALLOWED_HOSTS", "").split(",")
            if h.strip()]
        self.questions_file = Path(env.get(
            "APP_QUESTIONS_FILE",
            SRC.parent / "data" / "evaluation_questions.json"))
        # Index Lab sliders: their own, looser limit (each call is small).
        self.lab_limit = int(env.get("APP_LAB_LIMIT", "120"))
        self.results_dir = Path(env.get("APP_RESULTS_DIR",
                                        SRC.parent / "results"))


class RateLimiter:
    """Sliding window per client: at most `limit` hits per `window` s.

    Kept in this process's memory only: with several worker processes,
    each counts on its own. Once per window, clients with no hit inside
    the window are dropped; at most `max_keys` clients are kept (the
    least recently seen goes first).
    """

    def __init__(self, limit, window, clock=time.monotonic, max_keys=10_000):
        self.limit, self.window, self.clock = limit, window, clock
        self.max_keys = max_keys
        self.hits = OrderedDict()
        self.lock = threading.Lock()
        self.next_sweep = clock() + window

    def check(self, key, weight=1):
        """Count `weight` hits for key. Return 0 if allowed, else the
        seconds to wait."""
        weight = max(1, min(weight, self.limit))
        now = self.clock()
        with self.lock:
            if now >= self.next_sweep:
                self.sweep(now)
            hits = self.hits.get(key)
            if hits is None:
                while len(self.hits) >= self.max_keys:
                    self.hits.popitem(last=False)
                hits = self.hits[key] = deque()
            else:
                self.hits.move_to_end(key)
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            over = len(hits) + weight - self.limit
            if over > 0:
                return max(1, int(hits[over - 1] + self.window - now + 0.999))
            hits.extend([now] * weight)
            return 0

    def sweep(self, now):
        cutoff = now - self.window
        for key in [k for k, v in self.hits.items() if not v or v[-1] <= cutoff]:
            del self.hits[key]
        self.next_sweep = now + self.window


class DeadlineExceeded(Exception):
    pass


class Busy(Exception):
    pass


class Deadline:
    """The time left for one request. Every stage checks it, so a request
    that has already answered 504 does not go on to run SQL."""

    def __init__(self, seconds, clock=time.monotonic):
        self.clock = clock
        self.end = clock() + seconds

    def remaining(self):
        return self.end - self.clock()

    def check(self, stage):
        if self.remaining() <= 0:
            raise DeadlineExceeded(stage)


class Gate:
    """At most `concurrent` searches run; at most `queue` more wait. A
    thread gate (not asyncio), because the work runs in worker threads
    and the slot must stay taken until the thread really stops."""

    def __init__(self, concurrent, queue):
        self.slots = threading.BoundedSemaphore(concurrent)
        self.queue = queue
        self.waiting = 0
        self.lock = threading.Lock()

    def enter(self, deadline):
        if self.slots.acquire(blocking=False):
            return
        with self.lock:
            if self.waiting >= self.queue:
                raise Busy()
            self.waiting += 1
        try:
            if not self.slots.acquire(timeout=max(0.0, deadline.remaining())):
                raise DeadlineExceeded("waiting for a free slot")
        finally:
            with self.lock:
                self.waiting -= 1

    def leave(self):
        self.slots.release()


class StarMap:
    """The 2D map of the articles (src/build_star_map.py) and the same
    PCA transform for a question vector."""

    def __init__(self, path=STAR_MAP):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.articles = data["articles"]
        self.model = data.get("model")
        self.chunks = data.get("chunks")
        self.explained_variance = data.get("explained_variance")
        self.data_version = data.get("data_version")
        self.mean = np.array(data["mean"], dtype="float32")
        self.components = np.array(data["components"], dtype="float32")

    def project(self, vector_bytes):
        v = np.frombuffer(vector_bytes, dtype="<f4")
        x, y = (v - self.mean) @ self.components.T
        return {"x": round(float(x), 5), "y": round(float(y), 5)}


class ApiError(Exception):
    def __init__(self, status, code, message, headers=None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.headers = headers or {}


def plain(value):
    """A value from a MariaDB row as JSON."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return value


def result_row(rank, row, mode):
    out = {"rank": rank, "chunk_id": row["chunk_id"],
           "article_id": row.get("article_id"),
           "chunk_index": row.get("chunk_index"),
           "title": row["title"], "url": row.get("url"),
           "word_count": row.get("word_count"),
           "last_edited": row.get("last_edited"),
           "content": row.get("content", "")}
    if "more_passages" in row:
        out["more_passages"] = row["more_passages"]
    if mode == "vector":
        out["distance"] = float(row["distance"])
    elif mode == "keyword":
        out["score"] = float(row["score"])
    else:
        out["rrf_score"] = float(row["rrf_score"])
        out["vector_rank"] = row.get("vector_rank")
        out["keyword_rank"] = row.get("keyword_rank")
    return {k: plain(v) for k, v in out.items()}


def create_app(config=None, connect=None, embed=None):
    """Build the app. Tests pass their own connect/embed (no DB, no model)."""
    config = config or Config()
    limiter = RateLimiter(config.rate_limit, config.rate_window)
    preview_limiter = RateLimiter(config.preview_limit, config.rate_window)
    ready_limiter = RateLimiter(config.ready_limit, config.rate_window)
    lab_limiter = RateLimiter(config.lab_limit, config.rate_window)
    cache_locks = defaultdict(threading.Lock)
    star_map = StarMap() if STAR_MAP.exists() else None
    embed_lock = threading.Lock()
    gate = Gate(config.max_concurrent, config.max_queue)
    cutoff = findings.cutoff(config.results_dir)
    cache = {}

    def default_connect():
        return search.connect_for_search(
            statement_timeout=config.timeout,
            cursorclass=pymysql.cursors.DictCursor)

    def default_embed(question):
        with embed_lock:  # one model, shared by all requests
            return search.embed(question)

    connect = connect or default_connect
    raw_embed = embed or default_embed
    embeddings = OrderedDict()
    embeddings_lock = threading.Lock()

    def embed(question):
        """The question's vector, from a small cache: sliders send the
        same question again and again."""
        with embeddings_lock:
            if question in embeddings:
                embeddings.move_to_end(question)
                return embeddings[question]
        vector = raw_embed(question)
        with embeddings_lock:
            embeddings[question] = vector
            while len(embeddings) > 64:
                embeddings.popitem(last=False)
        return vector

    def check_account():
        """Refuse to start with a database account that can write."""
        try:
            connection = connect()
        except pymysql.err.MySQLError as error:
            log.warning("Could not check the database account at startup "
                        "(%s); /api/ready reports the database state.", error)
            return
        try:
            with connection.cursor() as cursor:
                unsafe = safety.unsafe_privileges(safety.account_grants(cursor))
        finally:
            connection.close()
        if not unsafe:
            return
        message = ("The database account has write privileges ("
                   + ", ".join(unsafe) + "). The web app must use the "
                   "read-only user wikireader (see .env.example).")
        if config.allow_write_account:
            log.warning("%s Starting anyway: APP_ALLOW_WRITE_ACCOUNT=1.",
                        message)
            return
        log.error(message)
        raise RuntimeError(message)

    @asynccontextmanager
    async def lifespan(app):
        if not os.environ.get("MARIADB_PASSWORD") and connect is default_connect:
            log.error("No database password. For Docker, set "
                      "WIKIREADER_PASSWORD in .env (see .env.example).")
        await run_in_threadpool(check_account)
        if config.preload_model:
            start = perf_counter()
            await run_in_threadpool(embed, "warm up")
            log.warning("Embedding model loaded in %.1f s",
                        perf_counter() - start)
        yield

    app = FastAPI(title="Wikipedia astronomy search", docs_url=None,
                  redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.config = config
    app.state.limiter = limiter
    app.state.star_map = star_map
    app.state.clear_cache = cache.clear

    # Added before the headers middleware, so that one wraps it and its
    # 400 answers get the security headers too.
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=config.allowed_hosts)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.exception_handler(Exception)
    async def unexpected_error(request, error):
        """Any error we did not expect: log it with an id, and give the
        client only that id. This handler runs outside the middleware
        above, so it adds the security headers itself."""
        correlation_id = uuid.uuid4().hex[:12]
        log.error("Unexpected error %s on %s %s", correlation_id,
                  request.method, request.url.path,
                  exc_info=(type(error), error, error.__traceback__))
        return JSONResponse(
            status_code=500,
            headers={**SECURITY_HEADERS, "X-Correlation-ID": correlation_id},
            content={"error": {"code": "internal_error",
                               "message": "Something went wrong on the "
                               "server. Quote this id if you report it.",
                               "correlation_id": correlation_id}})

    @app.exception_handler(ApiError)
    async def api_error(request, error):
        return JSONResponse(status_code=error.status, headers=error.headers,
                            content={"error": {"code": error.code,
                                               "message": error.message}})

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        fields = []
        for e in error.errors():
            where = ".".join(str(p) for p in e["loc"] if p != "query")
            fields.append({"field": where, "message": e["msg"]})
        message = "; ".join(f"{f['field']}: {f['message']}" for f in fields)
        return JSONResponse(status_code=422, content={"error": {
            "code": "invalid_input", "message": message, "fields": fields}})

    def client_ip(request):
        """The address the rate limit counts. X-Forwarded-For is read only
        when the connection comes from a trusted proxy, and then from the
        right: the last hop that is not a trusted proxy is the client.
        Hops further left were written by the client and prove nothing."""
        peer = request.client.host if request.client else "unknown"
        if peer not in config.trusted_proxies:
            return peer
        hops = [h.strip() for h in request.headers.get(
            "x-forwarded-for", "").split(",") if h.strip()]
        for hop in reversed(hops):
            if hop not in config.trusted_proxies:
                return hop
        return peer

    app.state.client_ip = client_ip

    # ----- pages -------------------------------------------------------

    # One app shell for every screen; the page's own router shows the
    # screen for the path.
    for screen in ("/", "/explore", "/compare", "/lab", "/expeditions"):
        app.add_api_route(screen, lambda: FileResponse(STATIC / "app.html"),
                          include_in_schema=False)

    @app.get("/findings", include_in_schema=False)
    async def page_findings():
        return FileResponse(STATIC / "findings.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ----- API ---------------------------------------------------------

    def statement_budget(cursor, deadline, stage):
        """Before each statement: stop if the time is up, else let MariaDB
        stop the statement itself when the time runs out."""
        deadline.check(stage)
        cursor.execute("SET SESSION max_statement_time = %s",
                       (round(max(0.001, deadline.remaining()), 3),))

    def run_mode(cursor, mode, question, vector, limit, filters, deadline,
                 group=False):
        # Grouped: ask for up to 5 passages per article (at most 50), then
        # keep the best passage of each article.
        fetch = min(50, limit * 5) if group else limit
        rows, steps = search.run_search(
            cursor, mode, question, vector, fetch,
            before=lambda cur, role: statement_budget(cur, deadline, role),
            **filters)
        considered = len(rows)
        if group:
            rows = group_by_article(rows)[:limit]
        statements = [statement_evidence(cursor, step, deadline)
                      for step in steps]
        path = instrument.choose_path(mode, search.has_filters(filters),
                                      statements[0]["explain"], steps)
        path["lookup_label"] = instrument.lookup_label(mode, path["key"])
        analysed = [s["analyze"] for s in statements]
        return {
            "mode": mode, "path": path, "statements": statements,
            "sql_ms": round(sum(s["ms"] for s in statements), 3),
            "rows_returned": len(rows),
            # None when a diagnostic run failed: unknown, not zero.
            "chunk_rows_read": (sum(a["chunk_rows_read"] for a in analysed)
                                if all(analysed) else None),
            "results": [result_row(i, r, mode)
                        for i, r in enumerate(rows, start=1)],
            **({"grouped": {"passages_considered": considered,
                            "articles": len(rows)}} if group else {}),
        }

    def group_by_article(rows):
        """The best (first) passage of each article, in rank order, with
        the number of its other passages among the rows."""
        best, extra = {}, defaultdict(int)
        for row in rows:
            if row["article_id"] in best:
                extra[row["article_id"]] += 1
            else:
                best[row["article_id"]] = row
        return [{**row, "more_passages": extra[aid]} for aid, row in best.items()]

    def statement_evidence(cursor, step, deadline):
        """EXPLAIN and ANALYZE for one statement that already ran. These
        are diagnostics: if either fails, the search result still stands
        and the statement is marked "unavailable"."""
        out = {"role": step["role"], "sql": step["sql"].strip(),
               "params": [plain(p) for p in search.shown_params(
                   step["params"])],
               "ms": round(step["ms"], 3), "rows": step["rows"],
               "explain": None, "analyze": None, "diagnostics": "ok"}
        if deadline.remaining() < 0.05:
            out["diagnostics"] = "skipped: time limit"
            return out
        start = perf_counter()
        try:
            statement_budget(cursor, deadline, "diagnostics")
            cursor.execute("EXPLAIN " + step["sql"], step["params"])
            out["explain"] = instrument.explain_rows(cursor.fetchall())
            if config.analyze:
                cursor.execute("ANALYZE FORMAT=JSON " + step["sql"],
                               step["params"])
                row = cursor.fetchone()
                out["analyze"] = instrument.server_split(
                    next(iter(row.values())) if row else None)
                if out["analyze"] is None:
                    out["diagnostics"] = "unavailable"
        except (pymysql.err.MySQLError, DeadlineExceeded) as error:
            log.warning("diagnostics failed: %s", error)
            out["diagnostics"] = "unavailable"
        out["diagnostics_ms"] = round((perf_counter() - start) * 1000, 3)
        return out

    def do_search(question, mode, limit, filters, deadline, group=False):
        gate.enter(deadline)
        try:
            return search_within(question, mode, limit, filters, deadline,
                                 group)
        finally:
            gate.leave()

    def search_within(question, mode, limit, filters, deadline, group):
        modes = list(search.MODES) if mode == "compare" else [mode]
        vector, embed_ms, embed_cached = None, 0.0, None
        if any(m != "keyword" for m in modes):
            deadline.check("embedding")
            with embeddings_lock:
                embed_cached = question in embeddings
            start = perf_counter()
            vector = embed(question)
            embed_ms = (perf_counter() - start) * 1000
        deadline.check("search")
        connection = connect()
        try:
            with connection.cursor() as cursor:
                runs = {}
                for m in modes:
                    run = run_mode(cursor, m, question, vector, limit,
                                   filters, deadline, group)
                    # In compare mode the one embedding is shared by vector
                    # and hybrid; total_ms is "this method on its own".
                    run["embed_ms"] = round(embed_ms, 3) if m != "keyword" \
                        else 0.0
                    run["embed_shared"] = mode == "compare" and m != "keyword"
                    run["total_ms"] = round(run["embed_ms"] + run["sql_ms"],
                                            3)
                    runs[m] = run
                matches = None
                if search.has_filters(filters) and deadline.remaining() > 0.05:
                    statement_budget(cursor, deadline, "filter ids")
                    matches = filter_ids(cursor, filters)
        finally:
            connection.close()
        point = None
        if vector is not None and star_map is not None:
            point = star_map.project(vector)
        statements = [s for run in runs.values() for s in run["statements"]]
        timings = {
            # Embedding (once) + every search statement, one after another.
            "embed_ms": round(embed_ms, 3),
            # True: this question was embedded before and came from the
            # cache, so embed_ms is not the model's time (None: no vector).
            "embed_cached": embed_cached,
            "search_ms": round(embed_ms + sum(s["ms"] for s in statements), 3),
            # EXPLAIN + ANALYZE: separate runs of the same statements.
            "diagnostics_ms": round(sum(s.get("diagnostics_ms", 0)
                                        for s in statements), 3),
        }
        return runs, point, matches, timings

    def filter_ids(cursor, filters):
        cursor.execute(*search.build_filter_query(**filters))
        return [r["id"] for r in cursor.fetchall()]

    @app.get("/api/search")
    async def api_search(
            request: Request,
            q: str = Query(..., max_length=2000),
            category: Optional[str] = Query(None, max_length=512),
            min_words: Optional[int] = Query(None, ge=0, le=10_000_000),
            edited_after: Optional[date] = None,
            linked_from: Optional[str] = Query(None, max_length=512),
            limit: int = Query(10, ge=1, le=50),
            mode: Literal["vector", "keyword", "hybrid", "compare"] = "vector",
            group_by_article: bool = False):
        request_start = perf_counter()
        question = q.strip()
        if not question:
            raise ApiError(422, "invalid_input", "Enter a question.")
        if len(question) > config.max_question:
            raise ApiError(422, "invalid_input",
                           f"The question is longer than "
                           f"{config.max_question} characters.")
        # Compare runs three searches, so it counts three.
        wait = limiter.check(client_ip(request),
                             weight=3 if mode == "compare" else 1)
        if wait:
            raise ApiError(429, "rate_limited",
                           f"Too many searches. Try again in {wait} s.",
                           {"Retry-After": str(wait)})
        filters = parse_filters(category, min_words, edited_after,
                                linked_from)
        deadline = Deadline(config.timeout)
        try:
            runs, point, matches, timings = await asyncio.wait_for(
                run_in_threadpool(do_search, question, mode, limit, filters,
                                  deadline, group_by_article),
                timeout=max(0.001, deadline.remaining()))
        except (asyncio.TimeoutError, DeadlineExceeded):
            raise ApiError(504, "timeout",
                           f"The search took longer than {config.timeout:g} s.")
        except Busy:
            raise ApiError(503, "busy", "The server is busy with other "
                           "searches. Try again in a moment.",
                           {"Retry-After": "1"})
        except ValueError as error:  # e.g. too many tokens for the model
            raise ApiError(422, "invalid_input", str(error))
        except pymysql.err.OperationalError as error:
            if error.args and error.args[0] == 1969:  # max_statement_time
                raise ApiError(504, "timeout", "MariaDB stopped the "
                               "statement at max_statement_time.")
            log.exception("database unavailable")
            raise ApiError(503, "database_unavailable",
                           "The database is not reachable.")
        except pymysql.err.MySQLError:
            log.exception("database error")
            raise ApiError(500, "database_error",
                           "The database returned an error.")

        response = {
            "data_version": await live_version_id(),
            "question": question, "mode": mode, "limit": limit,
            "group_by_article": group_by_article,
            "filters": {k: plain(v) for k, v in filters.items()},
            "ef_search": search.EF_SEARCH,
            # request_ms: the whole request in this app (queue, embedding,
            # SQL, diagnostics). search_ms: embedding + search SQL only.
            "timings": {**timings, "request_ms": round(
                (perf_counter() - request_start) * 1000, 3)},
            "runs": runs,
            # Where the question lands on the star map (None in keyword
            # mode: no vector), and the article ids that pass the filters
            # (None without filters).
            "map_point": point,
            "filter_matches": matches,
            "relevance": hints.relevance(runs, cutoff),
            "language_hint": hints.language_hint(question),
        }
        if mode == "compare":
            seen = defaultdict(list)
            for m, run in runs.items():
                for r in run["results"]:
                    seen[str(r["chunk_id"])].append(m)
            response["overlap"] = dict(seen)
        return response

    def cached(key, seconds, load):
        """Cache with one loader at a time per key: requests that arrive
        while it loads wait for that result instead of loading again."""
        def fresh():
            hit = cache.get(key)
            return hit if hit and time.monotonic() - hit[0] < seconds else None
        hit = fresh()
        if hit:
            return hit[1]
        with cache_locks[key]:
            hit = fresh()
            if hit:
                return hit[1]
            value = load()
            cache[key] = (time.monotonic(), value)
            return value

    def load_version():
        connection = connect()
        try:
            with connection.cursor() as cursor:
                return version.compute(cursor, search.MODEL_NAME,
                                       search.EF_SEARCH)
        finally:
            connection.close()

    async def live_version():
        """The live data fingerprint (cached 5 min), or None if the
        database cannot give it right now."""
        try:
            return await asyncio.wait_for(
                run_in_threadpool(cached, "version", 300, load_version),
                timeout=config.timeout)
        except (asyncio.TimeoutError, pymysql.err.MySQLError) as error:
            log.warning("data_version unavailable: %s", error)
            return None

    async def live_version_id():
        live = await live_version()
        return live["data_version"] if live else None

    async def cached_endpoint(key, seconds, load, what):
        try:
            return await asyncio.wait_for(
                run_in_threadpool(cached, key, seconds, load),
                timeout=config.timeout)
        except asyncio.TimeoutError:
            raise ApiError(504, "timeout", f"Loading {what} took too long.")
        except pymysql.err.MySQLError:
            log.exception(what)
            raise ApiError(503, "database_unavailable",
                           "The database is not reachable.")

    def load_catalogue():
        connection = connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT category AS name, COUNT(*) AS articles "
                    "FROM article_categories GROUP BY category "
                    "ORDER BY articles DESC, category")
                categories = cursor.fetchall()
                cursor.execute("SELECT title FROM articles ORDER BY title")
                titles = [r["title"] for r in cursor.fetchall()]
                cursor.execute(
                    "SELECT COUNT(*) AS articles, MIN(last_edited) AS "
                    "first_edit, MAX(last_edited) AS last_edit, "
                    "MIN(word_count) AS min_words, MAX(word_count) AS "
                    "max_words, (SELECT COUNT(*) FROM chunks) AS chunks "
                    "FROM articles")
                stats = {k: plain(v) for k, v in cursor.fetchone().items()}
        finally:
            connection.close()
        return {"categories": categories, "titles": titles, "stats": stats}

    def parse_filters(category, min_words, edited_after, linked_from):
        return dict(category=category or None, min_words=min_words,
                    edited_after=edited_after,
                    linked_from=(linked_from or "").strip() or None)

    @app.get("/api/filter")
    async def api_filter(
            request: Request,
            category: Optional[str] = Query(None, max_length=512),
            min_words: Optional[int] = Query(None, ge=0, le=10_000_000),
            edited_after: Optional[date] = None,
            linked_from: Optional[str] = Query(None, max_length=512)):
        """The articles that pass these filters, for the map preview."""
        wait = preview_limiter.check(client_ip(request))
        if wait:
            raise ApiError(429, "rate_limited",
                           f"Too many filter changes. Try again in {wait} s.",
                           {"Retry-After": str(wait)})
        filters = parse_filters(category, min_words, edited_after,
                                linked_from)

        def load():
            connection = connect()
            try:
                with connection.cursor() as cursor:
                    return filter_ids(cursor, filters)
            finally:
                connection.close()
        try:
            ids = await asyncio.wait_for(run_in_threadpool(load),
                                         timeout=config.timeout)
        except asyncio.TimeoutError:
            raise ApiError(504, "timeout", "The filter took too long.")
        except pymysql.err.MySQLError:
            log.exception("filter")
            raise ApiError(503, "database_unavailable",
                           "The database is not reachable.")
        return {"filters": {k: plain(v) for k, v in filters.items()},
                "articles": ids, "count": len(ids)}

    # ----- Index Lab --------------------------------------------------

    def check_lab_limit(request):
        wait = lab_limiter.check(client_ip(request))
        if wait:
            raise ApiError(429, "rate_limited",
                           f"Too many lab requests. Try again in {wait} s.",
                           {"Retry-After": str(wait)})

    def lab_question(q):
        question = q.strip()
        if not question:
            raise ApiError(422, "invalid_input", "Enter a question.")
        if len(question) > config.max_question:
            raise ApiError(422, "invalid_input", f"The question is longer "
                           f"than {config.max_question} characters.")
        return question

    async def run_lab(work, *args):
        deadline = Deadline(config.timeout)

        def guarded():
            gate.enter(deadline)
            try:
                return work(deadline, *args)
            finally:
                gate.leave()
        try:
            return await asyncio.wait_for(run_in_threadpool(guarded),
                                          timeout=max(0.001, deadline.remaining()))
        except (asyncio.TimeoutError, DeadlineExceeded):
            raise ApiError(504, "timeout", "The lab measurement took too long.")
        except Busy:
            raise ApiError(503, "busy", "The server is busy. Try again in a "
                           "moment.", {"Retry-After": "1"})
        except pymysql.err.MySQLError:
            log.exception("lab")
            raise ApiError(503, "database_unavailable",
                           "The database is not reachable.")

    def timed(cursor, deadline, sql, params, repeats):
        """Median time of `repeats` runs, and the rows of the last one."""
        times, rows = [], []
        for _ in range(repeats):
            statement_budget(cursor, deadline, "lab")
            start = perf_counter()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            times.append((perf_counter() - start) * 1000)
        return round(sorted(times)[len(times) // 2], 3), rows

    def measure_ef(deadline, question, ef, k):
        vector = embed(question)
        connection = connect()
        try:
            with connection.cursor() as cursor:
                # Per session only: other searches keep EF_SEARCH.
                cursor.execute("SET SESSION mhnsw_ef_search = %s", (ef,))
                hnsw_ms, hnsw = timed(cursor, deadline,
                                      *search.build_fast_query(vector, k), 3)
                exact_ms, exact = timed(cursor, deadline,
                                        *search.build_query(vector, k, exact=True), 3)
        finally:
            connection.close()
        found = {r["chunk_id"] for r in hnsw}
        brief = lambda rows: [{"chunk_id": r["chunk_id"], "title": r["title"]} for r in rows]  # noqa: E731
        return {"ef_search": ef, "k": k, "repeats": 3,
                "recall": round(len(found & {r["chunk_id"] for r in exact})
                                / max(1, len(exact)), 4),
                "hnsw_ms": hnsw_ms, "exact_ms": exact_ms,
                "hnsw": brief(hnsw), "exact": brief(exact),
                "missed": brief([r for r in exact if r["chunk_id"] not in found])}

    @app.get("/api/lab/ef")
    async def api_lab_ef(request: Request,
                         q: str = Query(..., max_length=2000),
                         ef: int = Query(40, ge=10, le=400),
                         k: int = Query(10, ge=1, le=50)):
        """Recall of the vector index against exact search, and both
        latencies (median of 3), for one question at one ef_search."""
        question = lab_question(q)
        check_lab_limit(request)
        result = await run_lab(measure_ef, question, ef, k)
        return {**result, "data_version": await live_version_id()}

    def explain_plan(deadline, question, k, min_words):
        vector = embed(question)
        sql, params = search.build_query(vector, k, min_words=min_words)
        connection = connect()
        try:
            with connection.cursor() as cursor:
                statement_budget(cursor, deadline, "plan")
                cursor.execute("EXPLAIN " + sql, params)
                explain = instrument.explain_rows(cursor.fetchall())
                statement_budget(cursor, deadline, "count")
                cursor.execute(
                    "SELECT COUNT(DISTINCT a.id) AS articles, COUNT(*) AS chunks "
                    "FROM chunks AS c JOIN articles AS a ON a.id = c.article_id "
                    "WHERE a.word_count >= %s", (min_words,))
                counts = cursor.fetchone()
                ms, rows = timed(cursor, deadline, sql, params, 1)
        finally:
            connection.close()
        uses_index = any(r["vector_index"] for r in explain)
        return {"k": k, "min_words": min_words, "uses_index": uses_index,
                "path": "filtered_index" if uses_index else "filtered_exact",
                "articles": int(counts["articles"]), "chunks": int(counts["chunks"]),
                "rows": len(rows), "ms": ms, "explain": explain,
                "sql": sql.strip()}

    @app.get("/api/lab/plan")
    async def api_lab_plan(request: Request,
                           q: str = Query(..., max_length=2000),
                           k: int = Query(10, ge=1, le=50),
                           min_words: int = Query(0, ge=0, le=100_000)):
        """The real query plan of a filtered vector search: does MariaDB
        use the vector index, or scan the matching chunks exactly?"""
        question = lab_question(q)
        check_lab_limit(request)
        return await run_lab(explain_plan, question, k, min_words)

    @app.get("/api/lab/transactions")
    async def api_lab_transactions():
        """The recorded run of src/demo_transactions.py, for replay. The
        web app never writes to the database."""
        data = await run_in_threadpool(findings.transactions, config.results_dir)
        if data is None:
            raise ApiError(404, "not_recorded",
                           "results/demo_transactions.txt is missing.")
        return data

    @app.get("/api/questions")
    async def api_questions():
        """The evaluation questions (without answer labels)."""
        return {"questions": await run_in_threadpool(
            cached, "questions", 300,
            lambda: findings.questions(config.questions_file))}

    def load_map():
        connection = connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT a.id, a.page_id, a.revision_id, a.title, a.word_count, "
                    "GROUP_CONCAT(ac.category SEPARATOR '|') AS categories "
                    "FROM articles AS a "
                    "LEFT JOIN article_categories AS ac ON ac.article_id = a.id "
                    "GROUP BY a.id")
                live = {r["page_id"]: r for r in cursor.fetchall()}
        finally:
            connection.close()
        articles = []
        changed = len(star_map.articles) != len(live)
        for saved in star_map.articles:
            row = live.get(saved["page_id"])
            if row is None:
                changed = True
                continue
            changed = changed or saved["revision_id"] != row["revision_id"]
            articles.append({
                **saved, "id": row["id"], "title": row["title"],
                "word_count": row["word_count"],
                "group": groups.topic((row["categories"] or "").split("|")),
            })
        return {"articles": articles,
                "explained_variance": star_map.explained_variance,
                "missing": len(star_map.articles) - len(articles),
                "corpus_changed": changed,
                "groups": groups.legend(),
                "data_version": star_map.data_version}

    @app.get("/api/map")
    async def api_map():
        """The star map: article positions (from star_map.json) with their
        live word counts."""
        if star_map is None:
            raise ApiError(404, "no_map", "Run src/build_star_map.py first.")
        data = await cached_endpoint("map", 300, load_map, "the star map")
        live = await live_version()
        # Row IDs and index settings can change without altering the map.
        # Compare Wikipedia revisions, embedding model and vector count instead.
        changed = data["corpus_changed"]
        model_changed = live is not None and star_map.model != live["model"]
        count_changed = live is not None and star_map.chunks != live["chunks"]
        return {k: v for k, v in data.items() if k != "corpus_changed"} | {
            "live_data_version": live["data_version"] if live else None,
            "stale": changed or model_changed or count_changed,
        }

    @app.get("/api/categories")
    async def api_categories():
        return await cached_endpoint("catalogue", 300, load_catalogue,
                                     "the categories")

    @app.get("/api/findings")
    async def api_findings():
        data = await cached_endpoint(
            "findings", 60, lambda: findings.load(config.results_dir),
            "the findings")
        return {**data, "data_version": findings.staleness(
            data.get("environment", {}), await live_version())}

    @app.get("/api/live")
    async def api_live():
        """The process is up. No database, no model: cheap enough for a
        container liveness probe."""
        return {"status": "live"}

    @app.get("/api/ready")
    async def api_ready(request: Request):
        """Ready to search: the database answers. Rate limited."""
        wait = ready_limiter.check(client_ip(request))
        if wait:
            raise ApiError(429, "rate_limited",
                           f"Too many checks. Try again in {wait} s.",
                           {"Retry-After": str(wait)})
        return await readiness()

    @app.get("/api/health", include_in_schema=False)
    async def api_health(request: Request):
        """Old name of /api/ready, kept for the current page."""
        return await api_ready(request)

    async def readiness():
        def check():
            connection = connect()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT VERSION() AS version")
                    return cursor.fetchone()["version"]
            finally:
                connection.close()
        try:
            version = await asyncio.wait_for(run_in_threadpool(check),
                                             timeout=config.timeout)
        except Exception:  # noqa: BLE001 - any failure means "not healthy"
            return JSONResponse(status_code=503, content={
                "status": "unavailable", "database": None})
        return {"status": "ready", "database": version,
                "model": search.MODEL_NAME, "ef_search": search.EF_SEARCH}

    return app


app = create_app()
