"""Cliente Redis compartido (rate limiting distribuido).

redis.asyncio gestiona su propio pool de conexiones. Se hace ping en el lifespan
de FastAPI; si Redis no responde, el rate limiter aplica su política de
fallback (ver config.rate_limit_fail_open).
"""
from __future__ import annotations

from functools import lru_cache

import redis.asyncio as redis

from .config import settings


@lru_cache(maxsize=1)
def get_redis() -> redis.Redis:
    return redis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_timeout=1.0,           # no bloquear la request si Redis tarda
        socket_connect_timeout=1.0,
        health_check_interval=30,
    )


async def close_redis() -> None:
    client = get_redis()
    await client.aclose()
