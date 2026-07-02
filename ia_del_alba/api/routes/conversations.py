"""Endpoints de lectura del historial de conversaciones.

GET /conversations            → lista de chats del tenant.
GET /conversations/{id}       → mensajes completos de un chat.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException

from ...config import settings
from ...db import repository as repo
from ..deps import get_tenant_id, get_user_id

router = APIRouter(tags=["conversations"])


@router.get("/conversations")
async def list_conversations(
    tenant_id: str = Depends(get_tenant_id),
    user_id: str = Depends(get_user_id),
) -> dict:
    rows = await repo.list_conversations(tenant_id, user_id)
    return {"conversations": [
        {
            "id": str(r["id"]),
            "title": r["title"],
            "created_at": r["created_at"].isoformat(),
            "updated_at": r["updated_at"].isoformat(),
        }
        for r in rows
    ]}


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    tenant_id: str = Depends(get_tenant_id),
    user_id: str = Depends(get_user_id),
) -> dict:
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="conversation_id inválido")
    if not await repo.conversation_exists(cid, tenant_id, user_id):
        raise HTTPException(status_code=404, detail="conversación no encontrada")
    rows = await repo.get_conversation_messages(
        cid, tenant_id, user_id, limit=settings.conversation_messages_limit)
    return {
        "conversation_id": conversation_id,
        "messages": [
            {
                "role": r["role"],
                "content": r["content"],
                "model_used": r["model_used"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in rows
        ],
    }
