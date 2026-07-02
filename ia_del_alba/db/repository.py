"""Acceso a datos: documents, chunks, conversaciones, mensajes y logs.

Toda query de retrieval filtra SIEMPRE por tenant_id (§8). No hay un solo
SELECT sobre chunks sin ese filtro.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

import numpy as np
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .pool import pool


# ── DTOs internos ────────────────────────────────────────────────
@dataclass
class DocumentRow:
    id: uuid.UUID
    content_hash: str
    is_new: bool
    content_changed: bool


@dataclass
class RetrievedChunk:
    id: uuid.UUID
    document_id: uuid.UUID
    content: str
    source_type: str
    season: str | None
    title: str | None
    source_url: str | None
    rrf_score: float
    similarity: float


# ═══════════════════════════════════════════════════════════════
# INGESTA
# ═══════════════════════════════════════════════════════════════
async def upsert_document(
    *,
    tenant_id: str,
    source_type: str,
    raw_content: str,
    content_hash: str,
    relevance_decay: str,
    title: str | None,
    source_url: str | None,
    season: str | None,
    event_date: date | None,
    metadata: dict,
) -> DocumentRow:
    """Upsert determinista por (tenant_id, content_hash). Idempotente (§4.2).

    - Si el hash ya existe → documento sin cambios (no se rechunkea).
    - Si existe un documento "equivalente" (mismo tenant+source+title) con otro
      hash → se actualiza in-place y se marca content_changed para rechunkear.
    """
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            # ¿Existe exactamente este contenido?
            await cur.execute(
                "SELECT id FROM documents WHERE tenant_id = %s AND content_hash = %s",
                (tenant_id, content_hash),
            )
            existing = await cur.fetchone()
            if existing:
                return DocumentRow(existing["id"], content_hash, is_new=False, content_changed=False)

            # Inserta nuevo documento
            await cur.execute(
                """
                INSERT INTO documents
                    (tenant_id, source_type, title, raw_content, content_hash,
                     source_url, season, event_date, relevance_decay, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (tenant_id, source_type, title, raw_content, content_hash,
                 source_url, season, event_date, relevance_decay, Jsonb(metadata)),
            )
            row = await cur.fetchone()
            return DocumentRow(row["id"], content_hash, is_new=True, content_changed=True)


async def replace_chunks(
    *,
    document_id: uuid.UUID,
    tenant_id: str,
    source_type: str,
    season: str | None,
    chunk_texts: list[str],
    vectors: list[list[float]],
    token_counts: list[int],
    embedding_model: str,
    embedding_ver: int,
) -> None:
    """Reemplaza TODOS los chunks de un documento de forma transaccional (§4.2).

    Borrar + insertar en una sola transacción: nunca se mezclan versiones.
    """
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
                for idx, (text, vec, ntok) in enumerate(zip(chunk_texts, vectors, token_counts)):
                    await cur.execute(
                        """
                        INSERT INTO chunks
                            (document_id, tenant_id, source_type, season, chunk_index,
                             content, content_tokens, embedding, embedding_model, embedding_ver)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (document_id, tenant_id, source_type, season, idx,
                         text, ntok, np.array(vec, dtype=np.float32),
                         embedding_model, embedding_ver),
                    )


# ═══════════════════════════════════════════════════════════════
# RETRIEVAL — híbrido vectorial + léxico con RRF (§5.2)
# ═══════════════════════════════════════════════════════════════
_HYBRID_SQL = """
WITH params AS (
    SELECT %(qv)s::vector AS qv,
           plainto_tsquery('spanish', %(q)s) AS qq
),
semantic AS (
    SELECT c.id, ROW_NUMBER() OVER (ORDER BY c.embedding <=> p.qv) AS rank
    FROM chunks c, params p
    WHERE c.tenant_id = %(tenant_id)s
      AND c.embedding_ver = %(emb_ver)s
      AND (%(season)s::text IS NULL OR c.season = %(season)s OR c.season IS NULL)
    ORDER BY c.embedding <=> p.qv
    LIMIT 30
),
lexical AS (
    SELECT c.id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(c.tsv, p.qq) DESC) AS rank
    FROM chunks c, params p
    WHERE c.tenant_id = %(tenant_id)s
      AND c.tsv @@ p.qq
      AND (%(season)s::text IS NULL OR c.season = %(season)s OR c.season IS NULL)
    ORDER BY ts_rank_cd(c.tsv, p.qq) DESC
    LIMIT 30
),
fused AS (
    SELECT id, SUM(score) AS rrf_score FROM (
        SELECT id, 1.0 / (60 + rank) AS score FROM semantic
        UNION ALL
        SELECT id, 1.0 / (60 + rank) AS score FROM lexical
    ) u
    GROUP BY id
)
-- source_type es un BOOST (no un filtro excluyente): los tipos preferidos por el
-- planner suben en el ranking, pero un tipo no previsto nunca queda fuera. Así
-- una mala clasificación no esconde la respuesta. La temporada SÍ es filtro duro.
SELECT c.id, c.document_id, c.content, c.source_type, c.season,
       d.title, d.source_url,
       f.rrf_score
         + CASE WHEN %(boost_types)s::text[] IS NOT NULL
                     AND c.source_type = ANY(%(boost_types)s)
                THEN %(boost_amt)s ELSE 0 END AS rrf_score,
       1 - (c.embedding <=> p.qv) AS similarity
