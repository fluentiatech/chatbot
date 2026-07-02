"""Interfaz única de ingesta (§4.1). Hoy desde /ingest; mañana desde pipelines.
La firma de `ingest_text` no cambia cuando llegue la automatización.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from hashlib import sha256

from ..db import repository as repo
from ..domain.enums import DECAY_BY_TYPE, RelevanceDecay, SourceType
from ..domain.metadata_schemas import validate_metadata
from .chunking import build_embedding_text, chunker
from .embeddings import embedder
from .normalize import estimate_tokens, normalize


@dataclass
class IngestResult:
    status: str            # 'ingested' | 'unchanged'
    document_id: str
    chunks: int


def _decay_for(source_type: str) -> str:
    try:
        return DECAY_BY_TYPE[SourceType(source_type)].value
    except ValueError:
        return RelevanceDecay.static.value


async def ingest_text(
    *,
    tenant_id: str,
    source_type: str,
    raw_content: str,
    title: str | None = None,
    source_url: str | None = None,
    season: str | None = None,
    event_date: date | None = None,
    metadata: dict | None = None,
) -> IngestResult:
    # 1. Normalizar (HTML→texto, espacios, unicode NFC)
    text = normalize(raw_content)

    # 2. Validar metadata contra el schema del source_type
    meta = validate_metadata(source_type, metadata or {})

    # 3. Hash de contenido → idempotencia
    content_hash = sha256(f"{tenant_id}\n{text}".encode()).hexdigest()

    # 4. Upsert del documento
    doc = await repo.upsert_document(
        tenant_id=tenant_id, source_type=source_type, raw_content=text,
        content_hash=content_hash, relevance_decay=_decay_for(source_type),
        title=title, source_url=source_url, season=season,
        event_date=event_date, metadata=meta,
    )
    if not doc.is_new and not doc.content_changed:
        return IngestResult(status="unchanged", document_id=str(doc.id), chunks=0)

    # 5. Chunkear según source_type
    chunk_texts = chunker.split(source_type, text, meta)

    # 6. Embeber en lote (cabecera de contexto solo en el texto a vectorizar)
    enriched = [
        build_embedding_text(c, tenant_id=tenant_id, source_type=source_type,
                             season=season, title=title)
        for c in chunk_texts
    ]
    vectors = await embedder.embed_documents(enriched)
    token_counts = [estimate_tokens(c) for c in chunk_texts]

    # 7. Reemplazar chunks del documento de forma transaccional
    await repo.replace_chunks(
        document_id=doc.id, tenant_id=tenant_id, source_type=source_type,
        season=season, chunk_texts=chunk_texts, vectors=vectors,
        token_counts=token_counts, embedding_model=embedder.model,
        embedding_ver=embedder.version,
    )

    return IngestResult(status="ingested", document_id=str(doc.id), chunks=len(chunk_texts))
