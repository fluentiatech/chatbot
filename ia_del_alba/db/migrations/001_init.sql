-- ═══════════════════════════════════════════════════════════════
-- 001_init.sql — Modelo de datos del núcleo RAG (§2 de la arquitectura)
-- documents · chunks · query_logs
-- Embeddings: gemini-embedding-001 a 1536 dimensiones.
-- ═══════════════════════════════════════════════════════════════

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;        -- fuzzy match para nombres propios
CREATE EXTENSION IF NOT EXISTS "pgcrypto";     -- gen_random_uuid()

-- ─────────────────────────────────────────────────────────────
-- DOCUMENTS: unidad lógica de conocimiento
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS documents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       TEXT NOT NULL,                  -- 'albacete_bp' (multi-tenant)
    source_type     TEXT NOT NULL,                  -- taxonomía §2.3
    title           TEXT,
    raw_content     TEXT NOT NULL,                  -- texto normalizado completo
    content_hash    TEXT NOT NULL,                  -- sha256(tenant_id + raw_content)
    source_url      TEXT,
    season          TEXT,                           -- '2025-26' | NULL si evergreen
    event_date      DATE,                           -- fecha del hecho, no de la ingesta
    relevance_decay TEXT NOT NULL DEFAULT 'static', -- static | seasonal | volatile
    lang            TEXT NOT NULL DEFAULT 'es',
    metadata        JSONB NOT NULL DEFAULT '{}',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,  -- soft delete
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (tenant_id, content_hash)                -- idempotencia (§4.2)
);

CREATE INDEX IF NOT EXISTS idx_documents_tenant_type   ON documents (tenant_id, source_type) WHERE is_active;
CREATE INDEX IF NOT EXISTS idx_documents_tenant_season ON documents (tenant_id, season)      WHERE is_active;
CREATE INDEX IF NOT EXISTS idx_documents_metadata      ON documents USING gin (metadata);

-- ─────────────────────────────────────────────────────────────
-- CHUNKS: fragmentos recuperables + embedding
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS chunks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,                  -- desnormalizado para filtrar sin join
    source_type     TEXT NOT NULL,
    season          TEXT,
    chunk_index     INT NOT NULL,
    content         TEXT NOT NULL,
    content_tokens  INT,

    embedding       vector(1536),                   -- gemini-embedding-001 (output_dimensionality=1536)
    embedding_model TEXT NOT NULL,                   -- 'gemini-embedding-001'
    embedding_ver   SMALLINT NOT NULL,               -- incrementa al migrar (§7)

    tsv             tsvector GENERATED ALWAYS AS (to_tsvector('spanish', content)) STORED,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (document_id, chunk_index)
);

-- Índice vectorial HNSW (cosine). gemini-embedding se normaliza L2 en código.
CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_chunks_tenant_type   ON chunks (tenant_id, source_type);
CREATE INDEX IF NOT EXISTS idx_chunks_tenant_season ON chunks (tenant_id, season);
CREATE INDEX IF NOT EXISTS idx_chunks_emb_ver       ON chunks (embedding_model, embedding_ver);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv           ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS idx_chunks_trgm          ON chunks USING gin (content gin_trgm_ops);

-- ─────────────────────────────────────────────────────────────
-- QUERY_LOGS: observabilidad de cada respuesta (§9.1)
-- ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS query_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       TEXT NOT NULL,
    conversation_id UUID,
    query           TEXT NOT NULL,
    retrieved_ids   UUID[],
    top_score       REAL,
    model_used      TEXT,
    input_tokens    INT,
    output_tokens   INT,
    answered        BOOLEAN,          -- false si cayó por debajo del umbral "no sé"
    latency_ms      INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_query_logs_tenant_time ON query_logs (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_query_logs_conv        ON query_logs (conversation_id);
