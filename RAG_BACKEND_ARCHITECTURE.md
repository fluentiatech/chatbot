# IA del Alba — Arquitectura del backend RAG

> Especificación técnica del núcleo de recuperación y generación.
> **Fase actual:** modelo de datos + indexación en pgvector con ingesta manual de textos.
> **Fuera de alcance (fase siguiente):** pipelines de ingesta automática (scraping, APIs, jobs post-partido).
> **Stack base:** Python 3.12 · FastAPI · PostgreSQL 16 + pgvector · Claude API · Hetzner VPS.

---

## 0. Principios de diseño (las decisiones que no se renegocian)

Estos principios son el motivo de cada decisión que viene después. Si una funcionalidad futura los contradice, se replantea la funcionalidad, no el principio.

1. **Multi-tenant desde la línea 1.** Todo lleva `tenant_id` aunque hoy solo exista el Albacete. Añadir el segundo club (fútbol sala, otro LaLiga) debe ser inyectar datos con otro `tenant_id`, nunca tocar código.
2. **El retrieval es código, no lenguaje natural.** El modelo nunca "decide si busca". Recibe contexto ya recuperado y se limita a redactar sobre él. Esto elimina la mayor fuente de alucinación.
3. **Separación estricta de capas.** Ingesta → Almacenamiento/Indexación → Retrieval → Generación. Cada capa expone una interfaz y desconoce la implementación de las demás.
4. **Idempotencia en la ingesta.** Reingestar el mismo texto no crea duplicados ni rompe nada. Toda escritura es un `upsert` determinista basado en hash de contenido.
5. **Embeddings versionados.** Cambiar de modelo de embeddings es una migración controlada, no un "reindexar todo a ciegas". Cada vector sabe con qué modelo y versión se generó.
6. **Metadatos ricos e inmutables en el origen.** Lo que no se guarda en la ingesta no se recupera después sin reindexar. Es más barato sobre-anotar hoy que reprocesar mañana.
7. **Observabilidad obligatoria.** Cada respuesta registra qué chunks se recuperaron y con qué score. Sin esto no se puede depurar ni evaluar la calidad.

---

## 1. Arquitectura en capas

```
┌─────────────────────────────────────────────────────────────┐
│  API (FastAPI)                                                │
│  POST /chat   ·   POST /ingest   ·   GET /health              │
└───────────────┬───────────────────────────┬──────────────────┘
                │                            │
        ┌───────▼────────┐          ┌────────▼─────────┐
        │  GENERACIÓN     │          │  INGESTA          │
        │  - routing      │          │  - normalización  │
        │  - prompt+cache │          │  - chunking       │
        │  - grounding    │          │  - embedding      │
        │  - citas        │          │  - upsert         │
        └───────┬────────┘          └────────┬─────────┘
                │                            │
        ┌───────▼────────┐                   │
        │  RETRIEVAL      │                   │
        │  - filtrado     │                   │
        │  - híbrido      │                   │
        │  - reranking    │                   │
        └───────┬────────┘                   │
                │                            │
        ┌───────▼────────────────────────────▼─────────┐
        │  ALMACENAMIENTO — PostgreSQL + pgvector        │
        │  documents · chunks · embeddings · query_logs  │
        └────────────────────────────────────────────────┘
```

Punto clave de la fase actual: el bloque **INGESTA** existe solo como una función e interfaz limpias (`/ingest` + `ingest_text()`). No hay scrapers ni cron. Tú pasas texto, el sistema lo normaliza, chunkea, embebe y persiste. Cuando llegue la automatización, los pipelines serán *productores* que llaman a esa misma función. La interfaz no cambia.

---

## 2. Modelo de datos

### 2.1 Por qué `documents` y `chunks` separados

El error clásico es una sola tabla `documents` con su embedding. Falla en cuanto un texto largo (una crónica, el reglamento de abonos) necesita partirse en varios chunks que comparten metadatos. Separamos:

