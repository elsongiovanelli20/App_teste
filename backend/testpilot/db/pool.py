"""Pool asyncpg (Apache-2.0). Consultas em SQL explícito para manter o plano de execução previsível."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import asyncpg

_pool: asyncpg.Pool | None = None


async def _init_conn(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def init_pool(dsn: str, min_size: int = 2, max_size: int = 20) -> asyncpg.Pool:
    global _pool
    _pool = await asyncpg.create_pool(dsn, min_size=min_size, max_size=max_size, init=_init_conn,
                                      command_timeout=60, statement_cache_size=256,
                                      server_settings={"timezone": "UTC", "application_name": "testpilot"})
    return _pool


async def init_pool_waiting(dsn: str, min_size: int = 2, max_size: int = 20, max_wait_s: int = 1800) -> asyncpg.Pool:
    """Na subida do Windows o Postgres pode ainda estar iniciando (ou se recuperando de um desligamento brusco, o que leva
    minutos): espera o banco em vez de desistir na primeira tentativa."""
    import asyncio
    import logging
    import time
    log = logging.getLogger("testpilot.db")
    t0, delay = time.monotonic(), 2.0
    while True:
        try:
            return await init_pool(dsn, min_size, max_size)
        except (asyncpg.CannotConnectNowError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            if time.monotonic() - t0 > max_wait_s:
                raise
            log.warning("Banco ainda não está pronto (%s); nova tentativa em %.0f s", type(e).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 30.0)


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


def pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Pool de banco não inicializado")
    return _pool


@asynccontextmanager
async def connection() -> AsyncIterator[asyncpg.Connection]:
    async with pool().acquire() as conn:
        yield conn


@asynccontextmanager
async def transaction() -> AsyncIterator[asyncpg.Connection]:
    async with pool().acquire() as conn:
        async with conn.transaction():
            yield conn


def rows(records: list[asyncpg.Record]) -> list[dict[str, Any]]:
    return [dict(r) for r in records]


def row(record: asyncpg.Record | None) -> dict[str, Any] | None:
    return dict(record) if record else None
