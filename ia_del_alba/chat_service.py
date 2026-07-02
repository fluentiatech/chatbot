"""Orquestación de una consulta de chat de principio a fin (STATELESS).

El chat es efímero: NO se guarda nada en base de datos. El historial reciente lo
manda el cliente en cada petición (vive en el navegador y se reinicia al
refrescar). La BD se usa solo para el conocimiento (retrieval), no para guardar
conversaciones.

Flujo:
  1. Plan de retrieval (clasificador + reescritura de follow-up con el historial
     que envía el cliente).
  2. Búsqueda híbrida (vectorial + léxico, RRF).
  3. Rerank + umbral + post-proceso (dedup, lost-in-the-middle).
  4. Generar respuesta GROUNDED en el contexto (o declinar).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import settings
from .generation.generate import generate_answer
from .generation.prompt import no_se_message
from .generation.router import select_model
from .retrieval.planner import plan_retrieval
from .retrieval.postprocess import deduplicate, reorder_lost_in_the_middle
from .retrieval.rerank import passes_threshold, rerank
from .retrieval.search import search

_VALID_ROLES = {"user", "assistant"}


@dataclass
class ChatResponse:
    answer: str
    answered: bool                # False si declinó por umbral (§5.4)
    model_used: str | None
    citations: list[dict]
    plan: dict


def _clean_history(history: list[dict] | None) -> list[dict]:
    """Normaliza el historial que manda el cliente: solo roles válidos y se queda
    con los últimos N turnos (control de tokens; cada mensaje se trunca luego)."""
    if not history:
        return []
    clean = [
        {"role": m["role"], "content": str(m.get("content", ""))}
        for m in history
        if isinstance(m, dict) and m.get("role") in _VALID_ROLES and m.get("content")
    ]
    return clean[-settings.history_turns * 2:]


async def handle_chat(*, tenant_id: str, query: str,
                      history: list[dict] | None = None) -> ChatResponse:
    history = _clean_history(history)

    # 1. Plan de retrieval (usa el historial del cliente para resolver follow-ups)
    plan = await plan_retrieval(query, history)

    # 2. Búsqueda híbrida. En enumeraciones, recall amplio.
    top_k = settings.listing_top_k if plan.is_listing else None
    candidates = await search(tenant_id=tenant_id, plan=plan, top_k=top_k)

    # 2b. Red de seguridad: el único filtro DURO es la temporada. Si no recupera
    # nada con confianza, reintenta sin ese filtro (dato evergreen sin temporada).
    if plan.season and not passes_threshold(candidates):
        plan.notes.append("reintento sin filtro de temporada (recall bajo)")
        plan.season = None
        candidates = await search(tenant_id=tenant_id, plan=plan, top_k=top_k)

    # 3. Selección de contexto + umbral.
    if plan.is_listing:
        top = candidates[: settings.listing_max_chunks]
        answered = passes_threshold(candidates)
    else:
        top = rerank(candidates)
        answered = passes_threshold(top)

    # 3b. Post-procesado: quitar near-duplicados y recolocar los mejores en los
    # extremos ("lost in the middle").
    top = deduplicate(top, settings.dedup_threshold)
    top = reorder_lost_in_the_middle(top)

    model_used: str | None = None
    citations: list[dict] = []

    if answered:
        model_used = select_model(plan)
        max_tokens = settings.listing_max_tokens if plan.is_listing else settings.max_output_tokens
        gen = await generate_answer(
            tenant_id=tenant_id, query=query, chunks=top,
            history=history, model=model_used, max_tokens=max_tokens,
        )
        answer = gen.text or no_se_message(tenant_id)
        citations = gen.citations
        model_used = gen.model
    else:
        answer = no_se_message(tenant_id)

    return ChatResponse(
        answer=answer, answered=answered, model_used=model_used, citations=citations,
        plan={
            "standalone_query": plan.standalone_query,
            "source_types": plan.source_types,
            "season": plan.season,
            "is_factual_lookup": plan.is_factual_lookup,
            "needs_synthesis": plan.needs_synthesis,
            "is_listing": plan.is_listing,
            "notes": plan.notes,
        },
    )