- **`documents`** — la unidad lógica de conocimiento (una noticia, una ficha de jugador, un artículo del reglamento). Lleva los metadatos "de negocio".
- **`chunks`** — los fragmentos recuperables de un documento, cada uno con su embedding. Lleva los metadatos "de recuperación".

Así, rechunkear un documento (cambiar la estrategia de troceado) no toca sus metadatos, y borrar un documento borra sus chunks en cascada.

### 2.2 Esquema

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;        -- fuzzy match para nombres propios

-- ─────────────────────────────────────────────────────────────
-- DOCUMENTS: unidad lógica de conocimiento
-- ─────────────────────────────────────────────────────────────
CREATE TABLE documents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       TEXT NOT NULL,                  -- 'albacete_bp' (multi-tenant)
    source_type     TEXT NOT NULL,                  -- ver taxonomía §2.3
    title           TEXT,
    raw_content     TEXT NOT NULL,                  -- texto normalizado completo
    content_hash    TEXT NOT NULL,                  -- sha256(tenant_id + raw_content)
    source_url      TEXT,
    season          TEXT,                           -- '2025-26' | NULL si evergreen
    event_date      DATE,                           -- fecha del hecho, no de la ingesta
    relevance_decay TEXT NOT NULL DEFAULT 'static', -- static | seasonal | volatile
    lang            TEXT NOT NULL DEFAULT 'es',
    metadata        JSONB NOT NULL DEFAULT '{}',    -- campos libres por source_type
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,  -- soft delete
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (tenant_id, content_hash)                -- idempotencia (§4.2)
);

CREATE INDEX idx_documents_tenant_type ON documents (tenant_id, source_type) WHERE is_active;
CREATE INDEX idx_documents_tenant_season ON documents (tenant_id, season) WHERE is_active;
CREATE INDEX idx_documents_metadata ON documents USING gin (metadata);

-- ─────────────────────────────────────────────────────────────
-- CHUNKS: fragmentos recuperables + embedding
-- ─────────────────────────────────────────────────────────────
CREATE TABLE chunks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,                  -- desnormalizado para filtrar sin join
    source_type     TEXT NOT NULL,                  -- idem
    season          TEXT,                            -- idem
    chunk_index     INT NOT NULL,                    -- orden dentro del documento
    content         TEXT NOT NULL,                   -- el texto del chunk
    content_tokens  INT,                             -- tamaño en tokens (control de coste)

    embedding       vector(1536),                    -- text-embedding-3-small
    embedding_model TEXT NOT NULL,                    -- 'text-embedding-3-small'
    embedding_ver   SMALLINT NOT NULL,               -- 2  (incrementa al migrar)

    -- búsqueda léxica en español para el modo híbrido (§5)
    tsv             tsvector GENERATED ALWAYS AS (to_tsvector('spanish', content)) STORED,

    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (document_id, chunk_index)
);

-- Índice vectorial HNSW (mejor latencia/recall que IVFFlat a tu escala)
CREATE INDEX idx_chunks_embedding ON chunks
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Índices de filtrado: el WHERE se aplica ANTES del recorrido HNSW
CREATE INDEX idx_chunks_tenant_type ON chunks (tenant_id, source_type);
CREATE INDEX idx_chunks_tenant_season ON chunks (tenant_id, season);
CREATE INDEX idx_chunks_emb_ver ON chunks (embedding_model, embedding_ver);

