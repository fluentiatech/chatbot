# Imagen de la app (API + front). En Linux no aplica el problema del event loop
# de Windows, así que uvicorn con varios --workers funciona directo con psycopg.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# psql + gzip para poder restaurar el seed de datos desde el propio contenedor.
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client gzip \
    && rm -rf /var/lib/apt/lists/*

# Dependencias primero (mejor cacheo de capas).
COPY ia_del_alba/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

# Código + front + migraciones.
COPY ia_del_alba ./ia_del_alba

EXPOSE 8000

# La config se inyecta por variables de entorno (no se copia ningún .env).
# --workers: varios procesos; Redis hace global el rate limit y PgBouncer
# multiplexa los pools sobre pocas conexiones reales a Postgres.
CMD ["uvicorn", "ia_del_alba.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
