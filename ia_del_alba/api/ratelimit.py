"""Rate limiting distribuido con Redis — control de coste (§10).

Tres capas, de la más barata de rechazar a la más cara:
  1. Token-bucket por usuario+IP (ráfagas)  → 429
  2. Cupo diario por usuario                 → 429
  3. Tope GLOBAL diario (cortafuegos)        → 503  ← protege la factura

Todo en Redis para que funcione entre varios workers/instancias. Si Redis no
responde, se aplica `rate_limit_fail_open` (por defecto fail-closed: ante la
duda, NO gastar). Como red mínima, hay un token-bucket en memoria de respaldo.

El token-bucket es un script Lua atómico (sin condiciones de carrera entre
réplicas). Los cupos diarios son INCR + EXPIRE atómicos.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from redis.exceptions import RedisError

from ..config import settings
from ..redis_client import get_redis
from .deps import get_user_id

# ── Scripts Lua ──────────────────────────────────────────────────
# Token-bucket: KEYS[1]=clave; ARGV: capacidad, recarga/seg, ahora(s), coste.
# Devuelve {permitido(0/1), retry_after(s)}.
_BUCKET_LUA = """
local cap  = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local now  = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local d = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(d[1])
local ts = tonumber(d[2])
if tokens == nil then tokens = cap; ts = now end
tokens = math.min(cap, tokens + math.max(0, now - ts) * rate)
local allowed = 0
if tokens >= cost then tokens = tokens - cost; allowed = 1 end
redis.call('HMSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', KEYS[1], 3600)
local retry = 0
if allowed == 0 then retry = math.ceil((cost - tokens) / rate) end
return {allowed, retry}
"""

# Contador diario: KEYS[1]=clave; ARGV: límite, ttl. Devuelve 1 ok / 0 superado.
_DAILY_LUA = """
local c = redis.call('INCR', KEYS[1])
if c == 1 then redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2])) end
if c > tonumber(ARGV[1]) then return 0 else return 1 end
"""

_DAY_TTL = 90000  # > 24 h; la clave lleva la fecha, así que se renueva sola


@dataclass
class _Decision:
    ok: bool
    code: int = 200
    detail: str = ""
    retry_after: int = 0


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


async def _evaluate_redis(key: str) -> _Decision:
    r = get_redis()
    day = _today()

    # 1. Ráfaga por usuario+IP (token-bucket)
    allowed, retry = await r.eval(
        _BUCKET_LUA, 1, f"rl:min:{key}",
        settings.rate_limit_burst, settings.rate_limit_per_minute / 60.0,
        time.time(), 1,
    )
    if int(allowed) == 0:
        return _Decision(False, status.HTTP_429_TOO_MANY_REQUESTS,
                         "Vas muy rápido. Espera unos segundos e inténtalo de nuevo.",
                         int(retry) or 5)

    # 2. Cupo diario por usuario
    ok = await r.eval(_DAILY_LUA, 1, f"rl:uday:{key}:{day}",
                      settings.rate_limit_per_day, _DAY_TTL)
    if int(ok) == 0:
        return _Decision(False, status.HTTP_429_TOO_MANY_REQUESTS,
                         "Has alcanzado el límite de consultas por hoy. Vuelve mañana.",
                         3600)

    # 3. Cortafuegos GLOBAL diario (protección de coste)
    ok = await r.eval(_DAILY_LUA, 1, f"rl:global:{day}",
                      settings.global_daily_limit, _DAY_TTL)
    if int(ok) == 0:
        return _Decision(False, status.HTTP_503_SERVICE_UNAVAILABLE,
                         "El asistente está descansando por hoy. Vuelve mañana, ¡gracias!",
                         3600)

    return _Decision(True)


# ── Fallback en memoria (solo si Redis falla) ────────────────────
_buckets: dict[str, tuple[float, float]] = {}
_lock = asyncio.Lock()


async def _evaluate_inproc(key: str) -> _Decision:
    cap = float(settings.rate_limit_burst)
    rate = settings.rate_limit_per_minute / 60.0
    now = time.monotonic()
    async with _lock:
        tokens, ts = _buckets.get(key, (cap, now))
        tokens = min(cap, tokens + (now - ts) * rate)
        if tokens < 1.0:
            _buckets[key] = (tokens, now)
            return _Decision(False, status.HTTP_429_TOO_MANY_REQUESTS,
                             "Vas muy rápido. Espera unos segundos.", 5)
        _buckets[key] = (tokens - 1.0, now)
    return _Decision(True)


async def rate_limit(request: Request, user_id: str = Depends(get_user_id)) -> None:
    client_ip = request.client.host if request.client else "unknown"
    key = f"{user_id}:{client_ip}"
    try:
        decision = await _evaluate_redis(key)
    except (RedisError, OSError, asyncio.TimeoutError):
        # Redis caído: política configurable. Por coste, por defecto fail-closed,
        # pero con un token-bucket local como red mínima de disponibilidad.
        if settings.rate_limit_fail_open:
            decision = _Decision(True)
        else:
            decision = await _evaluate_inproc(key)

    if not decision.ok:
        raise HTTPException(
            status_code=decision.code,
            detail=decision.detail,
            headers={"Retry-After": str(decision.retry_after)},
        )