-- Índice léxico para el híbrido
CREATE INDEX idx_chunks_tsv ON chunks USING gin (tsv);
CREATE INDEX idx_chunks_trgm ON chunks USING gin (content gin_trgm_ops);
```

**Decisiones a destacar:**

- `content_hash` con `UNIQUE (tenant_id, content_hash)` es lo que hace la ingesta idempotente: el mismo texto del mismo club nunca se duplica.
- `tenant_id`, `source_type` y `season` se **desnormalizan** en `chunks` para poder filtrar en el query vectorial sin un JOIN a `documents`. A escala vectorial, ese JOIN es caro; el coste de desnormalizar es trivial.
- `relevance_decay` con tres niveles (`static`/`seasonal`/`volatile`) es la base de la futura gestión de caducidad sin reindexar todo.
- `tsv` es una **columna generada** (`GENERATED ALWAYS AS ... STORED`): Postgres la mantiene sola, da igual cómo entren los datos. Cero código de mantenimiento.
- `embedding_model` + `embedding_ver` en cada chunk: sin esto, migrar de modelo de embeddings es imposible de hacer con seguridad.

### 2.3 Taxonomía de `source_type`

Cerrada y versionada (vive en código como `Enum`, no como strings sueltos). Esto gobierna el chunking (§3) y el filtrado (§5).

| `source_type` | Naturaleza | `relevance_decay` | Ejemplo |
|---|---|---|---|
| `historia`    | Evergreen | `static`   | Fundación, hitos, palmarés |
| `estadio`     | Evergreen | `static`   | Carlos Belmonte, aforo, accesos |
| `normativa`   | Evergreen | `static`   | Reglamento de abonos, tienda, condiciones |
| `faq`         | Evergreen | `static`   | "¿Cómo llego al estadio?" |
| `jugador`     | Por temporada | `seasonal` | Ficha, dorsal, posición |
| `plantilla`   | Por temporada | `seasonal` | Composición actual |
| `clasificacion` | Volátil | `volatile` | Posición, puntos |
| `partido`     | Volátil (acumulativo) | `volatile` | Crónica, resultado |
| `noticia`     | Volátil (archivable) | `volatile` | Comunicados, actualidad |

### 2.4 Esquema flexible por tipo (`metadata` JSONB)

Cada `source_type` define su contrato de metadatos en Pydantic. El JSONB guarda lo específico sin migrar la tabla cada vez que añadas un campo.

```python
# domain/metadata_schemas.py
from pydantic import BaseModel

class JugadorMeta(BaseModel):
    nombre: str
    dorsal: int | None = None
    posicion: str | None = None
    nacionalidad: str | None = None

class PartidoMeta(BaseModel):
    competicion: str          # 'LaLiga Hypermotion' | 'Copa del Rey'
    jornada: int | None = None
    rival: str
    resultado: str            # '3-2'
    local: bool

# Mapa source_type → schema. Validar en la ingesta antes de persistir.
METADATA_SCHEMAS = {
    "jugador": JugadorMeta,
    "partido": PartidoMeta,
    # ...
}
```

Regla: lo que necesites **filtrar o mostrar de forma estructurada** va a columnas (`season`, `event_date`). Lo que es descriptivo y variable va a `metadata`. Si un campo del JSONB empieza a usarse en muchos `WHERE`, se promociona a columna en una migración.

---

## 3. Estrategia de chunking

Chunking de tamaño fijo es el error nº 1. La información del club es heterogénea, así que el chunking se despacha por `source_type`. La interfaz es un único `Chunker` con estrategias registradas.

```python
# ingestion/chunking.py
from typing import Protocol

class ChunkStrategy(Protocol):
    def split(self, text: str, meta: dict) -> list[str]: ...

class Chunker:
    def __init__(self):
        self._strategies: dict[str, ChunkStrategy] = {}

    def register(self, source_type: str, strategy: ChunkStrategy):
        self._strategies[source_type] = strategy

    def split(self, source_type: str, text: str, meta: dict) -> list[str]:
        strategy = self._strategies.get(source_type, self._strategies["__default__"])
        return strategy.split(text, meta)
