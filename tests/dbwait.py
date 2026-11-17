"""Wait until the test MariaDB really answers, then return a connection.

A fresh MariaDB container first runs a short setup server without network
access, then restarts. A ping can succeed during setup while the real
server is not up yet, so we retry until a real query works.

    python tests/dbwait.py      # CI: wait, then exit 0 (or 1 after the timeout)
"""

import os
import sys
import time

import pymysql


def settings():
    return dict(
        host=os.environ["TEST_DB_HOST"],
        port=int(os.environ.get("TEST_DB_PORT", "3306")),
        user=os.environ["TEST_DB_USER"],
        password=os.environ["TEST_DB_PASSWORD"],
        database=os.environ["TEST_DB_NAME"],
        charset="utf8mb4", binary_prefix=True, connect_timeout=5)


def connect_when_ready(timeout=60.0, every=0.5, **options):
    """Retry every `every` seconds, up to `timeout`, until SELECT 1 works."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            connection = pymysql.connect(**{**settings(), **options})
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            return connection
        except pymysql.err.MySQLError as error:
            last = error
        if time.monotonic() >= deadline:
            raise TimeoutError(f"MariaDB did not answer within {timeout:.0f} s: {last}")
        time.sleep(every)


if __name__ == "__main__":
    start = time.monotonic()
    try:
        connect_when_ready().close()
    except TimeoutError as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    print(f"MariaDB ready after {time.monotonic() - start:.1f} s")
