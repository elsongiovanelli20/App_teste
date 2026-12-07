import asyncio
import os
import subprocess

import pytest
import pytest_asyncio

DSN = os.environ.get("TP_TEST_DB", "postgresql://postgres@/tp_test?host=/tmp")


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db():
    from testpilot.db.migrate import migrate
    from testpilot.db.pool import close_pool, init_pool
    from testpilot.security import vault
    subprocess.run(["psql", "-h", "/tmp", "-U", "postgres", "-qc", "DROP DATABASE IF EXISTS tp_test"], check=True)
    subprocess.run(["psql", "-h", "/tmp", "-U", "postgres", "-qc", "CREATE DATABASE tp_test"], check=True)
    await migrate(DSN, verbose=False)
    vault.set_master_key_for_tests(b"k" * 32)
    await init_pool(DSN, 1, 4)
    yield
    await close_pool()
