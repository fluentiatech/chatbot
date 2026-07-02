"""Aplica las migraciones SQL en orden. Idempotente (usa IF NOT EXISTS).

    python -m ia_del_alba.scripts.migrate
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import psycopg

from ..config import settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "db" / "migrations"


async def main() -> None:
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not files:
        print("No hay migraciones.")
        return
    async with await psycopg.AsyncConnection.connect(settings.database_url, autocommit=True) as conn:
        for f in files:
            sql = f.read_text(encoding="utf-8")
            print(f"-> aplicando {f.name} ...")
            await conn.execute(sql)
    print("Migraciones aplicadas.")


if __name__ == "__main__":
    asyncio.run(main())
