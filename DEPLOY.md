# Despliegue — IA del Alba

Backend RAG (FastAPI) + front estático + PostgreSQL (pgvector) + Redis.
La base ya incluye **todos los datos embebidos** en `ia_del_alba/db/seed/seed.sql.gz`
(historia, jugadores, partidos 22-23 y 25-26, calendario 26-27, abonos, entradas…),
así que **no hay que re-ingerir ni gastar Gemini** al desplegar.

## 0. Requisito
Solo una variable secreta: `GEMINI_API_KEY` (https://aistudio.google.com/apikey).
**Nunca** se sube al repo (`.env` está en `.gitignore`).

---

## Opción A — Docker Compose (VPS / local) — la más simple

```bash
git clone <TU_REPO> && cd IA-Albacete-Balompie
export GEMINI_API_KEY=xxxxx          # en Windows PowerShell: $env:GEMINI_API_KEY="xxxxx"
docker compose up -d
```

Qué hace `docker compose up`:
- Levanta **postgres (pgvector)**, **pgbouncer**, **redis** y la **app** (con reinicio automático).
- En el **primer arranque** de Postgres, restaura solo `db/seed/seed.sql.gz`
  (extensión + esquema + datos). No hace falta migrar ni ingerir.
- La app queda en **http://SERVIDOR:8000/**.

Mantenimiento diario (particiones + retención de logs):
```bash
docker compose exec app python -m ia_del_alba.scripts.maintenance
```

---

## Opción B — EasyPanel / aaPanel

La app es una imagen Docker (`Dockerfile`) + dos servicios de datos.

### 1. Servicio Postgres (con pgvector)
- Imagen: **`pgvector/pgvector:pg16`** (NO el Postgres normal; necesita la extensión).
- Env: `POSTGRES_USER=alba`, `POSTGRES_PASSWORD=alba`, `POSTGRES_DB=ia_del_alba`.
- **Restaurar los datos** una vez creado (consola del servicio o `docker exec`):
  ```bash
  gunzip -c seed.sql.gz | psql -U alba -d ia_del_alba
  ```
  (Sube `ia_del_alba/db/seed/seed.sql.gz` al servidor o usa el que viene en el repo.)

### 2. Servicio Redis
- Imagen: `redis:7-alpine`. Sin config especial.

### 3. Servicio App (desde este repo)
- **Imagen ya publicada por CI**: cada push a `main` compila y sube la imagen a
  `ghcr.io/fluentiatech/chatbot:latest` (workflow `.github/workflows/deploy.yml`).
  En EasyPanel puedes desplegar directamente esa imagen en lugar de compilar.
- Alternativa: build desde el **Dockerfile** del repo (EasyPanel lo detecta).
- Variables de entorno:
  ```
  GEMINI_API_KEY=xxxxx
  DATABASE_URL=postgresql://alba:alba@<host-postgres>:5432/ia_del_alba
  REDIS_URL=redis://<host-redis>:6379/0
  ALLOWED_ORIGINS=https://tu-dominio.es
  GEN_MODEL_FAST=gemini-3.5-flash
  GEN_MODEL_QUALITY=gemini-2.5-pro
  GEN_MODEL_CLASSIFIER=gemini-2.5-flash-lite
  EMBEDDING_MODEL=gemini-embedding-2
  EMBEDDING_VERSION=2
  ```
  > Si conectas directo a Postgres (sin PgBouncer), pon el puerto **5432**.
  > Con PgBouncer (transaction pooling), apunta a su host:6432.
- Puerto interno: **8000**. Enruta tu dominio a ese puerto.

### Notas
- **Embeddings**: el corpus está embebido con `gemini-embedding-2` (dim 1536). El
  modelo de embeddings de las *consultas* debe ser el mismo (ya lo es por defecto).
  Si lo cambias, hay que re-embeber (truncar + re-ingerir), no basta con editar la var.
- **Escala**: con varias instancias, Redis hace global el rate limit y conviene
  PgBouncer delante de Postgres (ver `docker-compose.yml`).
- **Coste**: el cortafuegos económico (`GLOBAL_DAILY_LIMIT`) y el rate limit por
  usuario ya están activos. Ajusta los valores en el entorno según tu presupuesto.

---

## Volver a generar el volcado (si cambian los datos)
```bash
docker exec <postgres> pg_dump -U alba -d ia_del_alba \
  --clean --if-exists --no-owner --no-privileges | gzip > ia_del_alba/db/seed/seed.sql.gz
git add ia_del_alba/db/seed/seed.sql.gz && git commit -m "chore: actualizar seed de datos"
```
