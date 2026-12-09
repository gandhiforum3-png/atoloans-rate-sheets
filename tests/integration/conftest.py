"""
Integration tests talk to a real Postgres (the atoloan database, with the schema
atoloan-backend's scripts/run_migrations.py creates) and, for the live parser
test, to Claude. Each test skips when what it needs isn't available.
"""
import asyncio

import pytest


def _db_ready() -> bool:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.db import get_database_url

    async def probe():
        engine = create_async_engine(get_database_url())
        try:
            async with engine.connect() as conn:
                return bool(await conn.scalar(text("SELECT to_regclass('public.bank_info') IS NOT NULL")))
        except Exception:
            return False
        finally:
            await engine.dispose()

    return asyncio.run(probe())


@pytest.fixture(scope="session")
def require_db():
    if not _db_ready():
        pytest.skip("Postgres with atoloan-backend's schema is not available")
