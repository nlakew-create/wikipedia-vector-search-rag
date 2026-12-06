"""One place for the database connection settings.

Every script imports connect() from here instead of repeating host, port,
user and password. All settings come from .env (see .env.example), so each
team member can use their own port or password without editing code.
"""

import os
from pathlib import Path

import pymysql
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def settings():
    password = os.environ.get("MARIADB_PASSWORD")
    if not password:
        raise RuntimeError(
            "MARIADB_PASSWORD is not set. Copy .env.example to .env "
            "and fill in your passwords."
        )

    return {
        "host": os.environ.get("DB_HOST", "127.0.0.1"),
        "port": int(os.environ.get("DB_PORT", "3306")),
        "user": os.environ.get("MARIADB_USER", "wikiuser"),
        "password": password.encode("utf-8"),
        "database": os.environ.get("MARIADB_DATABASE", "wikipedia"),
    }


def connect(**options):
    """Open a connection. Extra options (cursorclass, autocommit, ...)
    are passed straight to pymysql.connect."""
    return pymysql.connect(
        **settings(),
        charset="utf8mb4",
        connect_timeout=10,
        # Send bytes as _binary'...' so a query vector can be passed
        # as raw float32 bytes (see search.to_vector_bytes).
        binary_prefix=True,
        **options,
    )
