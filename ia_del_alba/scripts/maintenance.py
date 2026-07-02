"""Mantenimiento de query_logs: crea particiones por adelantado y aplica
retención (suelta las particiones mensuales más viejas que log_retention_days).

Programar p. ej. una vez al día:
    python -m ia_del_alba.scripts.maintenance

Cron (Linux):   0 4 * * *  cd /app && python -m ia_del_alba.scripts.maintenance
Windows:        Programador de tareas → diario → este comando.
"""
from __future__ import annotations

import asyncio

from ..config import settings
from ..db.pool import close_pool, open_pool, pool


async def main() -> None:
    await open_pool()
    try:
        async with pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT maintain_query_logs(%s)", (settings.log_retention_days,))
        print(f"Mantenimiento OK (retención {settings.log_retention_days} días).")
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