```

| `source_type` | Estrategia | Tamaño objetivo | Overlap |
|---|---|---|---|
| `faq`         | 1 chunk por par pregunta-respuesta (atómico) | variable | 0 |
| `jugador`     | 1 chunk por jugador (entidad completa) | variable | 0 |
| `normativa`   | 1 chunk por artículo/sección | variable | 0 |
| `historia`    | Semántico por época/hito | 200-400 tok | contextual |
| `partido`     | Semántico por párrafo | 200-350 tok | contextual |
| `noticia`     | Semántico por párrafo | 200-400 tok | contextual |

**Regla de oro:** un chunk debe responder una pregunta **por sí solo**, sin depender del chunk anterior. Si no puede, está mal troceado.

**Overlap contextual, no de tokens.** En textos narrativos, el primer renglón de cada chunk repite la última frase del anterior, para no perder el hilo en el corte. En unidades atómicas (FAQ, ficha, artículo): overlap cero.

**Enriquecimiento del chunk antes de embeber.** Prepende una cabecera de contexto al texto que se va a vectorizar (no al que se muestra). Mejora mucho la recuperación:

```
[Albacete Balompié · partido · 2025-26 · vs Mirandés · J4]
El Albacete cayó 1-4 ante el Mirandés en el Carlos Belmonte...
```

Así un chunk de crónica responde bien a "¿qué pasó contra el Mirandés?" aunque el cuerpo no repita "Mirandés" en cada frase.

---

## 4. Ingesta (fase actual: manual)

### 4.1 Interfaz única

Todo entra por aquí, hoy desde un endpoint manual y mañana desde pipelines. La firma no cambiará.

```python
# ingestion/service.py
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

    # 4. Upsert del documento (ver §4.2)
    doc, is_new = await upsert_document(
        tenant_id=tenant_id, source_type=source_type, raw_content=text,
        content_hash=content_hash, title=title, source_url=source_url,
        season=season, event_date=event_date, metadata=meta,
    )
    if not is_new and not doc.content_changed:
        return IngestResult(status="unchanged", document_id=doc.id, chunks=0)

    # 5. Chunkear según source_type
    chunk_texts = chunker.split(source_type, text, meta)

    # 6. Embeber en lote (1 sola llamada para todos los chunks)
    enriched = [build_embedding_text(c, doc) for c in chunk_texts]
    vectors = await embedder.embed_batch(enriched)

    # 7. Reemplazar chunks del documento de forma transaccional
    await replace_chunks(doc.id, chunk_texts, vectors, embedder.model, embedder.version)

    return IngestResult(status="ingested", document_id=doc.id, chunks=len(chunk_texts))
```

### 4.2 Idempotencia y actualización

- **Mismo texto, misma ingesta** → `content_hash` colisiona, no se hace nada (`status="unchanged"`). Puedes reintentar sin miedo.
- **Texto modificado** → cambia el hash; se actualiza el documento y se **reemplazan** todos sus chunks en una transacción (borrar + insertar), nunca se mezclan versiones viejas y nuevas.
- **Borrado** → soft delete (`is_active = false`). Los chunks se purgan o se excluyen del retrieval. Nunca un `DELETE` físico en caliente.

### 4.3 Embeddings

```python
# ingestion/embeddings.py
class Embedder:
    model = "text-embedding-3-small"   # 1536 dim · multilingüe · barato
    version = 2

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        # normalizar L2 si el índice usa cosine; lote de hasta 2048 inputs
        ...
```

**Elección de modelo de embeddings:**

- **Recomendado:** `text-embedding-3-small` (OpenAI). 1536 dim, coste ínfimo (~0,02 $/MTok), buen rendimiento en español. Para tu volumen, indexar todo el corpus del Alba cuesta céntimos.
- **Alternativa de soberanía/coste cero marginal:** `bge-m3` self-hosted en el Hetzner (1024 dim, fuertemente multilingüe, excelente en español). Cero coste por token, a cambio de mantener un servicio de inferencia. Buena opción cuando el corpus crezca mucho.
- **No mezcles modelos en el mismo índice.** La dimensión y el espacio vectorial deben ser homogéneos. Cambiar de modelo = migración versionada (§7).

> El coste de embeddings en consultas y en ingesta es despreciable frente al de generación (§6). No optimices aquí; optimiza en la generación.

---

## 5. Retrieval

### 5.1 Filtrado primero, siempre

Nunca busques en todo el corpus si la pregunta acota. El filtro reduce el espacio de búsqueda, sube la precisión y baja el coste del reranking.

```python
def plan_retrieval(query: str) -> RetrievalPlan:
    # clasificador ligero (Haiku) que devuelve filtros estructurados
    # "¿cómo van en la liga?"  → source_type=[clasificacion,partido], season=actual
    # "¿quién fundó el club?"  → source_type=[historia]
    # "¿cuánto cuesta el abono?" → source_type=[normativa,faq]
    ...
