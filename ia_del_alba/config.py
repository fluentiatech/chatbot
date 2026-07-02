"""Configuración tipada por entorno (pydantic-settings).

Único punto donde se leen variables de entorno. El resto del código
importa `settings` y nunca toca os.environ directamente.
"""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# .env junto a este archivo, para que la carga no dependa del directorio de
# ejecución (un .env en el cwd, si existe, también se respeta y tiene prioridad).
_ENV_FILES = (".env", str(Path(__file__).resolve().parent / ".env"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILES, env_file_encoding="utf-8", extra="ignore")

    # Base de datos
    database_url: str = "postgresql://alba:alba@localhost:5432/ia_del_alba"

    # Gemini
    gemini_api_key: str = ""

    # Embeddings
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 1536
    embedding_version: int = 1

    # Generación
    gen_model_fast: str = "gemini-2.5-flash"
    gen_model_quality: str = "gemini-2.5-pro"
    gen_model_classifier: str = "gemini-2.5-flash-lite"
    # Interruptor de coste: si False, NUNCA se usa el modelo de calidad (Pro);
    # todo se responde con Flash (mucho más barato). El router solo sube a Pro
    # cuando hay verdadera síntesis Y esto está activado.
    enable_quality_model: bool = True

    # Negocio
    default_tenant: str = "albacete_bp"
    current_season: str = "2025-26"

    # Orígenes permitidos para CORS. "*" en dev; en prod, lista separada por comas
    # (p. ej. "https://ia.albacetebalompie.es").
    allowed_origins: str = "*"

    # Retención de query_logs (días). La maintenance suelta particiones más viejas.
    log_retention_days: int = 90

    # Máximo de mensajes que devuelve /conversations/{id} (paginación).
    conversation_messages_limit: int = 200

    # Observabilidad
    log_level: str = "INFO"
    # Alerta de gasto: avisa si en un día se superan estos tokens (in+out).
    daily_token_alert: int = 3_000_000

    # Temporadas que existen en el corpus (para validar el filtro del planner y
    # evitar que "invente" años inexistentes). Separadas por comas.
    known_seasons: str = "2026-27,2025-26,2022-23"

    # Memoria de conversación: nº de turnos (pregunta+respuesta) a reenviar
    history_turns: int = 5
    # Tope de caracteres por mensaje del historial al reinyectarlo (controla el
    # gasto de tokens: una respuesta larga no se reenvía entera en cada turno).
    history_msg_char_limit: int = 600
    # Presupuesto de tokens del CONTEXTO recuperado (estimado). Evita que una
    # consulta de enumeración con muchos chunks dispare el input.
    context_token_budget: int = 9000
    # Timeout de las llamadas a Gemini (ms): que una petición colgada no cuelgue
    # la respuesta indefinidamente.
    gemini_timeout_ms: int = 60000

    # Retrieval / generación. "Recuperar muchos, leer pocos": top_k amplio para
    # recall, y nos quedamos con rerank_top_n tras reordenar.
    retrieval_top_k: int = 20
    rerank_top_n: int = 6
    # Umbral de coseno como red MÍNIMA (la similitud coseno de este modelo no es
    # buen indicador de relevancia: preguntas válidas dan 0.4 y otras irrelevantes
    # 0.7). El verdadero "no sé" lo decide la generación con grounding, que mira si
    # el contexto responde de verdad. Por eso aquí solo descartamos casos sin nada.
    similarity_threshold: float = 0.30
    max_output_tokens: int = 400

    # HyDE: embeber una "respuesta hipotética" (no la pregunta) para el denso.
    # La genera el mismo planner, así que no añade llamadas a Gemini.
    use_hyde: bool = True
    # Deduplicación de chunks casi idénticos antes de armar el contexto
    # (Jaccard de palabras; alto para no descartar partidos distintos).
    dedup_threshold: float = 0.88
    # source_type del planner como BOOST (no filtro). Cuánto suma al score RRF
    # de los tipos preferidos (~media docena de posiciones de ranking).
    source_type_boost: float = 0.0015

    # Consultas de enumeración/agregación ("¿en qué partidos marcó X?"): recall
    # amplio, sin recorte del reranker y más tokens de salida.
    listing_top_k: int = 32
    listing_max_chunks: int = 30
    listing_max_tokens: int = 1800

    # Pool de Postgres. Se conecta a PgBouncer (transaction pooling) en prod.
    db_pool_min: int = 2
    db_pool_max: int = 20

    # Resiliencia de llamadas a Gemini (reintentos con backoff + concurrencia).
    gemini_max_concurrency: int = 8
    gemini_retry_attempts: int = 4
    gemini_retry_base_delay: float = 0.5

    # ── Redis (rate limiting distribuido entre workers/instancias) ──
    redis_url: str = "redis://localhost:6380/0"

    # ── Rate limiting (control de coste). Fuerte por diseño. ────────
    # Token-bucket por usuario+IP para ráfagas:
    rate_limit_per_minute: int = 12      # ritmo sostenido por usuario
    rate_limit_burst: int = 6            # ráfaga instantánea por usuario
    # Cupo diario por usuario (frena a un abusador concreto):
    rate_limit_per_day: int = 150
    # CORTAFUEGOS ECONÓMICO: tope GLOBAL de respuestas/día de todo el sistema.
    # Si se supera, el asistente deja de generar (devuelve 503) hasta el día
    # siguiente. Es el límite duro que evita un susto en la factura de Gemini.
    global_daily_limit: int = 10000
    # Si Redis no está disponible, ¿bloquear (fail-closed, protege coste) o
    # permitir (fail-open, prioriza disponibilidad)? Por coste: fail-closed.
    rate_limit_fail_open: bool = False


settings = Settings()

# Nombre legible por tenant (para cabeceras de chunk y prompt de grounding)
TENANT_NAMES: dict[str, str] = {
    "albacete_bp": "Albacete Balompié",
}


def tenant_name(tenant_id: str) -> str:
    return TENANT_NAMES.get(tenant_id, tenant_id)
