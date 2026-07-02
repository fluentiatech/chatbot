"""Pool de conexiones async a Postgres con pgvector registrado.

El pool se abre en el lifespan de FastAPI (api/app.py) y se cierra al apagar.
Nada de estado en memoria del proceso para los datos: todo en Postgres.
"""
from __future__ import annotations

import logging

from psycopg_pool import AsyncConnectionPool
from pgvector.psycopg import register_vector_async

from ..config import settings

log = logging.getLogger("ia_del_alba.db")


async def _configure(conn) -> None:
    # Registra el tipo `vector` en cada conexión nueva del pool.
    await register_vector_async(conn)


pool = AsyncConnectionPool(
    conninfo=settings.database_url,
    min_size=settings.db_pool_min,
    max_size=settings.db_pool_max,
    open=False,                # se abre explícitamente en el lifespan
    configure=_configure,
    # autocommit=True: cada operación es su transacción salvo bloques explícitos.
    # prepare_threshold=None: DESACTIVA los prepared statements del lado servidor.
    # Imprescindible con PgBouncer en modo 'transaction' (las sentencias
    # preparadas no sobreviven al cambio de conexión física y romperían). Sin
    # PgBouncer es inocuo (solo una micro-optimización menos).
    kwargs={"autocommit": True, "prepare_threshold": None},
)


async def open_pool() -> None:
    # Arranque resiliente: abrimos el pool y esperamos un poco a tener conexión,
    # pero NO abortamos si la BD aún no responde (p. ej. arranca después). El pool
    # reintenta en segundo plano; /health reflejará el estado y /chat degrada con
    # su mensaje de seguridad mientras tanto.
    await pool.open()
    try:
        await pool.wait(timeout=5.0)
    except Exception as exc:  # noqa: BLE001 — no tumbar el arranque por la BD
        log.warning("Pool de BD no listo al arrancar (%s). Reintentará en segundo plano.", exc)


async def close_pool() -> None:
    await pool.close()
