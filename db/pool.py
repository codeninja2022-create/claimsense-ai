"""Database connections for the MCP server and the API's audit rows: `with connect(dsn) as conn:` everywhere it used psycopg.connect.

Off by default (a new connection each time, as before), so tests, evals and one-off scripts are unchanged. The MCP
server and the API switch it on at start-up: one API read opened about five TLS connections in MCP, half of its CPU,
and one more in the API for its audit row (about 47 ms).

Same behaviour either way: leaving the block commits, an exception rolls back. A pooled connection is checked before
it is lent (the database may have dropped it). A full pool or an unreachable database raises PoolTimeout, a
psycopg.OperationalError, so callers fail closed as they already do."""
from __future__ import annotations

import threading

import psycopg

MIN_SIZE, MAX_SIZE = 1, 5       # db.t4g.micro allows about 80 connections; one MCP task needs few
TIMEOUT_S = 3.0                 # below the MCP client's 5 s, so the caller gets an error and not a timeout

_pools: dict = {}
_settings: dict | None = None
_lock = threading.Lock()


def enable(min_size: int = MIN_SIZE, max_size: int = MAX_SIZE, timeout: float = TIMEOUT_S) -> None:
    global _settings
    _settings = {"min_size": min_size, "max_size": max_size, "timeout": timeout}


def disable() -> None:
    """Close every pool and go back to one connection per call."""
    global _settings
    with _lock:
        _settings = None
        while _pools:
            _pools.popitem()[1].close()


def connect(dsn: str):
    if _settings is None:
        return psycopg.connect(dsn)
    with _lock:
        pool = _pools.get(dsn)
        if pool is None:
            from psycopg_pool import ConnectionPool

            pool = _pools[dsn] = ConnectionPool(dsn, open=True, check=ConnectionPool.check_connection, **_settings)
    return pool.connection()
