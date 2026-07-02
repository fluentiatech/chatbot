"""Cliente Gemini único y compartido (SDK google-genai).

Centraliza la creación del cliente y la resiliencia de las llamadas:
- Cliente async (`client.aio`) para no bloquear el event loop de FastAPI.
- `call_gemini()`: reintentos con backoff exponencial + jitter ante errores
  transitorios (429 / 5xx / red), y un semáforo global que acota la concurrencia
  hacia la API (suaviza los límites de RPM/TPM).
"""
from __future__ import annotations

import asyncio
import logging
import random
from functools import lru_cache
from typing import Awaitable, Callable, TypeVar

from google import genai
from google.genai import types as genai_types

from .config import settings

log = logging.getLogger("ia_del_alba.gemini")

T = TypeVar("T")

# Acota cuántas llamadas a Gemini hay en vuelo a la vez en todo el proceso.
_semaphore = asyncio.Semaphore(settings.gemini_max_concurrency)

# Códigos HTTP que merece la pena reintentar (transitorios). El 429 (rate limit)
# y los 5xx se reintentan; los 4xx de cliente (400/401/403/404) NO.
_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


@lru_cache(maxsize=1)
def get_client() -> genai.Client:
    if not settings.gemini_api_key:
        raise RuntimeError(
            "GEMINI_API_KEY no configurada. Copia .env.example a .env y rellénala."
        )
    return genai.Client(
        api_key=settings.gemini_api_key,
        http_options=genai_types.HttpOptions(timeout=settings.gemini_timeout_ms),
    )


def _is_retryable(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in _RETRYABLE_STATUS
    # Errores de red/tiempo sin código: por nombre de clase.
    name = type(exc).__name__.lower()
    return any(k in name for k in ("timeout", "connect", "unavailable", "temporar", "deadline"))


async def call_gemini(factory: Callable[[], Awaitable[T]]) -> T:
    """Ejecuta una llamada a Gemini con semáforo + reintentos.

    `factory` debe devolver el awaitable de la llamada (se vuelve a invocar en
    cada reintento). Reintenta solo errores transitorios; los de cliente fallan
    de inmediato. Backoff exponencial con jitter.
    """
    attempts = max(1, settings.gemini_retry_attempts)
    base = settings.gemini_retry_base_delay
    last: Exception | None = None
    for i in range(attempts):
        try:
            async with _semaphore:
                return await factory()
        except Exception as exc:  # noqa: BLE001 — clasificamos por tipo/código
            last = exc
            if i == attempts - 1 or not _is_retryable(exc):
                raise
            delay = base * (2 ** i) + random.uniform(0, base)
            log.warning("Gemini transitorio (%s); reintento %d/%d en %.2fs",
                        type(exc).__name__, i + 1, attempts - 1, delay)
            await asyncio.sleep(delay)
    assert last is not None
    raise last
