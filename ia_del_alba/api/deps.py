"""Dependencias de request: contexto de tenant.

De momento, el tenant llega por cabecera `X-Tenant-Id` y por defecto es el
Albacete. Aquí entrarían auth y rate limit (§10) cuando se publique el bot.
"""
from __future__ import annotations

from fastapi import Header, Request

from ..config import settings


async def get_tenant_id(x_tenant_id: str | None = Header(default=None)) -> str:
    return x_tenant_id or settings.default_tenant


async def get_user_id(
    request: Request,
    x_user_id: str | None = Header(default=None),
) -> str:
    """Identificador de usuario (aislamiento de conversaciones, §8/§10).

    Sin login todavía: el front envía un UUID estable por navegador en la
    cabecera `X-User-Id`. Si falta, NO usamos un cajón común 'anonymous'
    (filtraría conversaciones entre usuarios): caemos a un id derivado de la IP,
    así clientes sin cabecera quedan al menos aislados por origen.
    """
    if x_user_id:
        return x_user_id
    client_ip = request.client.host if request.client else "unknown"
    return f"anon-{client_ip}"
