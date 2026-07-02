"""Fábrica de la app FastAPI + lifespan del pool de Postgres."""
from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from ..config import settings
from ..db.pool import close_pool, open_pool
from ..logging_setup import request_id_var, setup_logging
from ..redis_client import close_redis, get_redis
from .routes import chat, health, ingest

setup_logging()
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
log = logging.getLogger("ia_del_alba.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await open_pool()
    try:
        await get_redis().ping()
        log.info("Redis conectado (rate limiting distribuido activo).")
    except Exception as exc:  # noqa: BLE001 — el rate limiter ya degrada solo
        log.warning("Redis no disponible al arrancar: %s. El rate limiter usará "
                    "su política de fallback.", exc)
    yield
    await close_pool()
    await close_redis()


def create_app() -> FastAPI:
    app = FastAPI(
        title="IA del Alba — Backend RAG",
        version="1.0.0",
        description="Asistente del Albacete Balompié sobre base vectorial (RAG · Gemini · pgvector).",
        lifespan=lifespan,
    )
    # CORS configurable: "*" en dev; en prod, lista de orígenes del .env.
    origins = ["*"] if settings.allowed_origins.strip() == "*" else [
        o.strip() for o in settings.allowed_origins.split(",") if o.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins, allow_methods=["*"], allow_headers=["*"],
    )

    # Request-id: id corto por petición, en los logs y en la cabecera de salida.
    @app.middleware("http")
    async def _request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-Id") or uuid.uuid4().hex[:12]
        token = request_id_var.set(rid)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-Id"] = rid
        return response

    # El front estático se sirve con 'no-cache' (revalidación): el navegador
    # comprueba si cambió y usa 304 si no. Evita ver versiones viejas tras editar
    # el front, sin re-descargar lo que no ha cambiado.
    @app.middleware("http")
    async def _no_cache_static(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if request.method == "GET" and (
            path == "/" or path.endswith((".js", ".css", ".html", ".png", ".jpg", ".svg"))
        ):
            response.headers["Cache-Control"] = "no-cache"
        return response

    # Rutas de la API primero (tienen prioridad sobre el montaje estático).
    app.include_router(health.router)
    app.include_router(ingest.router)
    app.include_router(chat.router)

    # Front servido por el propio backend: http://localhost:8000/ sirve la web.
    # Se monta en "/" al final para no tapar las rutas de la API.
    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app


app = create_app()