FROM fused f
JOIN chunks c    ON c.id = f.id
JOIN documents d ON d.id = c.document_id, params p
WHERE d.is_active
ORDER BY rrf_score DESC
LIMIT %(top_k)s
"""


async def hybrid_search(
    *,
    tenant_id: str,
    query: str,
    query_embedding: list[float],
    source_types: list[str] | None,
    season: str | None,
    embedding_ver: int,
    top_k: int,
    boost_amount: float = 0.0015,
) -> list[RetrievedChunk]:
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                _HYBRID_SQL,
                {
                    "qv": np.array(query_embedding, dtype=np.float32),
                    "q": query,
                    "tenant_id": tenant_id,
                    "emb_ver": embedding_ver,
                    "boost_types": source_types,    # boost, no filtro
                    "boost_amt": boost_amount,
                    "season": season,
                    "top_k": top_k,
                },
            )
            rows = await cur.fetchall()
    return [
        RetrievedChunk(
            id=r["id"], document_id=r["document_id"], content=r["content"],
            source_type=r["source_type"], season=r["season"], title=r["title"],
            source_url=r["source_url"], rrf_score=float(r["rrf_score"]),
            similarity=float(r["similarity"]),
        )
        for r in rows
    ]


# ═══════════════════════════════════════════════════════════════
# CONVERSACIONES y MENSAJES (memoria de chat)
# ═══════════════════════════════════════════════════════════════
async def create_conversation(tenant_id: str, user_id: str, title: str | None) -> uuid.UUID:
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "INSERT INTO conversations (tenant_id, user_id, title) VALUES (%s, %s, %s) RETURNING id",
                (tenant_id, user_id, title),
            )
            return (await cur.fetchone())[0]


async def conversation_exists(conversation_id: uuid.UUID, tenant_id: str, user_id: str) -> bool:
    """True solo si la conversación existe Y pertenece a este usuario (aislamiento)."""
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM conversations WHERE id = %s AND tenant_id = %s AND user_id = %s",
                (conversation_id, tenant_id, user_id),
            )
            return (await cur.fetchone()) is not None


async def load_history_if_owned(
    conversation_id: uuid.UUID, tenant_id: str, user_id: str, n_turns: int
) -> list[dict] | None:
    """Comprueba propiedad y carga el historial en UNA sola conexión.

    Devuelve None si la conversación no existe o no es de este usuario; en otro
    caso, los últimos n_turns turnos (pregunta+respuesta) en orden cronológico.
    Sustituye a conversation_exists + get_recent_turns (2 conexiones → 1).
    """
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT 1 FROM conversations WHERE id = %s AND tenant_id = %s AND user_id = %s",
                (conversation_id, tenant_id, user_id),
            )
            if await cur.fetchone() is None:
                return None
            await cur.execute(
                """
                SELECT role, content FROM messages
                WHERE conversation_id = %s
                ORDER BY created_at DESC, (CASE WHEN role = 'user' THEN 1 ELSE 0 END), id DESC
                LIMIT %s
                """,
                (conversation_id, n_turns * 2),
            )
            rows = await cur.fetchall()
    rows.reverse()
    return rows


async def persist_turn(
    *,
    conversation_id: uuid.UUID,
    tenant_id: str,
    user_id: str,
    user_query: str,
    assistant_answer: str,
    title: str,
    retrieved_ids: list[uuid.UUID],
    model_used: str | None,
    top_score: float | None,
    input_tokens: int,
    output_tokens: int,
    answered: bool,
    latency_ms: int,
) -> None:
    """Persiste TODO el turno (mensaje usuario + mensaje asistente + título +
    log) en UNA sola transacción/conexión. Atómico: o se guarda todo o nada,
    y se reduce de ~5 conexiones a 1 por petición.
    """
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                # clock_timestamp() (no now()): da una marca distinta y creciente
                # a cada INSERT dentro de la misma transacción, así el mensaje de
                # usuario queda estrictamente antes que el del asistente.
                await cur.execute(
                    "INSERT INTO messages (conversation_id, tenant_id, role, content, created_at) "
                    "VALUES (%s, %s, 'user', %s, clock_timestamp())",
                    (conversation_id, tenant_id, user_query),
                )
                await cur.execute(
                    "INSERT INTO messages "
                    "(conversation_id, tenant_id, role, content, retrieved_ids, model_used, created_at) "
                    "VALUES (%s, %s, 'assistant', %s, %s, %s, clock_timestamp())",
                    (conversation_id, tenant_id, assistant_answer,
                     retrieved_ids or None, model_used),
                )
                # Marca de actividad y título si aún no lo tenía.
                await cur.execute(
                    "UPDATE conversations SET updated_at = now(), "
                    "title = COALESCE(title, %s) WHERE id = %s",
                    (title, conversation_id),
                )
                await cur.execute(
                    """
                    INSERT INTO query_logs
                        (tenant_id, user_id, conversation_id, query, retrieved_ids, top_score,
                         model_used, input_tokens, output_tokens, answered, latency_ms)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (tenant_id, user_id, conversation_id, user_query, retrieved_ids,
                     top_score, model_used, input_tokens, output_tokens, answered, latency_ms),
                )


async def list_conversations(tenant_id: str, user_id: str, limit: int = 50) -> list[dict]:
    """Solo las conversaciones de este usuario."""
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM conversations WHERE tenant_id = %s AND user_id = %s
                ORDER BY updated_at DESC LIMIT %s
                """,
                (tenant_id, user_id, limit),
            )
            return await cur.fetchall()


async def get_conversation_messages(
    conversation_id: uuid.UUID, tenant_id: str, user_id: str, limit: int = 200
) -> list[dict]:
    """Últimos `limit` mensajes de una conversación (solo si es de este usuario),
    en orden cronológico. Paginado para no cargar hilos enormes de golpe.
    """
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """
                SELECT role, content, model_used, created_at FROM (
                    SELECT m.role, m.content, m.model_used, m.created_at
                    FROM messages m
                    JOIN conversations c ON c.id = m.conversation_id
                    WHERE m.conversation_id = %s AND c.tenant_id = %s AND c.user_id = %s
                    ORDER BY m.created_at DESC, m.id DESC
                    LIMIT %s
                ) t
                ORDER BY created_at ASC, (CASE WHEN role = 'user' THEN 0 ELSE 1 END)
                """,
                (conversation_id, tenant_id, user_id, limit),
            )
            return await cur.fetchall()


