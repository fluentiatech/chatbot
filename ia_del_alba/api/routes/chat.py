"""POST /chat — consulta al asistente (STATELESS).

El historial reciente lo envía el cliente (vive en el navegador; no se guarda
nada en BD). Sin él, cada pregunta es independiente.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...chat_service import handle_chat
from ..deps import get_tenant_id
from ..ratelimit import rate_limit

router = APIRouter(tags=["chat"])
log = logging.getLogger("ia_del_alba.chat")

_FAILSAFE = ("Ahora mismo no puedo responderte por un problema técnico. "
            "Inténtalo de nuevo en unos instantes, por favor.")


class Message(BaseModel):
    role: str
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    # Historial reciente que mantiene el cliente (se reinicia al refrescar).
    history: list[Message] = Field(default_factory=list, max_length=20)


class Citation(BaseModel):
    n: int
    chunk_id: str
    title: str | None
    source_type: str
    source_url: str | None


class ChatResponseModel(BaseModel):
    answer: str
    answered: bool
    model_used: str | None
    citations: list[Citation]
    plan: dict


@router.post("/chat", response_model=ChatResponseModel, dependencies=[Depends(rate_limit)])
async def chat(req: ChatRequest, tenant_id: str = Depends(get_tenant_id)) -> ChatResponseModel:
    try:
        result = await handle_chat(
            tenant_id=tenant_id,
            query=req.query,
            history=[m.model_dump() for m in req.history],
        )
    except Exception:  # noqa: BLE001 — nunca devolver un 500 crudo al usuario
        log.exception("Fallo procesando /chat (tenant=%s)", tenant_id)
        return ChatResponseModel(
            answer=_FAILSAFE, answered=False, model_used=None, citations=[], plan={})
    return ChatResponseModel(
        answer=result.answer,
        answered=result.answered,
        model_used=result.model_used,
        citations=result.citations,
        plan=result.plan,
    )