```

### 5.2 Híbrido: vectorial + léxico con RRF

Solo-semántico falla en preguntas factuales/numéricas y con nombres propios ("¿cuántos goles lleva Agus Medina?"). Combinamos búsqueda vectorial y léxica (full-text en español, ya indexada en `tsv`) y fusionamos con **Reciprocal Rank Fusion**, que no necesita normalizar scores entre sistemas distintos.

```sql
-- Recupera top-k por cada vía y fusiona con RRF (k=60)
WITH params AS (
    SELECT %(query_embedding)s::vector AS qv,
           plainto_tsquery('spanish', %(query)s) AS qq
),
semantic AS (
    SELECT c.id,
           ROW_NUMBER() OVER (ORDER BY c.embedding <=> p.qv) AS rank
    FROM chunks c, params p
    WHERE c.tenant_id = %(tenant_id)s
      AND (%(source_types)s IS NULL OR c.source_type = ANY(%(source_types)s))
      AND (%(season)s IS NULL OR c.season = %(season)s)
    ORDER BY c.embedding <=> p.qv
    LIMIT 20
),
lexical AS (
    SELECT c.id,
           ROW_NUMBER() OVER (ORDER BY ts_rank_cd(c.tsv, p.qq) DESC) AS rank
    FROM chunks c, params p
    WHERE c.tenant_id = %(tenant_id)s
      AND c.tsv @@ p.qq
      AND (%(source_types)s IS NULL OR c.source_type = ANY(%(source_types)s))
    ORDER BY ts_rank_cd(c.tsv, p.qq) DESC
    LIMIT 20
)
SELECT id, SUM(score) AS rrf_score FROM (
    SELECT id, 1.0 / (60 + rank) AS score FROM semantic
    UNION ALL
    SELECT id, 1.0 / (60 + rank) AS score FROM lexical
) fused
GROUP BY id
ORDER BY rrf_score DESC
LIMIT 12;
```

Ventaja: **todo en Postgres**, sin Elasticsearch ni infraestructura extra. Un servicio menos que mantener.

### 5.3 Reranking

La mejora con más ROI por token. Coge los ~12 candidatos del híbrido y un reranker devuelve los 3-4 realmente relevantes que van al prompt.

- **Opción gestionada:** Cohere Rerank / Voyage rerank (llamada API, barata).
- **Opción self-hosted:** un cross-encoder ligero (`bge-reranker-v2-m3`) en el VPS.

Sin reranker, el LLM recibe chunks vagamente relevantes y **rellena huecos alucinando**. Con reranker, recibe contexto denso y se limita a redactar.

### 5.4 Umbral de "no sé"

Si tras el reranking el mejor score no supera un umbral, el sistema **no genera respuesta de conocimiento general**: responde "no tengo esa información" u ofrece derivar. Esto es lo que mantiene la confianza del club: mejor un "no lo sé" que un dato inventado sobre su propia entidad.

---

## 6. Generación

### 6.1 Routing de modelos (la mayor palanca de coste)

```python
def select_model(plan: RetrievalPlan, query: str) -> str:
    if plan.is_factual_lookup:        # dato puntual, FAQ → barato
        return "claude-haiku-4-5"
    if plan.needs_synthesis:          # comparar, resumir, narrar → calidad
        return "claude-sonnet-4-6"
    return "claude-haiku-4-5"         # por defecto, Haiku
