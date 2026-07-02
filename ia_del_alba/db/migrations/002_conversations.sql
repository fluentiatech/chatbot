-- ═══════════════════════════════════════════════════════════════
-- 002_conversations.sql — Persistencia a nivel conversación.
--
-- Requisito de producto: se guardan TODAS las consultas agrupadas por chat.
-- Conversación nueva  → sin contexto.
-- Conversación antigua → se usan las últimas N preguntas (con su respuesta)
--                        como historial para responder (§6.4).
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS conversations (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   TEXT NOT NULL,
    title       TEXT,                                  -- se autocompleta con la 1ª pregunta
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_conversations_tenant ON conversations (tenant_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content         TEXT NOT NULL,
    retrieved_ids   UUID[],            -- en mensajes de assistant: chunks usados
    model_used      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages (conversation_id, created_at);

-- FK blanda de query_logs → conversations (no la forzamos para no acoplar el log)
