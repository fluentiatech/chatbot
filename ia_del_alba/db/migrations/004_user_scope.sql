-- ═══════════════════════════════════════════════════════════════
-- 004_user_scope.sql — Aislamiento de conversaciones por usuario.
--
-- Cada conversación pertenece a un usuario (user_id). Un usuario solo puede
-- listar y abrir SUS conversaciones. Sin login todavía: el user_id es un
-- identificador estable por navegador (UUID en localStorage del front, enviado
-- en la cabecera X-User-Id). Cuando exista login de socio/abonado, user_id pasa
-- a ser el identificador del socio sin cambiar el modelo.
-- ═══════════════════════════════════════════════════════════════

ALTER TABLE conversations ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE query_logs    ADD COLUMN IF NOT EXISTS user_id TEXT;

-- Listado "mis conversaciones" ordenado por reciente.
CREATE INDEX IF NOT EXISTS idx_conversations_user
    ON conversations (tenant_id, user_id, updated_at DESC);