```

El 80-90% de las consultas de un bot de aficionado son lookups que Haiku resuelve perfectamente. Sonnet solo para síntesis o narrativa. El diferencial de coste entre tiers es de varias veces; este router es tu mayor ahorro.

### 6.2 Prompt caching

Estructura el prompt en bloques cacheables: instrucciones de sistema y base de conocimiento estática del tenant marcadas con `cache_control`. El contexto recuperado por consulta va fuera de la caché. Las lecturas de caché cuestan el 10% del input → ahorro enorme en un patrón RAG con sistema fijo.

```python
system = [
    {"type": "text", "text": SYSTEM_INSTRUCTIONS, "cache_control": {"type": "ephemeral"}},
    {"type": "text", "text": tenant_static_context, "cache_control": {"type": "ephemeral"}},
]
```

### 6.3 Prompt de grounding (anti-alucinación)

```
Eres el asistente oficial del {club}. Responde ÚNICAMENTE con la información
del CONTEXTO. Si el contexto no contiene la respuesta, dilo claramente y no
inventes. Cita la fuente entre corchetes [n] cuando uses un dato concreto.

CONTEXTO:
{chunks_recuperados_con_indice}

PREGUNTA: {query}
```

- **Tope de salida:** `max_tokens` ~250-350. La salida cuesta 5x el input; no dejes que se enrolle.
- **Citas:** cada chunk entra numerado; la respuesta referencia `[n]`. Permite trazabilidad y auditar alucinaciones.

### 6.4 Sesión y memoria de conversación

- Ventana de historial **acotada** (últimos N turnos, p. ej. 6), nunca reenviar la conversación entera (es lo que dispara el gasto en los agentes).
- Si la conversación es larga, resumir los turnos antiguos en 1-2 frases con Haiku y reenviar el resumen, no el bruto.
- El estado de sesión vive en Redis o en una tabla `sessions` con TTL; nada de estado en memoria del proceso (no escala horizontalmente).

---

## 7. Migración de versión de embeddings

Cuando cambies de modelo (p. ej. de `text-embedding-3-small` v2 a otro), el `embedding_ver` lo hace seguro y sin downtime:

1. Subes `Embedder.version` a 3 en config, pero **no** borras nada.
2. Un job re-embebe en segundo plano los chunks con `embedding_ver < 3`, escribiendo en una **columna/tabla paralela** o marcándolos.
3. El retrieval sigue usando v2 hasta que el 100% esté migrado.
4. Conmutas la lectura a v3 con un flag de config.
5. Limpias los vectores v2.

Sin `embedding_ver`, esto es imposible de hacer sin parar el servicio o corromper el índice mezclando espacios vectoriales.

---

## 8. Aislamiento multi-tenant

- `tenant_id` obligatorio en **toda** query de retrieval. Un test de regresión debe fallar si aparece un `SELECT` sobre `chunks` sin filtro de `tenant_id`.
- Para endurecer, **Row-Level Security** de Postgres:

```sql
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON chunks
    USING (tenant_id = current_setting('app.tenant_id', true));
```

Estableces `SET app.tenant_id = '...'` al inicio de cada request. Así, aunque una query olvide el `WHERE`, la base de datos impide cruzar datos entre clubes. Defensa en profundidad.

---

## 9. Observabilidad y evaluación

### 9.1 Log de cada respuesta

```sql
CREATE TABLE query_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       TEXT NOT NULL,
    session_id      TEXT,
    query           TEXT NOT NULL,
    retrieved_ids   UUID[],            -- qué chunks se recuperaron
    top_score       REAL,              -- score del mejor chunk
    model_used      TEXT,
    input_tokens    INT,
    output_tokens   INT,
    answered        BOOLEAN,           -- false si cayó por debajo del umbral
    latency_ms      INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

Con esto depuras ("¿por qué respondió mal?" → miras qué chunks recuperó), controlas coste (tokens por consulta) y detectas abuso (volumen por sesión/IP).

