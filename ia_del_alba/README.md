# IA del Alba — Backend RAG (Gemini + pgvector)

Asistente del **Albacete Balompié** que responde **únicamente** a partir de una
base de datos vectorial enriquecida con información del club (historia, abonos,
resultados, horarios, dónde verlo, árbitro de la jornada, carrera de fichajes…).

Implementa la arquitectura de `RAG_BACKEND_ARCHITECTURE.md` con dos cambios:

- **Generación y embeddings con Gemini API** (en lugar de Claude/OpenAI).
- **Persistencia a nivel conversación**: cada consulta se guarda agrupada por
  chat. Conversación **nueva → sin contexto**; conversación **existente → se
  usan las últimas 5 preguntas** (con su respuesta) como contexto.

## Stack

Python 3.12 · FastAPI · PostgreSQL 16 + pgvector · `google-genai` · `psycopg` (async).

| Función | Modelo Gemini |
|---|---|
| Embeddings | `gemini-embedding-001` (1536 dim, normalizado L2) |
| Clasificador / rerank | `gemini-2.5-flash-lite` |
| Generación (lookup) | `gemini-2.5-flash` |
| Generación (síntesis) | `gemini-2.5-pro` |

## Puesta en marcha

```bash
# 1. Dependencias
pip install -r ia_del_alba/requirements.txt

# 2. Postgres con pgvector (ejemplo con Docker)
docker run -d --name alba-pg -e POSTGRES_USER=alba -e POSTGRES_PASSWORD=alba \
  -e POSTGRES_DB=ia_del_alba -p 5432:5432 pgvector/pgvector:pg16

# 3. Config: copia y rellena GEMINI_API_KEY
cp ia_del_alba/.env.example ia_del_alba/.env

# 4. Migraciones (crea tablas e índices)
python -m ia_del_alba.scripts.migrate

# 5. Corpus de ejemplo (consume embeddings de Gemini)
python -m ia_del_alba.scripts.seed

# 6. Arrancar la API
uvicorn ia_del_alba.api.app:app --reload
# docs interactivas en http://localhost:8000/docs
```

> El `.env` se busca en el directorio desde el que ejecutas. Lánzalo desde la
> carpeta que contiene `ia_del_alba/` o exporta las variables en el entorno.

## Endpoints

### `POST /ingest` — añadir conocimiento (interfaz única de ingesta)
```bash
curl -X POST localhost:8000/ingest -H 'Content-Type: application/json' -d '{
  "source_type": "normativa",
  "title": "Abonos 2025-26",
  "season": "2025-26",
  "raw_content": "El abono de Tribuna cuesta 320 euros..."
}'
```

### `POST /chat` — preguntar
```bash
# Primera pregunta: sin conversation_id → conversación nueva, sin contexto
curl -X POST localhost:8000/chat -H 'Content-Type: application/json' -d '{
  "query": "¿Cuánto cuesta el abono de Tribuna?"
}'
# → devuelve conversation_id

# Siguiente pregunta en el MISMO chat: se reenvían las últimas 5 preguntas
curl -X POST localhost:8000/chat -H 'Content-Type: application/json' -d '{
  "query": "¿y el de Fondo?",
  "conversation_id": "<el-id-devuelto>"
}'
```

Respuesta:
```json
{
  "conversation_id": "…",
  "answer": "El abono de Tribuna cuesta 320 € para la temporada 2025-26 [1].",
  "answered": true,
  "is_new_conversation": false,
  "model_used": "gemini-2.5-flash",
  "citations": [{"n": 1, "chunk_id": "…", "source_type": "normativa", "...": "..."}],
  "plan": {"standalone_query": "...", "source_types": ["normativa"], "...": "..."}
}
```

### `GET /conversations` y `GET /conversations/{id}` — historial guardado.
### `GET /health` — vida + conexión a BD.

## Cómo funciona una consulta (flujo)

```
/chat
  → memoria      (chat_service: nuevo → vacío | antiguo → últimas 5 preguntas)
  → planner      (gemini-flash-lite: filtros + reescritura del follow-up)
  → search       (híbrido vectorial+léxico, RRF, todo en Postgres)
  → rerank       (gemini-flash-lite, top 4) + umbral de "no sé"
  → generate     (flash/pro, GROUNDED en el contexto, cita [n]) | declina
  → persiste     (messages: user+assistant) + query_logs (observabilidad)
```

