"""Postgres connection and migrations."""
from __future__ import annotations

import os
from importlib import resources

import psycopg
from psycopg.rows import dict_row

DEFAULT_DSN = "postgresql://postgres@localhost:5432/icu"


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or os.environ.get("ICU_DSN", DEFAULT_DSN), row_factory=dict_row)


def migrate(conn: psycopg.Connection) -> list[str]:
    files = sorted(p for p in resources.files("icufeed.sql").iterdir() if p.name.endswith(".sql"))
    with conn.transaction():
        for f in files:
            conn.execute(f.read_text())
    return [f.name for f in files]
