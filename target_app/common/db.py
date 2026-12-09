"""Postgres (Neon) access through a small connection pool."""
from __future__ import annotations

import os
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from .config import get_faults, get_section

_pool: ConnectionPool | None = None


class DBUnavailable(Exception):
    """Database could not be reached or no connection became free in time."""


def init_pool(service: str) -> None:
    global _pool
    cfg = get_section(service)
    url = get_section("db").get("url_override") or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    _pool = ConnectionPool(
        url,
        min_size=1,
        max_size=int(cfg["db_pool_max"]),
        timeout=float(cfg["db_pool_timeout_s"]),
        max_idle=240,
        open=False,
        check=ConnectionPool.check_connection,
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,
            "connect_timeout": 10,
        },
        name=f"{service}-pool",
    )
    _pool.open(wait=False)  


def close_pool() -> None:
    if _pool is not None:
        _pool.close()


def pool_stats() -> dict:
    if _pool is None:
        return {}
    s = _pool.get_stats()
    return {
        "pool_size": s.get("pool_size"),
        "pool_max": s.get("pool_max"),
        "pool_available": s.get("pool_available"),
        "requests_waiting": s.get("requests_waiting"),
        "connections_errors": s.get("connections_errors"),
    }


@contextmanager
def db_conn(service: str):
    """Borrow a connection. Commits on success, rolls back on error."""
    if _pool is None:
        raise DBUnavailable("database pool is not initialised")
    try:
        with _pool.connection() as conn:
            slow = get_faults(service).get("db_slow_ms", 0)
            if slow:
                conn.execute("SELECT pg_sleep(%s)", (slow / 1000,)) 
            yield conn
    except PoolTimeout as exc:
        s = pool_stats()
        raise DBUnavailable(
            "timed out waiting for a database connection "
            f"(pool_size={s.get('pool_size')}, available={s.get('pool_available')}, "
            f"waiting={s.get('requests_waiting')})"
        ) from exc
    except psycopg.OperationalError as exc:
        raise DBUnavailable(f"database error: {type(exc).__name__}: {exc}") from exc


def check_db() -> str:
    try:
        assert _pool is not None
        with _pool.connection(timeout=1.0) as conn:
            conn.execute("SELECT 1")
        return "ok"
    except Exception as exc: 
        return f"error: {type(exc).__name__}"