## Estructura

```
ia_del_alba/
├── api/            # FastAPI: rutas /chat /ingest /conversations /health
├── ingestion/      # ingest_text() · normalize · chunking · embeddings (Gemini)
├── retrieval/      # planner · search (RRF) · rerank + umbral
├── generation/     # router de modelo · prompt grounding · generate (Gemini)
├── domain/         # SourceType enum · schemas de metadata
├── db/             # pool · repository · migrations/*.sql
├── scripts/        # migrate · seed
├── eval/           # golden.jsonl
├── chat_service.py # orquestación end-to-end
└── config.py       # settings (pydantic-settings)
```

## Decisiones (heredadas de la arquitectura)

- **Multi-tenant desde la línea 1**: todo lleva `tenant_id` (cabecera
  `X-Tenant-Id`, por defecto `albacete_bp`). RLS opcional en `003_rls_optional.sql`.
- **El retrieval es código, no lenguaje natural**: el modelo solo redacta sobre
  el contexto recuperado. Elimina la mayor fuente de alucinación.
- **Idempotencia**: reingestar el mismo texto no duplica (`content_hash`).
- **Embeddings versionados**: `embedding_model` + `embedding_ver` por chunk;
  migrar de modelo es un cambio controlado (§7), no un reindexado a ciegas.
- **Umbral de "no sé"**: si la mejor similitud no supera `SIMILARITY_THRESHOLD`,
  el bot declina en vez de inventar.

## Notas sobre Gemini

- `gemini-embedding-001` con `output_dimensionality=1536` **no** viene
  normalizado → se normaliza L2 en código (el índice HNSW usa cosine). Si
  cambias la dimensión, ajusta `EMBEDDING_DIM`, el `vector(N)` de la migración y
  sube `EMBEDDING_VERSION`.
- El *prompt caching* explícito de Claude no aplica igual; Gemini ofrece *context
  caching* si el corpus estático crece. De momento el coste lo domina la
  generación, controlada por el router Flash/Pro y el tope `MAX_OUTPUT_TOKENS`.

## Producción y escalado

**Stack** (`docker-compose.yml` en la raíz): Postgres (pgvector) ← **PgBouncer**
(transaction pooling) ← app, más **Redis** (rate limiting distribuido).

```bash
docker compose up -d
python -m ia_del_alba.scripts.migrate
# varios procesos: Redis hace global el rate limit y PgBouncer multiplexa los pools
uvicorn ia_del_alba.api.app:app --host 0.0.0.0 --port 8000 --workers 4
```

- **Multi-worker (#7)**: `--workers N`. Cada worker tiene su pool, pero PgBouncer
  los multiplexa sobre pocas conexiones reales y Redis mantiene un rate limit
  coherente entre todos. (En Windows-dev se usa 1 worker; el multi-worker es para
  Linux/producción.)
- **Control de coste**: rate limiting fuerte en Redis — token-bucket por
  usuario+IP, cupo diario por usuario y **tope GLOBAL diario** (`GLOBAL_DAILY_LIMIT`)
  como cortafuegos económico (503 al superarlo). `RATE_LIMIT_FAIL_OPEN=false`.
- **Retención de logs (#6)**: `query_logs` particionada por mes. Programa a diario
  `python -m ia_del_alba.scripts.maintenance` (crea particiones por adelantado y
  suelta las más viejas que `LOG_RETENTION_DAYS`).
- **Recall a escala (#9)**: `hnsw.ef_search=100` fijado a nivel de BD
  (`006_tuning.sql`). Si el corpus supera ~500k chunks, particionar `chunks` por
  `tenant_id` (§13).
- **CORS (#14)**: en prod, fija `ALLOWED_ORIGINS` (lista separada por comas) en vez
  de `*`.
- **Front (#13)**: para alto tráfico, servir `web/` desde un CDN/nginx en vez del
  proceso de la app (que se quede solo con la API).
- **Context caching de Gemini (#12)**: hoy NO se usa porque el prefijo estático
  (instrucciones de sistema) es pequeño; el coste lo domina la generación. Tendría
  ROI si se metiera un gran contexto estático del tenant en el prompt.
```
