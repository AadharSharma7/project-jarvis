"""Run with python -m jarvis.migrate before starting a new app version."""

import asyncio
from pathlib import Path

import asyncpg

from .database import connection_options

MIGRATIONS = sorted(Path(__file__).with_name("migrations").glob("*.sql"))


async def migrate(conn):
    async with conn.transaction():
        # Serialize competing migration jobs before either reads or creates the ledger.
        await conn.execute("SELECT pg_advisory_xact_lock(1246901843, 1)")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS jarvis_migrations (
                version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        applied = {
            r["version"]
            for r in await conn.fetch("SELECT version FROM jarvis_migrations")
        }
        for script in MIGRATIONS:
            if script.name not in applied:
                await conn.execute(script.read_text())
                await conn.execute(
                    "INSERT INTO jarvis_migrations(version) VALUES ($1)", script.name
                )


async def check_schema(conn):
    try:
        applied = {
            r["version"]
            for r in await conn.fetch("SELECT version FROM jarvis_migrations")
        }
    except asyncpg.UndefinedTableError:
        applied = set()
    if any(script.name not in applied for script in MIGRATIONS):
        raise RuntimeError(
            "Database migrations are pending. Run python -m jarvis.migrate."
        )


async def main():
    conn = await asyncpg.connect(**connection_options())
    try:
        await migrate(conn)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
