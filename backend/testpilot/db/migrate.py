"""Executor de migrações SQL (ordem lexicográfica, cada arquivo em uma transação, com checksum)."""
from __future__ import annotations

import asyncio
import hashlib
import sys
from pathlib import Path

import asyncpg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


async def migrate(dsn: str, verbose: bool = True) -> list[str]:
    conn = await asyncpg.connect(dsn)
    applied_now: list[str] = []
    try:
        await conn.execute("CREATE SCHEMA IF NOT EXISTS core")
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS core.schema_migrations ("
            " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now(), checksum text NOT NULL)"
        )
        done = {r["version"]: r["checksum"] for r in await conn.fetch("SELECT version, checksum FROM core.schema_migrations")}
        for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
            sql = f.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if f.stem in done:
                if done[f.stem] != checksum:
                    raise RuntimeError(f"Migração {f.name} foi alterada depois de aplicada (checksum diferente).")
                continue
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO core.schema_migrations (version, checksum) VALUES ($1, $2)", f.stem, checksum
                )
            applied_now.append(f.stem)
            if verbose:
                print(f"  aplicada {f.name}")
    finally:
        await conn.close()
    return applied_now


def main() -> None:
    from testpilot.config import get_settings

    dsn = sys.argv[1] if len(sys.argv) > 1 else get_settings().database_url
    applied = asyncio.run(migrate(dsn))
    print(f"Migrações aplicadas: {len(applied)}")


if __name__ == "__main__":
    main()