### 9.2 Conjunto de evaluación ("golden set")

Mantén un fichero `eval/golden.jsonl` con preguntas reales y la respuesta/chunks esperados. En cada cambio de chunking, modelo o retrieval, corres la evaluación y mides:

- **Recall@k** — ¿está el chunk correcto entre los k recuperados?
- **Tasa de "no sé" correcta** — ¿declina cuando debe?
- **Groundedness** — ¿la respuesta sale del contexto y no de conocimiento general?

Sin golden set, cada "mejora" es a ciegas y puedes degradar sin enterarte.

---

## 10. Controles de coste y abuso

- **Rate limiting** por sesión/IP/usuario (token bucket en Redis). Un bot público lo atacan bots; el uso normal no dispara la factura, el spam sí.
- **Barrera de acceso** ligera: idealmente login con cuenta de socio/abonado; si no, al menos cabecera de origen + límite agresivo para anónimos.
- **Tope de longitud** de input del usuario y de historial.
- **Cap de salida** del modelo (§6.3).
- **Alerta de gasto** diaria sobre `query_logs` (suma de tokens) que te avise si un día se sale de lo normal.

---

## 11. Estructura del proyecto

```
ia_del_alba/
├── api/
│   ├── routes/         # /chat, /ingest, /health
│   └── deps.py         # tenant context, auth, rate limit
├── ingestion/
│   ├── service.py      # ingest_text()  ← interfaz única
│   ├── normalize.py
│   ├── chunking.py     # Chunker + estrategias por source_type
│   └── embeddings.py
├── retrieval/
│   ├── planner.py      # clasificador → filtros
│   ├── search.py       # híbrido RRF
│   └── rerank.py
├── generation/
│   ├── router.py       # selección de modelo
│   ├── prompt.py       # plantillas + cache_control
│   └── generate.py
├── domain/
│   ├── enums.py        # SourceType, RelevanceDecay
│   └── metadata_schemas.py
├── db/
│   ├── migrations/     # SQL versionado (alembic o raw)
│   └── repository.py   # acceso a documents/chunks
├── eval/
│   └── golden.jsonl
└── config.py           # tipado, por entorno (pydantic-settings)
```

Regla: `retrieval` no importa de `generation`, y nadie importa de `api` salvo `api`. Dependencias en una sola dirección. Esto es lo que mantiene el sistema mantenible cuando crezca.

---

## 12. Decisiones explícitas de "no hacer"

- **No LangChain / LlamaIndex.** Para un RAG de dominio acotado, abstraen justo lo que necesitas controlar (chunking, metadatos, retrieval, caché). Escríbelo con `psycopg`/`asyncpg` + SDKs directos. Menos magia, control total, depuración real.
- **No vector store externo** (Pinecone, Weaviate, Qdrant). pgvector sobre tu Postgres aguanta de sobra hasta cientos de miles de chunks. Un servicio menos.
- **No Elasticsearch** para el léxico. El full-text de Postgres en español cubre el híbrido.
- **No reindexar todo** cuando cambia un dato volátil. El soft delete + upsert por documento + `relevance_decay` lo evitan.
- **No meter la decisión de buscar en el prompt.** El retrieval es código.

---

## 13. Cuándo replantear infraestructura (señales de escala)

| Señal | Acción |
|---|---|
| > ~500k chunks en una tabla | Particionado por `tenant_id`, o evaluar índice IVFFlat por partición |
| Latencia de retrieval > 300 ms | Subir `ef_search` con cuidado / réplica de lectura |
| Varios clubes con corpus muy grande | Tabla `chunks` particionada por `tenant_id` (LIST partitioning) |
| Coste de generación domina | Más routing a Haiku, caché más agresiva, batch en tareas no interactivas |

Para el Alba solo, y para el Alba + 2-3 clubes más, **nada de esto hace falta**. El diseño actual aguanta sin tocar infraestructura. Eso es exactamente lo que pediste: mantenible y escalable a medida que inyectas más información.
