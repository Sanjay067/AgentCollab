from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

_pool: ConnectionPool | None = None
_active_schema: str | None = None


def configure_pool(*, database_url: str | None = None, schema: str | None = None) -> None:
    """Allows tests or runtime overrides to set target DB URL and optional isolated schema."""
    global _pool, _active_schema
    if _pool is not None:
        _pool.close()
        _pool = None
    if database_url is not None:
        settings.database_url = database_url
    _active_schema = schema


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        if not settings.database_url:
            raise RuntimeError(
                "DATABASE_URL is not configured. Set your cloud PostgreSQL URL in .env."
            )

        def _configure_conn(conn: psycopg.Connection) -> None:
            if _active_schema:
                conn.execute(f"SET search_path TO {_active_schema}, public")

        _pool = ConnectionPool(
            conninfo=settings.database_url,
            min_size=1,
            max_size=10,
            max_lifetime=300,
            max_idle=60,
            reconnect_timeout=15,
            open=True,
            configure=_configure_conn if _active_schema else None,
            kwargs={
                "row_factory": dict_row,
                "autocommit": True,
                "prepare_threshold": None,
                "connect_timeout": 10,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    with get_pool().connection() as conn:
        yield conn
