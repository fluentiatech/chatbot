"""Búsqueda híbrida (§5.2): vectorial + léxico fusionados con RRF, todo en Postgres.

Filtra primero (tenant, source_type, season), luego recupera. El SQL vive en
db/repository.py; aquí orquestamos embedding de la query + llamada.
"""
from __future__ import annotations

from ..config import settings
from ..db import repository as repo
from ..db.repository import RetrievedChunk
from ..ingestion.embeddings import embedder
from .planner import RetrievalPlan


async def search(*, tenant_id: str, plan: RetrievalPlan,
                 top_k: int | None = None) -> list[RetrievedChunk]:
    # HyDE: el vector denso se calcula sobre una "respuesta hipotética" (que se
    # parece a un fragmento real) en lugar de sobre la pregunta. El léxico, en
    # cambio, va sobre la pregunta literal para clavar nombres/cifras exactos.
    # NO se usa en enumeraciones: ahí el recall amplio lo da el léxico sobre el
    # nombre; una hipótesis concreta estrecharía el denso y dejaría fuera partidos.
    dense_text = plan.standalone_query
    if settings.use_hyde and plan.hypothetical_answer and not plan.is_listing:
        dense_text = f"{plan.hypothetical_answer}\n{plan.standalone_query}"
    query_embedding = await embedder.embed_query(dense_text)
    return await repo.hybrid_search(
        tenant_id=tenant_id,
        query=plan.standalone_query,        # léxico: pregunta literal
        query_embedding=query_embedding,    # denso: HyDE
        source_types=plan.source_types,     # boost, no filtro
        season=plan.season,                 # filtro duro
        embedding_ver=embedder.version,
        top_k=top_k or settings.retrieval_top_k,
        boost_amount=settings.source_type_boost,
    )
