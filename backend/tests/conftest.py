import asyncio
import os
from urllib.parse import urlsplit, urlunsplit

import pytest
import pytest_asyncio

# Banco de teste descartável. Ex.: TP_TEST_DB=postgresql://postgres@127.0.0.1:5432/tp_test
DSN = os.environ.get("TP_TEST_DB", "postgresql://postgres@/tp_test?host=/tmp")


def _admin_dsn(dsn: str) -> tuple[str, str]:
    """DSN do banco 'postgres' (para recriar o banco de teste) e o nome do banco de teste."""
    u = urlsplit(dsn)
    name = u.path.lstrip("/") or "tp_test"
    return urlunsplit((u.scheme, u.netloc, "/postgres", u.query, u.fragment)), name


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db():
    import asyncpg

    from testpilot.db.migrate import migrate
    from testpilot.db.pool import close_pool, init_pool
    from testpilot.security import vault
    admin, name = _admin_dsn(DSN)
    assert name.startswith("tp_test"), "por segurança, o banco de teste precisa se chamar tp_test*"
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    await migrate(DSN, verbose=False)
    vault.set_master_key_for_tests(b"k" * 32)
    await init_pool(DSN, 1, 4)
    yield
    await close_pool()
